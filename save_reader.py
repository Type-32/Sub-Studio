"""纯 Python 读取《潜渊症》.save 战役存档中的主艇与战役模式。

存档是 gzip 流，解压后为一串二进制记录：int32 小端（名称的 UTF-16 码元数）、
UTF-16LE 名称、int32 小端（内容字节数）、内容字节。这里不依赖游戏程序集或
PowerShell，直接解析记录并复刻 desktop/ReadCampaign.ps1 的结果与错误文案。

与脚本的一个已知差异：脚本把解析后的 XML 根元素直接传给 SubmarineInfo，
IsFileCorrupted 在这条路径上恒为 false；这里按同样的语义只校验 XML 本身。
"""

from __future__ import annotations

import gzip
import io
import struct
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

from blueprint import decode

_UNPACK = struct.Struct("<i").unpack

_BAD_ARCHIVE = "无法解压这份存档，请选择完整的《潜渊症》战役存档。"
_BAD_SESSION = "存档中的 gamesession.xml 缺失或无法读取。"
_BAD_NAME = "存档中的主艇名称无效"
_BAD_SHIP = "无法读取当前主艇「{}」，请检查存档中的潜艇文件。"

# 防护上限：正常战役存档的条目名只有几十个码元、总解压大小多为数 MB。
_MAX_ENTRIES = 10_000
_MAX_NAME_UNITS = 1024
_MAX_ENTRY = 512 * 1024 * 1024
_MAX_TOTAL = 1024 * 1024 * 1024

# .NET 在 Windows 上 Path.GetInvalidFileNameChars() 的字符集。
_INVALID_FILENAME = frozenset('"<>|:*?\\/' + "".join(chr(code) for code in range(32)))


def _local(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _entries(data: bytes) -> dict[str, bytes]:
    if not data:
        raise ValueError(_BAD_ARCHIVE)
    entries: dict[str, bytes] = {}
    total = 0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as archive:
            while True:
                header = archive.read(4)
                if not header:
                    break
                if len(header) != 4:
                    raise ValueError(_BAD_ARCHIVE)
                (units,) = _UNPACK(header)
                if units <= 0 or units > _MAX_NAME_UNITS:
                    raise ValueError(_BAD_ARCHIVE)
                raw_name = archive.read(units * 2)
                if len(raw_name) != units * 2:
                    raise ValueError(_BAD_ARCHIVE)
                try:
                    name = raw_name.decode("utf-16-le")
                except UnicodeDecodeError:
                    raise ValueError(_BAD_ARCHIVE) from None
                size_bytes = archive.read(4)
                if len(size_bytes) != 4:
                    raise ValueError(_BAD_ARCHIVE)
                (size,) = _UNPACK(size_bytes)
                if size < 0 or size > _MAX_ENTRY or total + size > _MAX_TOTAL or len(entries) >= _MAX_ENTRIES:
                    raise ValueError(_BAD_ARCHIVE)
                content = archive.read(size)
                if len(content) != size:
                    raise ValueError(_BAD_ARCHIVE)
                total += size
                if any(ch in _INVALID_FILENAME for ch in name) or name in (".", ".."):
                    raise ValueError(f"存档包含不安全的条目名称「{name}」，已拒绝读取。")
                if name in entries:
                    raise ValueError(f"存档中存在重复条目「{name}」，无法读取。")
                entries[name] = content
    except ValueError:
        raise
    except (OSError, EOFError, zlib.error) as error:
        raise ValueError(_BAD_ARCHIVE) from error
    return entries


def _mode(session: ET.Element) -> str:
    flag = session.get("ismultiplayer")
    if flag is not None:
        lowered = flag.casefold()
        if lowered == "true":
            return "multiplayer"
        if lowered == "false":
            return "singleplayer"
    for child in session:
        tag = _local(child.tag).casefold()
        if tag == "multiplayercampaign":
            return "multiplayer"
        if tag in ("singleplayercampaign", "gamemode"):
            return "singleplayer"
    return "unknown"


def parse_save(data: bytes) -> tuple[str, bytes]:
    """从 .save 的字节解析出 (战役模式, 主艇 .sub 的原始字节)。"""
    entries = _entries(data)

    raw_session = entries.get("gamesession.xml")
    if raw_session is None:
        raise ValueError(_BAD_SESSION)
    try:
        session = ET.fromstring(raw_session)
    except ET.ParseError:
        raise ValueError(_BAD_SESSION) from None
    if _local(session.tag) != "Gamesession":
        raise ValueError(_BAD_SESSION)

    name = session.get("submarine")
    if not name or any(ch in _INVALID_FILENAME for ch in name) or name in (".", ".."):
        raise ValueError(_BAD_NAME)
    ship = entries.get(f"{name}.sub")
    if ship is None:
        raise ValueError(f"存档中找不到当前主艇「{name}」。")

    try:
        root = decode(ship)
    except ValueError:
        raise ValueError(_BAD_SHIP.format(name)) from None
    if _local(root.tag) != "Submarine" or root.get("name") != name:
        raise ValueError(_BAD_SHIP.format(name))
    # 脚本用 PowerShell 的 -ne 比较枚举，不区分大小写；缺失时游戏的默认值为 Player。
    if root.get("type", "Player").casefold() != "player":
        raise ValueError(_BAD_SHIP.format(name))
    return _mode(session), ship


def read_save(path: Path) -> tuple[str, bytes]:
    """读取 .save 文件并返回 (战役模式, 主艇 .sub 的原始字节)。"""
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        raise ValueError(f"无法读取战役存档 · {error}") from error
    return parse_save(data)
