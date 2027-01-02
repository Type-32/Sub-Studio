"""Read-only discovery for set.attrs, using the editor's field tables and catalog."""

import json
import re
from collections import defaultdict
from functools import cache
from itertools import zip_longest
from xml.etree import ElementTree as ET

import edits
from installation import BASE


@cache
def _web_fields():
    # The help modules export flat string literals. Read only data, never execute JS.
    web = BASE / "web"
    help_text, summaries = {}, {}
    for group in ("entities", "devices", "signals", "resources", "components"):
        source = (web / f"help-{group}.js").read_text(encoding="utf-8")
        entries = summaries if group == "components" else help_text
        for key, text in re.findall(r"(?m)^  '?([\w.]+)'?:\s*'((?:[^'\\]|\\.)*)',?$", source):
            entries[key.lower()] = text.replace(r"\\", "\\")
    controls = (web / "controls.js").read_text(encoding="utf-8")
    bounds = controls.split("const bounds = {", 1)[1].split("}", 1)[0]
    steps = {key: json.loads(values) for key, values in re.findall(r"(\w+): (\[[\d., ]+\])", bounds)}
    return help_text, steps, summaries


def _ui(kind, field, prefab, steps):
    # Context-dependent exceptions in controls.js limits(), not edit restrictions.
    if field == "scale":
        minimum = 0.1 if kind == "structure" else prefab.get("minScale", 0.01)
        values = [0.1, minimum, prefab.get("maxScale", 10)]
    elif field == "spritedepth" and kind == "item":
        values = [0.1, 0.001, 0.9]
    elif field == "range" and kind == "lightcomponent":
        values = [10, 0, 4096]
    elif field == "reload":
        values = [0.1, 0, 60 if kind == "electricaldischarger" else 1000]
    else:
        values = steps.get(field, ())
    return dict(zip(("step", "min", "max"), values))


_UNITS = {
    unit_field: unit
    for unit, fields in {
        "°": "rotation baserotation rotationlimits barrelrotation equiprotationdegrees",
        "%": "conditionpercentage flowpercentage",
        "s": "delay timeframe reload maxchargetime delaybetweenbursts pickingtime updateinterval firedelay meltdowndelay",
        "Hz": "frequency pulsefrequency blinkfrequency",
        "kW": "powerconsumption currpowerconsumption maxpower maxoutput maxpoweroutput maxrechargespeed rechargespeed",
        "px": "rect x y rangex rangey detectoffset propellerpos barrelpos textureoffset dropshadowoffset guiframeoffset",
        "ratio": "voltage minvoltage overloadvoltage efficiency",
    }.items()
    for unit_field in fields.split()
}


def _rules(kind, field):
    number = edits._NUMERIC_FIELDS.get(kind, {}).get(field)
    if number is int or (kind == "waypoint" and field in ("x", "y")):
        low, high = edits._INT_LIMITS.get(field, edits._INT_RANGE)
        return dict(type="integer", min=low, max=high)
    limits = edits._COMPONENT_LIMITS.get((kind, field)) or edits._ATTRIBUTE_LIMITS.get(field)
    if limits or number is float:
        low, high = limits or (-edits._FLOAT_MAX, edits._FLOAT_MAX)
        return dict(type="number", min=low, max=high if high is not None else edits._FLOAT_MAX)
    if field == "scale":
        return dict(type="number", exclusiveMin=0)
    if field == "rotation" or (kind == "turret" and field == "baserotation"):
        return dict(type="number")
    if field in edits._COLOR_FIELDS.get(kind, ()):
        return dict(type="color", format="RGB[A] 0–255 整数或 0–1 小数、十六进制或颜色名")
    if kind in edits._SWITCHES and field in ("ison", "isactive"):
        return dict(type="boolean", sameAs="IsActive" if field == "ison" else "IsOn")
    if field in edits._BOOLEAN_FIELDS.get(kind, ()) or (kind == "gap" and field == "horizontal"):
        return dict(type="boolean")
    if field == "rect":
        return dict(type="rect", format="int32 x,y,width,height; width,height > 0")
    if kind == "waypoint" and field == "spawn":
        return dict(type="csv", choices=list(edits._SPAWNS))
    if kind == "turret" and field in ("rotationlimits", "barrelpos"):
        rule = dict(type="pair", format="x,y")
        if field == "rotationlimits":
            rule["format"] = "start,end; 0 ≤ end − start ≤ 360"
        return rule
    return {}


def _hint_type(field, default):
    if field == "id" or edits._WAY_LINK.fullmatch(field):
        return "integer"
    if field == "barrelpos":
        return "pair"
    if field in {"manuallyselectedsound", "maxpoweroutput", "powerconsumption", "minvoltage", "voltage"}:
        return "integer" if field == "manuallyselectedsound" else "number"
    if field in edits._TEXT_FIELDS or field in {
        "name", "tags", "layer", "identifier", "roomname", "text", "value", "output", "falseoutput",
        "targetsignal", "expression", "welcomemessage", "job", "idcarddesc", "idcardtags",
    }:
        return "string"
    if field in {
        "textureoffset", "texturescale", "dropshadowoffset", "detectoffset", "guiframeoffset",
        "propellerpos", "exitpointsize",
    }:
        return "pair"
    if str(default).lower() in ("true", "false") or field in {
        "flippedx", "flippedy", "hiddeningame", "isdisabled", "iswetroom", "avoidstaying", "isoverride",
        "canbepicked", "allowingameediting", "autoactivateonuse", "lockguiframeposition", "vulnerabletoemp",
        "disabled", "cancauselethalpressure", "isactive", "ison", "locked", "noninteractable", "canbeselected",
        "indestructible", "disablecollision", "castshadow", "usedropshadow", "noaitarget", "invulnerabletodamage",
        "nonplayerteaminteractable", "allowstealing", "allowswapping", "displaysidebysidewhenlinked",
        "orderedtobeignored", "markedfordeconstruction", "hasbeeninstantiatedonce", "oninsertedeffectsapplied",
        "removeiflinkedoutpostdoorinuse", "purchasednewswap",
    }:
        return "boolean"
    return "unknown"


def _names(node, definition):
    kind = node.tag.lower()
    names = {}
    if definition is not None:
        names.update((key.lower(), key) for key in definition.attrib)
    if node.tag in edits._ENTITY_FIELDS:
        names.update(edits._ENTITY_FIELDS[node.tag])
    elif kind in edits._EDITABLE_FIELDS:
        names.update(edits._EDITABLE_FIELDS[kind])
    else:
        for field in sorted(edits._PREFAB_FIELDS.get(kind, ())):
            names.setdefault(field, edits._FIELD_NAMES.get(field, field))
        if kind == "turret":
            names.update(rotationlimits="RotationLimits", baserotation="BaseRotation")
    names.update((key.lower(), key) for key in node.attrib)
    return names


def _defaults(node, definition, prefab, index):
    kind = node.tag.lower()
    catalog = {} if definition is None else {k.lower(): v for k, v in definition.attrib.items()}
    if index is None:
        for field, key in (
            ("scale", "scale"), ("spritedepth", "depth"), ("spritecolor", "color"),
            ("texturescale", "textureScale"), ("tags", "tags"), ("maxhealth", "maxHealth"),
        ):
            if key in prefab:
                value = prefab[key]
                catalog[field] = edits._csv(value) if isinstance(value, list) else str(value)
        return catalog, {
            "WayPoint": {"spawn": "Path"},
            "Item": {"conditionpercentage": "100", "rotation": "0"},
            "Structure": {"rotation": "0"},
            "Hull": {"water": "0", "roomname": ""},
        }.get(node.tag, {})
    editor = {k.lower(): v for k, v in edits._COMPONENT_DEFAULTS.get(kind, {}).items()}
    if definition is not None and kind in ("motionsensor", "holdable", "lightcomponent"):
        lights = prefab.get("lights", ())
        light = lights[index] if kind == "lightcomponent" and index < len(lights) else None
        created = edits._component(ET.Element("Item"), definition, light)
        for name in ("IsOn", "IsActive", "RangeX", "RangeY", "Attached"):
            field = name.lower()
            if name in created.attrib and (field in catalog or created.get(name) != editor.get(field)):
                catalog[field] = created.get(name)
    return catalog, editor


def _fields(node, definition, prefab, index, prefer_prefab, locked, key, detail):
    kind = node.tag.lower()
    names = _names(node, definition)
    if key is not None:
        if key not in names:
            if kind != "terminal" or not edits._TERMINAL_FIELD.fullmatch(key):
                return {}
            names[key] = key
        names = {key: names[key]}
    catalog, editor = _defaults(node, definition, prefab, index)
    loaded = edits.prefab_resets(node, definition) if prefer_prefab and index is not None else {}
    if prefer_prefab and index is None and "turret" in prefab and "scale" in names:
        loaded[names["scale"]] = str(edits._item_scale(node, definition, prefab))
    help_text, steps, _ = _web_fields()
    result = {}
    for field, name in names.items():
        saved = node.get(name)
        default = catalog.get(field, editor.get(field))
        row = dict(value=saved, writable=True)
        if default is not None:
            row.update(default=default, defaultSource="prefab" if field in catalog else "editor")
        if name in loaded and loaded[name] != saved:
            row["loaded"] = loaded[name]
        reason = locked or edits._write_restriction(node, field)
        if not edits._ATTRIBUTE_KEY.fullmatch(name):
            reason = "XML 属性名无效"
        elif edits._reference_field(kind, field):
            reason = "标识或引用字段，请使用对应的编辑操作"
        if reason:
            row.update(writable=False, reason=reason)
        rules = _rules(kind, field)
        if rules:
            row.update(rules, enforced=True)
        text = help_text.get(f"{kind}.{field}")
        if node.tag in edits._ENTITY_FIELDS or kind in edits._PREFAB_FIELDS:
            text = text or help_text.get(field)
        if not rules:
            known = text or field in edits._EDITABLE_FIELDS.get(kind, {}) or field in editor
            if kind == "waypoint" and edits._WAY_LINK.fullmatch(field):
                known = True
            if kind == "terminal" and edits._TERMINAL_FIELD.fullmatch(field):
                row["type"] = "boolean" if field.startswith("welcomemessage") else "string"
            elif known:
                row["type"] = _hint_type(field, default)
            else:
                row.update(type="unknown", metadata="unknown")
        if text or rules:
            unit = _UNITS.get(field)
            if kind == "powercontainer" and field in ("charge", "capacity"):
                unit = "kW·min"
            if field == "range" and text and "像素" in text:
                unit = "px"
            if unit:
                row["unit"] = unit
            if ui := _ui(kind, field, prefab, steps):
                row["ui"] = ui
            if detail and text:
                row["help"] = text
        result[name] = row
    return result


def _components(element, definition):
    saved, templates = defaultdict(list), defaultdict(list)
    for child in element:
        if isinstance(child.tag, str):
            saved[child.tag.lower()].append(child)
    if definition is not None:
        for child in definition:
            if not isinstance(child.tag, str):
                continue
            kind = child.tag.lower()
            if kind not in edits._PREFAB_DATA and kind != "lightcomponent":
                templates[kind].append(child)
        templates["lightcomponent"] = edits._component_defs(definition, "lightcomponent")
    for kind in dict.fromkeys((*saved, *templates)):
        instances = saved.get(kind, ())
        sources = templates.get(kind, ())
        if element.tag != "Item":
            sources = sources[:len(instances)]
        for i, (instance, source) in enumerate(zip_longest(instances, sources)):
            yield (instance if instance is not None else source).tag, i, instance, source


def properties(scene, id, component=None, index=None, *, key=None, detail=False):
    """Entity fields and component addresses, or fields of the named component instances."""
    if type(id) is not int:
        raise ValueError("请提供整数实体 ID")
    if type(detail) is not bool:
        raise ValueError("detail 需要布尔值")
    if index is not None and (component is None or type(index) is not int or index < 0):
        raise ValueError("index 需要指定 component，且必须是从 0 开始的整数")
    for label, value in (("component", component), ("key", key)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"{label} 需要非空名称")
    key = key.lower() if key is not None else None
    entity = scene.get(id)
    element = scene.elements[id]
    prefab = scene.catalog.prefabs.get(entity["key"], {})
    definition = edits._definition(element, scene.catalog) if element.tag in ("Item", "Structure") else None
    prefer_prefab = element.tag == "Item" and not edits._use_saved_values(element, prefab)
    locked = None
    parent = scene.elements.get(entity.get("parent"))
    if (
        parent is not None and edits._child(parent, "circuitbox") is not None
        and edits._circuit_locked(parent, scene.catalog)
    ):
        locked = f"所在电路盒 #{entity['parent']} 已锁定"
    result = dict(
        id=id,
        kind=element.tag,
        identifier=entity["identifier"],
        package=entity["package"],
        notes=(
            "value 为蓝图属性（null 表示未写入），loaded 为覆盖状态不同时的重读值。"
            "writable 仅指 set 可写，不保证 Mod 生效。enforced 为编辑约束，ui 与 help 仅供参考。"
        ),
    )
    if detail:
        summaries = _web_fields()[2]
        if summary := summaries.get((component or element.tag).lower()):
            result["help"] = summary
    if component is None:
        result["fields"] = _fields(element, definition, prefab, None, prefer_prefab, locked, key, detail)
        if key is not None and not result["fields"]:
            raise ValueError(f"#{id} 没有属性 {key}，组件属性请指定 component")
        if key is not None:
            return result
    rows = []
    for name, i, instance, source in _components(element, definition):
        if component is not None and (name.lower() != component.lower() or index not in (None, i)):
            continue
        row = dict(name=name, index=i, source="saved" if instance is not None else "prefab")
        if component is not None:
            node = instance if instance is not None else ET.Element(name)
            row["fields"] = _fields(node, source, prefab, i, prefer_prefab, locked, key, detail)
        rows.append(row)
    if component is not None:
        if not rows:
            address = component if index is None else f"{component}[{index}]"
            raise ValueError(f"#{id} 找不到组件 {address}")
        if key is not None and not any(row["fields"] for row in rows):
            raise ValueError(f"#{id} {component} 没有属性 {key}")
    result["components"] = rows
    return result
