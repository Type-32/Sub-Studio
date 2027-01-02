from __future__ import annotations

import csv
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from hashlib import blake2s
from math import isfinite
from pathlib import Path

from PIL import Image, ImageColor

import harbor
from game_ui import GameUI
from mod_loader import ModList, _fields
from prefab_names import NAMES as CHINESE_NAMES


def _child(element, name):
    return next((c for c in element if c.tag.lower() == name), None)


def _csv(value):
    return [s.strip().lower() for s in value.split(",") if s.strip()]


def _yes(value):
    return value.lower() in ("true", "1")


def _number(value, default=0):
    try:
        n = float(value)
        return n if isfinite(n) else default
    except (TypeError, ValueError):
        return default


def _vector(value, default=(0, 0)):
    parts = value.split(",") if value else []
    return [_number(v) for v in parts] if len(parts) == len(default) else list(default)


GAME_COLORS = {
    key: list(ImageColor.getcolor(key, "RGBA"))
    for key in tuple(ImageColor.colormap)
    if "grey" not in key and key != "rebeccapurple"
}
GAME_COLORS.update(transparent=[0, 0, 0, 0], transparentblack=[0, 0, 0, 0], monogameorange=[231, 60, 0, 255])
RGBA_FIELDS = re.compile(r"\{r:([0-9]{1,3}) g:([0-9]{1,3}) b:([0-9]{1,3}) a:([0-9]{1,3})\}", re.I)


def _color(value, palette=None):
    if not value:
        return [255, 255, 255, 255]
    if "," not in value:
        key = value.strip().lower()
        if re.fullmatch(r"#[0-9a-f]{1,8}", key):
            digits = key[1:] + "ff" if len(key) == 7 else key[1:].zfill(8)
            return list(bytes.fromhex(digits))
        if match := RGBA_FIELDS.fullmatch(key):
            return [min(255, int(n)) for n in match.groups()]
        return (palette or GAME_COLORS).get(key, [255, 255, 255, 255]).copy()
    values = [_number(v) for v in value.split(",")[:4]]
    factor = 255 if max(values) <= 1 else 1
    return [int(max(0, min(255, x * factor))) for x in values] + [255] * (4 - len(values))


_POINT_LIGHT = "Content/Lights/pointlight_bright.png"
_LIGHT_NUMBERS = {
    "range": (100, 4096),
    "lightSpriteScale": (1, None),
    "flicker": (0, 1),
    "flickerSpeed": (1, None),
    "pulseAmount": (0, 1),
    "pulseFrequency": (0, 60),
    "blinkFrequency": (0, 60),
    "powerConsumption": (0, None),
    "minVoltage": (0.5, None),
}


def light_values(attrs, *, defaults=False, palette=None):
    values = {}
    for key, (default, limit) in _LIGHT_NUMBERS.items():
        if defaults or key.lower() in attrs:
            value = _number(attrs.get(key.lower()), default)
            values["scale" if key == "lightSpriteScale" else key] = (
                max(0, min(limit, value)) if limit is not None else value
            )
    for key, default in (("castShadows", "true"), ("drawBehindSubs", "false"), ("alphaBlend", "true")):
        if defaults or key.lower() in attrs:
            values[key] = _yes(attrs.get(key.lower(), default))
    if defaults or "lightoffset" in attrs:
        values["offset"] = _vector(attrs.get("lightoffset"))
    if defaults or "lightcolor" in attrs:
        values["color"] = _color(attrs.get("lightcolor"), palette)
    if defaults:
        values["on"] = False
    for key, value in attrs.items():
        if key in ("ison", "isactive"):
            values["on"] = _yes(value)
    if "voltage" in attrs:
        values["voltage"] = _number(attrs["voltage"])
    return values


def item_lights(element, *, root=True):
    for child in element:
        tag = child.tag.lower()
        if tag == "lightcomponent":
            yield child, None if root else element
        elif tag == "sprite" and element.tag.lower() == "wearable":
            for source in child:
                if source.tag.lower() == "lightcomponent":
                    yield source, element
        elif len(child) and tag not in (
            "sprite",
            "statuseffect",
            "statuseffectoverride",
            "upgrade",
            "attack",
        ):
            yield from item_lights(child, root=False)


def _merge(base, variant):
    keys = {k.lower(): k for k in base.attrib}
    for key, value in variant.attrib.items():
        target = keys.get(key.lower(), key)
        if target in base.attrib and value.startswith(("*", "+")):
            old = base.get(target)
            a, b = _number(old), _number(value[1:])
            n = a * b if value[0] == "*" else a + b
            value = f"{n:g}" if "." in old + value else str(int(n))
        base.set(target, value)
    originals = defaultdict(list)
    for child in base:
        originals[child.tag.lower()].append(child)
    removed = set()
    indices = defaultdict(int)
    for i, child in enumerate(variant):
        tag = child.tag.lower()
        if tag == "clear":
            base[:] = deepcopy(variant[i + 1 :])
            return
        if tag == "clearall":
            for element in child:
                removed.update(originals[element.tag.lower()])
            continue
        n = indices[tag]
        indices[tag] += 1
        if n >= len(originals[tag]):
            base.append(deepcopy(child))
        elif not child.attrib and not len(child):
            removed.add(originals[tag][n])
        else:
            _merge(originals[tag][n], child)
    if removed:
        base[:] = [child for child in base if child not in removed]


@dataclass
class _Package:
    manifest: Path
    name: str
    data: ET.Element
    index: int
    dependencies: dict[str, Path]


@dataclass
class _Spec:
    owner: _Package
    file: Path
    element: ET.Element
    override: bool
    group: bool
    wrecked: bool

    @property
    def priority(self):
        return not self.override, self.owner.index, not self.group


_MOD_DIR = re.compile(r"%ModDir(?::([^%]+))?%", re.I)
_CONNECTOR_PARTS = {
    "connectionpanelconnection": "socket",
    "connectionpanelscrew": "screw",
    "connectionpanelconnector": "plug",
    "connectionpanelwire": "wire",
}
_CATEGORIES = {
    s.lower(): s
    for s in (
        "Structure Decorative Machine Medical Weapon Diving Equipment Fuel Electrical "
        "Material Alien Wrecked ItemAssembly Legacy Misc"
    ).split()
}


def _matches(condition, dependencies):
    attrs = _fields(condition)
    tests = []
    for token in _csv(attrs.get("dependencies", "")):
        negate = re.match(r"^(?:ne |neq |!=\s*|!\s*)", token)
        name = token[negate.end() :].strip() if negate else token.removeprefix("eq ")
        tests.append((name in dependencies) != bool(negate))
    return all(tests) if attrs.get("operator", "").lower() == "and" else any(tests)


def _active_files(package):
    for entry in package.data:
        group = entry.tag.lower() == "filegroup"
        if group:
            conditions = (e for e in entry if e.tag.lower() == "conditional")
            if not all(_matches(c, package.dependencies) for c in conditions):
                continue
        for node in entry if group else (entry,):
            if filename := _fields(node).get("file"):
                yield node.tag, filename, group


def _machine_prices(path):
    columns = (
        ("标识符", "identifier", "targetitemprefabidentifier"),
        ("数量", "amount"),
        ("配方原价", "requiredmoney"),
        ("实付总价", "finalprice", "finalcost"),
    )
    prices = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
        header = {col.strip().lower().replace("_", ""): i for i, col in enumerate(next(rows, []))}
        indices = []
        for names in columns:
            index = next((header[k] for k in names if k in header), None)
            if index is None:
                return {}
            indices.append(index)
        for row in rows:
            if not any(cell.strip() for cell in row):
                continue
            try:
                item, amount, original, total = (row[i] for i in indices)
                key = item.strip().lower(), int(amount), int(original)
                cost = int(total)
                if not key[0] or key[1] < 1 or key[2] < 1 or cost < 0 or key in prices:
                    raise ValueError
            except (ValueError, IndexError):
                raise ValueError(f"第 {rows.line_num} 行价格无效或重复") from None
            prices[key] = cost
    return prices


def _prefab_nodes(root, override=False, wrecked=False):
    tag = root.tag.lower()
    if tag in ("items", "prefabs", "structures", "override", "itemextensions",
               "factions", "technologies", "purchasableoutpostmodules", "upgrademodules"):
        for child in root:
            yield from _prefab_nodes(
                child, override or tag == "override", root.get("prefabtype", "").lower() == "wrecked"
            )
    else:
        yield root, override, wrecked


def _text_nodes(root, override=False):
    for el in root:
        if el.tag.lower() == "override":
            yield from _text_nodes(el, True)
        else:
            yield el.tag.lower(), "".join(el.itertext()).replace(r"\n", "\n").strip(), override


def _stack_defaults(items):
    defaults = {}

    def resolve(key):
        if key not in defaults:
            attrs = _fields(items[key].element)
            parent = attrs.get("inherit", attrs.get("variantof", "")).lower()
            base = defaults[key] = ET.Element("Item")
            if parent in items:
                base.attrib.update(resolve(parent).attrib)
            values = {k: v for k, v in attrs.items() if k.startswith("maxstacksize")}
            _merge(base, ET.Element("Item", values))
        return defaults[key]

    for key in items:
        resolve(key)
    return defaults


class Catalog:

    def __init__(self, game: Path, *, mods: ModList | None = None, regular_paths: list[Path] | None = None):
        self.game = Path(game).resolve()
        self.warnings: list[str] = []
        self.prefabs: dict[str, dict] = {}
        self.definitions: dict[str, ET.Element] = {}
        self.vanilla_stacks: dict[str, ET.Element] = {}
        self.textures: dict[str, Path] = {}
        self.connector_sprites: dict[str, dict] = {}
        self.gui = GameUI()
        self.colors = GAME_COLORS.copy()
        self.packages: list[dict] = []
        self.manifests: list[Path] = []
        self.files: list[tuple[str, Path, str]] = []
        self.assembly_files: list[tuple[_Package, Path, bool]] = []
        self.machine_prices = {}
        self.harbor = harbor.Catalog()
        self.texts: dict[str, str] = {}
        self._directories = {}
        self._aliases = {}
        self._images = {}
        self._default_light = None
        self._english = {}
        self._zh = {}
        self._overrides = set()
        self._specs = {kind: {} for kind in (
            "Item", "Structure", "ItemExtensions", "Faction", "Technology", "PurchasableOutpostModule", "Upgrade", "GUIColor"
        )}
        self._clear = defaultdict(int)
        self._parents = set()
        if mods is None:
            mods = ModList(self.game)
        self._language = mods.language
        self.regular_paths = mods.paths(mods.enabled) if regular_paths is None else regular_paths
        if not mods.config.is_file():
            self.warnings.append("未找到 config_player.xml，已读取原版内容。")
        packages = self._packages([mods.core, *self.regular_paths])
        self._roots = (
            self.game,
            (self.game / "Content").resolve(),
            *(p.manifest.parent.resolve() for p in packages if p.index),
        )
        for package in packages:
            self._read_package(package)
            if package.index == 0 and package.name.casefold() == "vanilla":
                self.vanilla_stacks = _stack_defaults(self._specs["Item"])
        atlas = "Content/UI/InventoryUIAtlas.png"
        if (self.game / atlas).is_file():
            slot = ET.Element("InventorySlot", texture=atlas, sourcerect="10,6,119,120")
            self.gui.read_style(self, _Spec(packages[0], packages[0].manifest, slot, False, False, False))
        self.texts = self._english | self._zh
        for key, spec in self._selected("GUIColor"):
            self.colors["gui." + key] = _color(_fields(spec.element)["color"], self.colors)
        self.factions = {}
        for key, spec in self._selected("Faction"):
            self.factions[key] = _fields(spec.element).get("name") or self.texts.get("faction." + key, key)
            icon = _child(spec.element, "icon")
            if icon is not None:
                self.colors["faction." + key] = _color(_fields(icon).get("color"), self.colors)
        self.harbor.technologies = {key for key, _ in self._selected("Technology")}
        for _, spec in self._selected("PurchasableOutpostModule"):
            self.harbor.register(spec, self)
        self.upgrades = self._upgrade_categories()
        for kind, collection in self._specs.items():
            if kind == "ItemExtensions":
                continue
            for identifier in collection:
                self._build(kind, identifier)
        self._extend_items()
        counts = defaultdict(int)
        for info in self.prefabs.values():
            counts[self._specs[info["kind"]][info["identifier"]].owner.index] += 1
        for package in self.packages:
            package["count"] = counts[package["index"]]
        self._specs.clear()

    def _selected(self, kind):
        for key, spec in self._specs.pop(kind).items():
            if spec.owner.index >= self._clear[kind]:
                yield key, spec

    def _upgrade_categories(self):
        groups = {}
        modules = []
        for key, spec in self._selected("Upgrade"):
            attrs = _fields(spec.element)
            label = attrs.get("nameidentifier", "").lower()
            category = spec.element.tag.lower() == "upgradecategory"
            tag = (label or "upgradecategory." + key) if category else "upgradename." + (label or key)
            name = self.texts.get(tag, key) if label or not attrs.get("name") else attrs["name"]
            if category:
                groups[key] = dict(
                    id=key, name=name, wall=_yes(attrs.get("wallupgrade", "")),
                    targets=set(_csv(attrs.get("items", ""))), upgrades=[],
                )
            else:
                modules.append(dict(id=key, name=name, categories=_csv(attrs.get("categories", ""))))
        for module in modules:
            for key in module["categories"]:
                if key in groups:
                    groups[key]["upgrades"].append(module)
        return [group for group in groups.values() if group["upgrades"]]

    def key(self, kind: str, identifier: str) -> str:
        identifier = identifier.lower().strip()
        if kind.lower() == "structure" and f"structure:{identifier}" in self.prefabs:
            return f"structure:{identifier}"
        return identifier if identifier in self.prefabs else self._aliases.get(identifier, identifier)

    def _packages(self, paths):
        packages = []
        aliases = {}
        for i, path in enumerate(paths):
            try:
                data = ET.parse(path).getroot()
            except (OSError, ET.ParseError, LookupError, ValueError) as exc:
                if i == 0:
                    raise ValueError(f"无法读取核心内容包 {path}，{exc}") from exc
                self.warnings.append(f"未能读取已启用的内容包 {path}，{exc}")
                continue
            attrs = _fields(data)
            name = attrs.get("name") or path.parent.name
            package = _Package(path, name, data, i, {})
            packages.append(package)
            self.manifests.append(path)
            self.packages.append(
                {
                    "name": name,
                    "core": i == 0,
                    "version": attrs.get("modversion", ""),
                    "workshopId": attrs.get("steamworkshopid", ""),
                    "index": i,
                }
            )
            for alias in _csv(attrs.get("altnames", "")):
                aliases.setdefault(alias, path.parent)
            for k in ("name", "steamworkshopid", "steamappid"):
                if attrs.get(k):
                    self._directories.setdefault(attrs[k].lower(), path.parent)
        self._directories = aliases | self._directories
        for pkg in packages:
            for child in pkg.data:
                if child.tag.lower() != "dependency":
                    continue
                a = _fields(child)
                for alias in _csv(",".join(a.get(k, "") for k in ("ids", "names", "steamappids"))):
                    if alias in self._directories:
                        pkg.dependencies[a.get("identifier", "").lower()] = self._directories[alias]
                        break
        return packages

    def _path(self, value, owner, folder=None):
        value = value.strip().replace("\\", "/")
        if "/" not in value and folder is not None:
            return folder / value

        def substitute(match):
            token = match.group(1)
            if not token:
                return str(owner.manifest.parent)
            key = token.strip().lower()
            return str(owner.dependencies.get(key) or self._directories.get(key) or match.group())

        return self.game / _MOD_DIR.sub(substitute, value)

    def _read_package(self, pkg):
        if _fields(pkg.data).get("steamappid") == harbor.DLC:
            self.harbor.enabled = True
        for tag, filename, group in _active_files(pkg):
            path = self._path(filename, pkg)
            self.files.append((tag, path, pkg.name))
            if tag.lower() == "itemassembly":
                self.assembly_files.append((pkg, path, group))
                continue
            if tag.lower() == "other" and path.suffix.lower() in (".tsv", ".csv"):
                if not path.resolve().is_relative_to(pkg.manifest.parent.resolve()):
                    continue
                try:
                    for key, cost in _machine_prices(path).items():
                        self.machine_prices.setdefault(key, (cost, pkg.name))
                except (OSError, ValueError, csv.Error) as exc:
                    self.warnings.append(f"{pkg.name} 无法读取 {path.name}，{exc}")
                continue
            kind = {
                "item": "Item",
                "structure": "Structure",
                "itemextensions": "ItemExtensions",
                "text": "Text",
                "uistyle": "UIStyle",
                "factions": "Faction",
                "upgrademodules": "Upgrade",
                "purchasableoutpostmodules": "PurchasableOutpostModule",
                "technology": "Technology",
            }.get(tag.lower())
            if not kind:
                continue
            try:
                if kind == "Text":
                    self._read_text(path)
                    continue
                root = ET.parse(path).getroot()
            except (ET.ParseError, OSError, LookupError, ValueError) as exc:
                self.warnings.append(f"{pkg.name} 无法读取 {path.name}，{exc}")
                continue
            if kind == "UIStyle":
                self._read_ui(pkg, path, root, group)
                continue
            collection = self._specs[kind]
            for element, override, wrecked in _prefab_nodes(root):
                if element.tag.lower() == "clear":
                    self._clear[kind] = max(pkg.index, self._clear[kind])
                    continue
                fields = _fields(element)
                identifier = fields.get("identifier", "").lower()
                if not identifier and "legacy" in _csv(fields.get("category", "")):
                    identifier = (
                        "legacy" + kind.lower() + "_" + fields.get("name", "").replace(" ", "").lower()
                    )
                if not identifier:
                    self.warnings.append(f"{pkg.name} 的 {path.name} 存在缺少标识符的 {kind}")
                    continue
                spec = _Spec(pkg, path, element, override, group, wrecked)
                if identifier not in collection or spec.priority < collection[identifier].priority:
                    collection[identifier] = spec

    def _read_ui(self, pkg, path, root, group, override=False):
        tag = root.tag.lower()
        if tag in {"style", "override"}:
            for child in root:
                self._read_ui(pkg, path, child, group, override or tag == "override")
            return
        spec = _Spec(pkg, path, root, override, group, False)
        if not len(root) and "color" in _fields(root):
            colors = self._specs["GUIColor"]
            if tag not in colors or spec.priority < colors[tag].priority:
                colors[tag] = spec
        self.gui.read_style(self, spec)
        part = _CONNECTOR_PARTS.get(tag)
        if part and self.gui._owners.get(tag) == spec.priority:
            sprite = self._sprite(spec, _child(root, "sprite"))
            if sprite:
                self.connector_sprites[part] = sprite

    def _read_text(self, path):
        with path.open("rb") as file:
            parser = ET.iterparse(file, events=("start",))
            root = next(parser)[1]
            language = _fields(root).get("language", "english").lower()
            if language not in ("english", "simplified chinese"):
                return
            for _ in parser:
                pass
        table = self._zh if language == "simplified chinese" else self._english
        for key, value, override in _text_nodes(root, root.tag.lower() == "override"):
            if not value:
                continue
            if override and (language, key) not in self._overrides:
                table[key] = value
                self._overrides.add((language, key))
            else:
                table.setdefault(key, value)

    def _build(self, kind, identifier):
        spec = self._specs[kind].get(identifier)
        if not spec or spec.owner.index < self._clear[kind]:
            return
        key = identifier
        if kind == "Structure" and identifier in self._specs["Item"]:
            key = f"structure:{identifier}"
        if key in self.prefabs or key in self._parents:
            return
        element = spec.element
        source = _fields(element)
        parent = source.get("inherit", source.get("variantof", "")).lower() if kind == "Item" else ""
        if parent:
            self._parents.add(key)
            self._build(kind, parent)
            self._parents.remove(key)
            if parent not in self.definitions:
                self.warnings.append(f"{spec.owner.name} 的 {identifier} 找不到可继承的 {parent}")
                return
            merged = deepcopy(self.definitions[parent])
            base = self._specs[kind][parent]
            if spec.file.parent != base.file.parent:
                for node in merged.iter():
                    for key_name, texture in node.attrib.items():
                        if key_name.lower() == "texture" and texture:
                            node.set(key_name, str(self._path(texture, base.owner, base.file.parent)))
            _merge(merged, element)
            element = merged
        self.definitions[key] = element
        info = self._describe(kind, identifier, element, spec)
        info["key"] = key
        if parent:
            info["variantOf"] = parent
        self.prefabs[key] = info
        if kind == "Item":
            self.gui.read_item(self, spec, element, info)
            attrs = _fields(element)
            aliases = _csv(attrs.get("aliases", ""))
            if attrs.get("name"):
                aliases.append(attrs["name"].lower())
            for alias in aliases:
                self._aliases.setdefault(alias, key)

    def _extend_items(self):
        by_item, by_tag = defaultdict(list), defaultdict(list)
        for name, spec in self._specs["ItemExtensions"].items():
            attrs = _fields(spec.element)
            for identifier in _csv(attrs.get("items", name)):
                by_item[identifier].append(name)
            for tag in _csv(attrs.get("tags", "")):
                by_tag[tag].append(name)
        if not by_item and not by_tag:
            return
        for key, info in self.prefabs.items():
            if info["kind"] != "Item":
                continue
            extensions = list(by_item.get(key, ()))
            for tag in sorted(_csv(info["tags"])):
                extensions.extend(by_tag.get(tag, ()))
            for name in dict.fromkeys(extensions):
                spec = self._specs["ItemExtensions"][name]
                self.definitions[key].extend(deepcopy(list(spec.element)))
                self._add_lights(info, spec, spec.element)
                self.gui.read_item(self, spec, spec.element, info)

    def _texture(self, path, spec, tag):
        if path not in self._images:
            canonical = path.resolve()
            if (
                canonical.suffix.lower() not in {".png", ".dds", ".tga", ".jpg", ".jpeg", ".webp", ".bmp"}
                or not any(canonical.is_relative_to(root) for root in self._roots)
                or not canonical.is_file()
            ):
                self._images[path] = None
                identifier = spec.element.get("identifier") or spec.file.name
                self.warnings.append(f"{spec.owner.name} 的 {identifier} 缺少 {tag} 贴图 {path.name}")
            else:
                key = blake2s(str(canonical).encode(), digest_size=10).hexdigest()
                self.textures[key] = canonical
                self._images[path] = key
        return self._images[path]

    def _sprite(self, spec, element, base=None):
        if element is None:
            return None
        attrs = _fields(element)
        for child in element:
            if child.tag.lower() == "override" and child.get("language", "").lower() == self._language:
                attrs.update(_fields(child))
                break
        if not attrs.get("texture"):
            return None
        path = self._path(attrs["texture"], spec.owner, spec.file.parent)
        key = self._texture(path, spec, element.tag)
        if not key:
            return None
        if "sheetindex" in attrs:
            i, j = _vector(attrs["sheetindex"])
            w, h = _vector(attrs.get("sheetelementsize"))
            rect = [i * w, j * h, w, h]
        elif "sourcerect" in attrs:
            rect = _vector(attrs["sourcerect"], (0, 0, 0, 0))
        elif base:
            rect = base["src"]
        else:
            try:
                with Image.open(path) as image:
                    rect = [0, 0, *image.size]
            except OSError as exc:
                self.warnings.append(f"无法读取贴图 {path.name} 的尺寸，{exc}")
                return None
        sprite = {
            "texture": key,
            "src": list(map(int, rect)),
            "origin": _vector(attrs.get("origin"), (0.5, 0.5)),
            "depth": max(0.001, min(0.999, _number(attrs.get("depth"), 0.001))),
            "flipX": _yes(attrs.get("fliphorizontal", attrs.get("fliphorizontally", ""))),
            "flipY": _yes(attrs.get("flipvertical", attrs.get("flipvertically", ""))),
            "color": _color(attrs.get("color"), self.colors),
        }
        if element.tag.lower() == "lighttexture":
            sprite["size"] = _vector(attrs.get("size"), (1, 1))
        return sprite

    def _describe(self, kind, identifier, element, spec):
        attrs = _fields(element)
        nodes = {c.tag.lower(): c for c in element}
        main = nodes.get("sprite")
        sprite_attrs = _fields(main) if main is not None else {}
        sprite = self._sprite(spec, main)
        icon = self._sprite(spec, nodes.get("inventoryicon"))
        is_item = kind == "Item"
        default_category = "Misc" if is_item else "Structure"
        categories = _csv(attrs.get("category", default_category))
        category = _CATEGORIES.get(categories[0], default_category) if categories else default_category
        if "thalamus" in categories:
            category = "Wrecked"
        name_id = attrs.get("nameidentifier", "").lower() or identifier
        fallback = attrs.get("fallbacknameidentifier", "").lower()
        names = ["entityname." + name_id, "entityname." + fallback]
        name = next(
            (lang[n] for lang in (self._zh, self._english) for n in names if n in lang),
            attrs.get("name") or identifier,
        )
        if (is_item and category == "Wrecked") or spec.wrecked:
            name = self.texts.get("wreckeditemformat", "[name]").replace("[name]", name)
        source_name = name
        if identifier in CHINESE_NAMES and not re.search(r"[\u3400-\u9fff]", name):
            name = CHINESE_NAMES[identifier]
        description_id = attrs.get("descriptionidentifier", name_id).lower()
        description = self.texts.get("entitydescription." + description_id, attrs.get("description", ""))
        scale = _number(attrs.get("scale"), 1)
        width, height = (
            sprite["src"][2:] if sprite else _vector(sprite_attrs.get("sourcerect"), (0, 0, 0, 0))[2:]
        )
        if is_item:
            sx, sy = _vector(sprite_attrs.get("size"), (1, 1))
            width, height = width * sx, height * sy
        else:
            width = _number(attrs.get("width"), width)
            height = _number(attrs.get("height"), height)
        resize_x = _yes(attrs.get("resizehorizontal", ""))
        resize_y = _yes(attrs.get("resizevertical", ""))
        if not is_item or resize_x or resize_y:
            width, height = _vector(attrs.get("size"), (width, height))
        tags = _csv(attrs.get("tags", ""))
        has_body = "body" in nodes if is_item else _yes(attrs.get("body", ""))
        if not is_item and has_body:
            tags.append("wall")
        info = {
            "identifier": identifier,
            "name": name,
            "description": description,
            "kind": kind,
            "category": category,
            "subcategory": attrs.get("subcategory", ""),
            "package": spec.owner.name,
            "allowedLinks": _csv(attrs.get("allowedlinks", "")),
            "sideBySide": _yes(attrs.get("displaysidebysidewhenlinked", "")),
            "isOverride": spec.override,
            "tags": ",".join(dict.fromkeys(tags)),
            "width": int(width * scale),
            "height": int(height * scale),
            "scale": scale,
            "depth": sprite["depth"] if sprite else 0.001,
            "sprite": sprite,
            "icon": icon,
            "iconColor": _color(attrs.get("inventoryiconcolor"), self.colors),
            "color": _color(attrs.get("spritecolor"), self.colors),
            "resizeX": resize_x,
            "resizeY": resize_y,
            "canFlipX": _yes(sprite_attrs.get("canflipx", "true")),
            "canFlipY": _yes(sprite_attrs.get("canflipy", "true")),
            "textureScale": _vector(attrs.get("texturescale"), (1, 1)),
            "hasBody": has_body,
            "platform": _yes(attrs.get("platform", "")),
            "hidden": (
                "hidden" in categories
                or _yes(attrs.get("hideinmenus", ""))
                or _yes(attrs.get("hideineditors", ""))
                or min(width, height) * scale < 1
            ),
        }
        if not _yes(attrs.get("allowrotatingineditor", "true")):
            info["allowRotation"] = False
        if name != source_name:
            info["sourceName"] = source_name
        if not is_item:
            info.update(
                castShadow=_yes(attrs.get("castshadow", "")),
                bodyOffset=_vector(attrs.get("bodyoffset")),
                bodyWidth=_number(attrs.get("bodywidth")),
                bodyHeight=_number(attrs.get("bodyheight")),
                bodyRotation=_number(attrs.get("bodyrotation")),
                maxHealth=max(_number(attrs.get("minhealth")), _number(attrs.get("health"), 100)),
                stairDirection=attrs.get("stairdirection", "none").lower(),
            )
            if "ishorizontal" in attrs:
                info["isHorizontal"] = _yes(attrs["ishorizontal"])
        if "backgroundsprite" in nodes:
            info["background"] = self._sprite(spec, nodes["backgroundsprite"], sprite)
        if is_item and "minscale" in attrs:
            info["minScale"] = _number(attrs["minscale"], 0.01)
        if is_item and "maxscale" in attrs:
            info["maxScale"] = _number(attrs["maxscale"], 10)
        self._overlays(info, spec, element)
        if "turret" in info and "swappableitem" in nodes:
            swap = nodes["swappableitem"]
            fields = _fields(swap)
            factions = _csv(fields.get("requiredfactions", "")) + _csv(fields.get("requiredfaction", ""))
            factions = sorted(set(factions))
            overrides = {}
            for child in swap:
                if child.tag.lower() != "parameteroverride":
                    continue
                params = _fields(child)
                if params.pop("targetcomponent", "").lower() != "turret":
                    continue
                kind_name = params.pop("submarinetype", "").lower()
                overrides.setdefault(kind_name, {}).update(params)
            info["turret"]["swap"] = {
                "group": fields.get("swapidentifier", "").lower(),
                "origin": _vector(fields.get("origin"), (1, 1)),
                "size": _vector(attrs.get("size"), (width, height)),
                "canBuy": _yes(fields.get("canbebought", str(_number(fields.get("price")) > 0))),
                "uninstall": fields.get("replacementonuninstall", "").lower(),
                "requiredFactions": factions,
                "factionNames": [
                    "无派系" if key == "none" else self.texts.get("faction." + key, key) for key in factions
                ],
                "trigger": any(
                    pin.tag.lower() == "input" and _fields(pin).get("name", "").lower() == "trigger_in"
                    for pin in nodes.get("connectionpanel", ())
                ),
                "blockedTypes": _csv(fields.get("blockedsubmarinetypes", "")),
                "overrides": overrides,
                "allowRotation": _yes(attrs.get("allowrotatingineditor", "true")),
            }
        self._add_lights(info, spec, element)
        return info

    def _light_texture(self, spec, node):
        if node is not None and _fields(node).get("texture"):
            return self._sprite(spec, node)
        if self._default_light is None and (self.game / _POINT_LIGHT).is_file():
            self._default_light = self._sprite(spec, ET.Element("LightTexture", texture=_POINT_LIGHT))
        if node is None or not self._default_light:
            return self._default_light
        attrs = _fields(node)
        attrs["texture"] = _POINT_LIGHT
        return self._sprite(spec, ET.Element(node.tag, attrs), self._default_light)

    def _add_lights(self, info, spec, element):
        is_item = info["kind"] == "Item"
        sources = (
            item_lights(element) if is_item else ((c, None) for c in element if c.tag.lower() == "light")
        )
        for child, parent in sources:
            a = _fields(child)
            bulb = next((c for c in reversed(child) if c.tag.lower() in ("sprite", "lightsprite")), None)
            light = light_values(a, defaults=True, palette=self.colors)
            light.update(
                parent=parent.tag.lower() if parent is not None else "",
                sprite=self._sprite(spec, bulb),
                texture=self._light_texture(spec, _child(child, "lighttexture")) if is_item else None,
                textureOffset=_vector(a.get("offset")),
                rotation=_number(a.get("rotation")),
                sourceScale=_number(a.get("scale"), 1),
                directional=_yes(a.get("directional", "")),
                inheritParentIsActive=_yes(a.get("inheritparentisactive", "true")),
            )
            if parent is not None and light["inheritParentIsActive"]:
                active = _fields(parent).get("isactive")
                if active is not None:
                    light["on"] = _yes(active)
            if bulb is not None:
                alpha = _number(_fields(bulb).get("alpha"), -1)
                if alpha >= 0:
                    light["alpha"] = min(1, alpha)
            if not is_item:
                light.update(
                    parent="structure",
                    on=True,
                    range=0,
                    castShadows=False,
                    drawBehindSubs=False,
                    alphaBlend=False,
                )
                light["flickerSpeed"] = _number(a.get("flickerspeed"))
            info.setdefault("lights", []).append(light)
        if is_item and info.get("lights") and "light" not in _csv(info["tags"]):
            info["tags"] = ",".join([*_csv(info["tags"]), "light"])

    def _decoration(self, spec, child, attrs):
        attached = None
        for condition in child:
            if condition.tag.lower() not in ("isactiveconditional", "conditional"):
                continue
            fields = _fields(condition)
            if (
                condition.tag.lower() != "isactiveconditional"
                or fields.get("targetitemcomponent", "").lower() != "holdable"
                or fields.get("attached", "").lower() not in ("true", "false")
                or len(fields) != 2
            ):
                return None
            attached = _yes(fields["attached"])
        sprite = self._sprite(spec, child)
        if not sprite:
            return None
        if attached is not None:
            sprite["attached"] = attached
        sprite.update(
            offset=_vector(attrs.get("offset")),
            rotation=_number(attrs.get("rotation")),
            scale=_number(attrs.get("scale"), 1),
        )
        offset = _vector(attrs.get("randomoffset"))
        if any(offset):
            sprite["randomOffset"] = offset
        for key in ("Rotation", "Scale"):
            low, high = _vector(attrs.get("random" + key.lower()))
            if low != high:
                sprite["random" + key] = [low, high]
            elif low:
                if key == "Rotation":
                    sprite["rotation"] += low
                else:
                    sprite["scale"] = low
        return sprite

    def _overlays(self, info, spec, element):
        groups = defaultdict(list)
        for child in element:
            tag = child.tag.lower()
            if tag == "decorativesprite":
                a = _fields(child)
                sprite = self._decoration(spec, child, a)
                group = _number(a.get("randomgroupid"))
                if group > 0:
                    groups[group].append(sprite)
                if sprite:
                    info.setdefault("decorations", []).append(sprite)
            elif tag == "brokensprite":
                if sprite := self._sprite(spec, child):
                    a = _fields(child)
                    sprite.update(
                        maxCondition=_number(a.get("maxcondition")),
                        fadeIn=_yes(a.get("fadein", "")),
                        offset=_vector(a.get("offset")),
                    )
                    info.setdefault("broken", []).append(sprite)
            elif tag == "containedsprite":
                a = _fields(child)
                ids = _csv(a.get("allowedcontaineridentifiers", ""))
                tags = _csv(a.get("allowedcontainertags", ""))
                attached = _yes(a.get("usewhenattached", ""))
                if (ids or tags or attached) and (sprite := self._sprite(spec, child)):
                    if attached and "attachedSprite" not in info:
                        sprite["decorationBehavior"] = a.get("decorativespritebehavior", "").lower()
                        info["attachedSprite"] = sprite
                    if ids or tags:
                        sprite.update(ids=ids, tags=tags)
                        info.setdefault("containedSprites", []).append(sprite)
            elif tag == "door":
                a = _fields(child)
                info["door"] = {
                    "horizontal": _yes(a.get("horizontal", "")),
                    "autoOrientGap": _yes(a.get("autoorientgap", "")),
                    "isOpen": _yes(a.get("isopen", "")),
                    "shadowScale": _vector(a.get("shadowscale"), (1, 1)),
                    "window": _vector(a.get("window"), (0, 0, 0, 0)),
                    "sprite": self._sprite(spec, _child(child, "sprite")),
                    "broken": self._sprite(spec, _child(child, "brokensprite")),
                    "welded": self._sprite(spec, _child(child, "weldedsprite")),
                }
            elif tag == "turret":
                a = _fields(child)
                info["turret"] = {
                    "barrelPos": _vector(a.get("barrelpos")),
                    "rotationLimits": _vector(a.get("rotationlimits")),
                    "baseRotation": _number(a.get("baserotation")),
                    "firingOffset": _vector(a.get("firingoffset")),
                    "alternatingFiringOffset": _yes(a.get("alternatingfiringoffset", "")),
                    "fixedFiringPos": _vector(a["fixedfiringpos"]) if "fixedfiringpos" in a else None,
                    "aiRange": _number(a.get("airange"), 3500),
                    "launchWithoutProjectile": _yes(a.get("launchwithoutprojectile", "")),
                    "barrel": self._sprite(spec, _child(child, "barrelsprite")),
                    "rail": self._sprite(spec, _child(child, "railsprite")),
                    "railSpin": _number(a.get("railspritespin")),
                    "spinningDistance": _number(a.get("spinningbarreldistance")),
                    "spinning": [],
                    "charge": [],
                }
                for layer in child:
                    kind = layer.tag.lower()
                    if kind not in ("spinningbarrelsprite", "chargesprite"):
                        continue
                    sprite = self._sprite(spec, layer)
                    if not sprite:
                        continue
                    if kind == "chargesprite":
                        info["turret"]["charge"].append(sprite)
                    else:
                        count = int(_number(_fields(layer).get("spriteamount"), 1))
                        if not 0 <= count <= 64:
                            self.warnings.append(f"{info['identifier']} 的旋转炮管数量无效：{count}")
                            continue
                        info["turret"]["spinning"].extend([sprite] * count)
            elif tag == "wire":
                wire = _child(child, "wiresprite")
                if wire is None:
                    wire = ET.Element(
                        "WireSprite",
                        texture="Content/Items/Electricity/signalcomp.png",
                        sourcerect="970,47,14,16",
                        depth="0.855",
                    )
                info["wire"] = self._sprite(spec, wire)
            elif tag == "ladder":
                info["ladder"] = self._sprite(spec, _child(child, "backgroundsprite"))
            elif tag == "engine":
                propeller = _child(child, "propellersprite")
                if propeller is not None:
                    info["engine"] = {
                        "pos": _vector(_fields(child).get("propellerpos")),
                        "sprite": self._sprite(spec, propeller),
                    }
            elif tag == "itemcontainer":
                a = _fields(child)
                container = {"hideItems": _yes(a.get("hideitems", "true"))}
                if not container["hideItems"]:
                    container.update(
                        itemPos=_vector(a.get("itempos")),
                        itemInterval=_vector(a.get("iteminterval")),
                        itemsPerRow=int(_number(a.get("itemsperrow"), 100)),
                        itemsUseInventoryPlacement=_yes(a.get("itemsuseinventoryplacement", "")),
                        itemRotation=_number(a.get("itemrotation")),
                        containedSpriteDepth=_number(a.get("containedspritedepth"), -1),
                        containedSpriteDepths=[_number(v) for v in _csv(a.get("containedspritedepths", ""))],
                    )
                info.setdefault("containers", []).append(container)
        for members in groups.values():
            if len(members) > 1:
                for index, sprite in enumerate(members):
                    if sprite:
                        sprite["choice"] = [index, len(members)]
        if "attachedSprite" in info or "decorations" in info:
            holdable = _child(element, "holdable")
            if holdable is not None:
                fields = _fields(holdable)
                info["previewAttached"] = (
                    _yes(fields.get("attachable", ""))
                    and _yes(fields.get("attachedbydefault", "true"))
                    and not fields.get("attachasidentifier")
                )
