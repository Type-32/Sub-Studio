from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from datetime import datetime
from hashlib import blake2s
from pathlib import Path
from xml.etree import ElementTree as ET

import edits
import skinpack
from blueprint import atomic_save, validate_name

SUFFIX = ".ssmodule.xml"
LIMIT = 64 * 1024 * 1024


class _ModuleTree(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("组合文件不能包含 DTD 声明。")


@dataclass(frozen=True)
class Module:
    name: str
    description: str
    created: str
    source: str
    token: str
    data: edits.Clipboard
    artwork: dict[str, tuple[str, str, bytes]]

    def info(self, catalog=None):
        clip = self.data
        stored = {child for item in clip.entities.values() for child in edits._contents(item)}
        wires = sum(
            (n not in stored and edits._child(item, "wire") is not None)
            + len(edits._children(edits._child(item, "circuitbox"), "wire"))
            for n, item in clip.entities.items()
        )
        info = dict(
            name=self.name, description=self.description, created=self.created, source=self.source,
            token=self.token, anchor=clip.anchor, packages=list(clip.packages), selected=clip.selected,
            count=len(clip.selected), total=len(clip.entities), textures=len(self.artwork), wires=wires,
        )
        if catalog is not None:
            missing = set()
            for node in clip.entities.values():
                if node.tag not in ("Item", "Structure"):
                    continue
                identifier = edits._get(node, "identifier").lower()
                key = catalog.key(node.tag, identifier)
                if key not in self.artwork and catalog.prefabs.get(key, {}).get("kind") != node.tag:
                    missing.add(identifier or edits._get(node, "name") or "#" + edits._get(node, "ID"))
            if missing:
                info["missing"] = sorted(missing)
        return info

    def skins(self, catalog):
        skins = {
            key: skinpack._make(catalog, base, png, name, key)
            for key, (base, name, png) in self.artwork.items()
        }
        for node in self.data.entities.values():
            key = edits._get(node, "identifier").lower()
            if key in skins and skins[key].prefab["kind"] != node.tag:
                raise ValueError(f"贴图「{skins[key].name}」与部件类型不符。")
            if skinpack._SKIN_ID.fullmatch(key) and key not in skins and key not in catalog.prefabs:
                raise ValueError(f"组合「{self.name}」缺少自定义贴图 {key}。")
        return skins


def read_xml(data: bytes):
    if len(data) > LIMIT:
        raise ValueError("组合文件超过 64 MiB。")
    try:
        tree = _ModuleTree(insert_comments=True, insert_pis=True)
        return ET.fromstring(data, parser=ET.XMLParser(target=tree))
    except (ET.ParseError, LookupError) as error:
        raise ValueError(f"无法解析组合 XML · {error}") from error


def read_bytes(path):
    with path.open("rb") as stream:
        if os.fstat(stream.fileno()).st_size > LIMIT:
            raise ValueError("组合文件超过 64 MiB。")
        return stream.read()


def read_entities(nodes):
    entities = {}
    for node in nodes:
        if not isinstance(node.tag, str):
            continue
        if node.tag not in {"Item", "Structure", "Hull", "Gap", "WayPoint"}:
            raise ValueError(f"组合中不支持 {node.tag}。")
        raw = edits._get(node, "ID")
        if not raw.isdecimal() or not 0 < (n := int(raw)) <= edits.MAX_ID or n in entities:
            raise ValueError(f"{node.tag} 的编号无效或重复 · {raw}")
        entities[n] = node
    return entities


def parse_module(data: bytes, filename: str) -> Module:
    root = read_xml(data)
    if root.tag != "CircuitModule" or root.get("version") != "1":
        raise ValueError("无法识别组合格式或版本。")
    name = validate_name(root.get("name"))
    if name != filename:
        raise ValueError("组合名称与文件名不一致。")
    created = root.get("created", "")
    try:
        datetime.fromisoformat(created)
        anchor = [edits._number(edits._get(root.find("Anchor"), key), key) for key in ("x", "y")]
        selected = [int(n) for n in root.findtext("Selected", "").split(",")]
    except ValueError as error:
        raise ValueError("请检查组合的创建时间、中心坐标和所选编号。") from error
    entities = read_entities(root.findall("Entities/*"))
    if len(set(selected)) != len(selected) or any(n not in entities for n in selected):
        raise ValueError("组合选区含重复或不存在的编号。")
    if root.find("Packages") is None:
        raise ValueError("组合缺少内容包列表。")
    packages = tuple(dict.fromkeys(p.text.strip() for p in root.findall("Packages/Package") if p.text))
    clip = edits.Clipboard(entities, selected, anchor, [], packages)
    artwork = {}
    identifiers = {
        edits._get(node, "identifier").lower() for node in entities.values() if node.tag in ("Item", "Structure")
    }
    for skin in root.findall("Skins/Skin"):
        key = skin.get("identifier", "")
        if not skinpack._SKIN_ID.fullmatch(key) or key in artwork or key not in identifiers:
            raise ValueError(f"组合贴图标识符无效、重复或未使用 · {key}")
        try:
            png = base64.b64decode(skin.text or "", validate=True)
        except ValueError as error:
            raise ValueError(f"贴图数据损坏 · {key}") from error
        artwork[key] = (skin.get("base", ""), skin.get("name", ""), png)
    token = blake2s(data, digest_size=16).hexdigest()
    return Module(name, root.get("description", ""), created, root.get("source", ""), token, clip, artwork)


class ModuleLibrary:
    def __init__(self, root=None):
        if root is None:
            root = os.environ.get("SUBSTUDIO_MODULES") or Path(os.environ["LOCALAPPDATA"]) / "SubStudio/Modules"
        self.root = Path(os.path.abspath(root))

    def _paths(self):
        if any(p.is_symlink() or p.is_junction() for p in (self.root, *self.root.parents)):
            raise ValueError("组合库不能使用链接目录。")
        return sorted(self.root.glob(f"*{SUFFIX}"), key=lambda p: p.name.casefold())

    def _find(self, name):
        target = validate_name(name).lower() + SUFFIX
        return next((p for p in self._paths() if p.name.lower() == target), None)

    def _read(self, path):
        if path.is_symlink() or not path.is_file() or path.resolve().parent != self.root.resolve():
            raise ValueError("请选择组合库中的普通文件。")
        return parse_module(read_bytes(path), path.name[:-len(SUFFIX)])

    def save(self, name, clip, *, skins=None, description="", source="", dry_run=False):
        if self._find(name) is not None:
            raise ValueError(f"已有同名组合「{name}」，请换一个名称。")
        if not isinstance(description, str) or not isinstance(source, str):
            raise ValueError("组合说明和来源须为文本。")
        root = ET.Element(
            "CircuitModule", version="1", name=name, description=description,
            created=datetime.now().astimezone().isoformat(timespec="seconds"), source=source,
        )
        ET.SubElement(root, "Anchor", x=str(clip.anchor[0]), y=str(clip.anchor[1]))
        packages = ET.SubElement(root, "Packages")
        for package in clip.packages:
            ET.SubElement(packages, "Package").text = package
        ET.SubElement(root, "Selected").text = edits._csv(clip.selected)
        entities = ET.SubElement(root, "Entities")
        entities.extend(clip.entities.values())
        edits._validate_properties(entities)
        if skins:
            bank = ET.SubElement(root, "Skins")
            for skin in skins.values():
                node = ET.SubElement(bank, "Skin", identifier=skin.identifier, base=skin.base_key, name=skin.name)
                node.text = base64.b64encode(skin.png).decode("ascii")
        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        module = parse_module(data, name)
        if not dry_run:
            self.root.mkdir(parents=True, exist_ok=True)
            atomic_save(self.root / (name + SUFFIX), data)
        return module.info()

    def scan(self, catalog=None):
        rows, warnings = [], []
        for path in self._paths():
            try:
                rows.append(self._read(path).info(catalog))
            except (ValueError, OSError) as error:
                warnings.append(f"{path.name} · {error}")
        return rows, warnings

    def _locate(self, name):
        path = self._find(name)
        if path is None:
            raise ValueError(f"找不到组合「{name}」。")
        return path

    def load(self, name):
        return self._read(self._locate(name))

    def get(self, name):
        return self.load(name).info()

    def delete(self, name, *, token=None):
        path = self._locate(name)
        module = self._read(path)
        if module.token != token:
            raise ValueError(f"组合「{name}」已变化，请重新检查。")
        path.unlink()
        return module.info()
