import gzip
import os
import shutil
import struct
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET

import save_reader
from blueprint import DEFAULT_GAME, decode, encode, new_design
from campaign_import import READER_ENV, _read_with_powershell, read_campaign
from installation import BASE

BAD_ARCHIVE = "无法解压这份存档，请选择完整的《潜渊症》战役存档。"
BAD_SESSION = "存档中的 gamesession.xml 缺失或无法读取。"
BAD_NAME = "存档中的主艇名称无效"


def make_ship(name="深海一号", kind="Player"):
    return encode(new_design(name, kind, "1.15.41.0", "Vanilla"))


def session_xml(name="深海一号", children=(), **attrs):
    root = ET.Element("Gamesession", {"submarine": name, **attrs})
    for tag in children:
        ET.SubElement(root, tag)
    return ET.tostring(root, encoding="utf-8")


def record(name, data):
    encoded = name.encode("utf-16-le")
    return struct.pack("<i", len(encoded) // 2) + encoded + struct.pack("<i", len(data)) + data


def make_save(entries):
    payload = BytesIO()
    for name, data in entries:
        payload.write(record(name, data))
    return gzip.compress(payload.getvalue())


def save_entries(ship, name="深海一号", children=(), **attrs):
    return [("gamesession.xml", session_xml(name, children, **attrs)), (f"{name}.sub", ship)]


class SaveReaderTests(unittest.TestCase):
    def setUp(self):
        self.ship = make_ship("深海一号")

    def parse(self, entries):
        return save_reader.parse_save(make_save(entries))

    def test_singleplayer_and_multiplayer_flags(self):
        for flag, expected in (("false", "singleplayer"), ("true", "multiplayer"), ("True", "multiplayer"), ("FALSE", "singleplayer")):
            with self.subTest(flag=flag):
                mode, ship = self.parse(save_entries(self.ship, ismultiplayer=flag))
                self.assertEqual(mode, expected)
                self.assertEqual(ship, self.ship)

    def test_mode_falls_back_to_child_elements(self):
        cases = (
            (("MultiPlayerCampaign",), "multiplayer"),
            (("SinglePlayerCampaign",), "singleplayer"),
            (("GameMode",), "singleplayer"),
            (("OwnedSubmarines", "SinglePlayerCampaign"), "singleplayer"),
            (("OwnedSubmarines",), "unknown"),
            ((), "unknown"),
        )
        for children, expected in cases:
            with self.subTest(children=children):
                mode, _ = self.parse(save_entries(self.ship, children=children))
                self.assertEqual(mode, expected)
        mode, _ = self.parse(save_entries(self.ship, children=("MultiPlayerCampaign",), ismultiplayer="false"))
        self.assertEqual(mode, "singleplayer")

    def test_missing_or_broken_gamesession(self):
        for entries in (
            [("深海一号.sub", self.ship)],
            [("gamesession.xml", b"not xml"), ("深海一号.sub", self.ship)],
            [("gamesession.xml", "<Other submarine='深海一号'/>".encode("utf-8")), ("深海一号.sub", self.ship)],
            [("gamesession.xml", "<Gamesession submarine='深海一号'".encode("utf-8")), ("深海一号.sub", self.ship)],
        ):
            with self.subTest(entries=[name for name, _ in entries]):
                with self.assertRaisesRegex(ValueError, BAD_SESSION):
                    self.parse(entries)

    def test_invalid_submarine_name(self):
        for name in (None, "", "a/b", "a\\b", "a:b", "a*b", "a?b", 'a"b', "a<b", "a>b", "a|b", ".", ".."):
            with self.subTest(name=name):
                attrs = {} if name is None else {"submarine": name}
                session = ET.tostring(ET.Element("Gamesession", attrs), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, BAD_NAME):
                    self.parse([("gamesession.xml", session)])

    def test_missing_ship_entry(self):
        entries = [("gamesession.xml", session_xml("不存在的艇")), ("深海一号.sub", self.ship)]
        with self.assertRaisesRegex(ValueError, "存档中找不到当前主艇「不存在的艇」。"):
            self.parse(entries)

    def test_ship_type_and_missing_default(self):
        root = new_design("深海一号", "Player", "1.15.41.0", "Vanilla")
        for kind, expected in (("Player", True), ("player", True)):
            with self.subTest(kind=kind):
                root.set("type", kind)
                mode, ship = self.parse(save_entries(encode(root), ismultiplayer="false"))
                self.assertEqual((mode, ship), ("singleplayer", encode(root)))
        for kind in ("EnemySubmarine", "Wreck", "Dugong", ""):
            with self.subTest(kind=kind):
                root.set("type", kind)
                with self.assertRaisesRegex(ValueError, "无法读取当前主艇「深海一号」，请检查存档中的潜艇文件。"):
                    self.parse(save_entries(encode(root)))
        root.attrib.pop("type", None)
        mode, ship = self.parse(save_entries(encode(root)))
        self.assertEqual(ship, encode(root))

    def test_ship_name_mismatch_and_corrupt_sub(self):
        other = make_ship("另一艘")
        lower = make_ship("abc")
        good = encode(new_design("深海一号", "Player", "1.15.41.0", "Vanilla"))
        cases = (
            ("root name differs", other, "深海一号"),
            ("case differs", lower, "ABC"),
        )
        for label, ship, session_name in cases:
            with self.subTest(label=label):
                with self.assertRaisesRegex(ValueError, f"无法读取当前主艇「{session_name}」"):
                    self.parse(save_entries(ship, name=session_name))

        missing_name = new_design("深海一号", "Player", "1.15.41.0", "Vanilla")
        missing_name.attrib.pop("name")
        corrupt = gzip.compress(b"<Other/>")
        truncated = good[: len(good) // 2]
        for ship in (encode(missing_name), corrupt, truncated, b"not gzip"):
            with self.subTest(ship=ship[:8]):
                with self.assertRaisesRegex(ValueError, "无法读取当前主艇「深海一号」，请检查存档中的潜艇文件。"):
                    self.parse(save_entries(ship))

    def test_bad_archive_and_truncated_records(self):
        good = make_save(save_entries(self.ship))
        for data in (
            b"",
            b"not a gzip stream",
            good[: len(good) // 2],
            gzip.compress(b"garbage"),
            gzip.compress(record("gamesession.xml", b"x")[:-3]),
            gzip.compress(b"\x04\x00\x00\x00ab"),
            gzip.compress(b"\x02\x00\x00\x00\x00\x00\x00\x00"),
        ):
            with self.subTest(data=data[:12]):
                with self.assertRaisesRegex(ValueError, BAD_ARCHIVE):
                    save_reader.parse_save(data)

    def test_length_fields_rejected(self):
        def gz(payload):
            return gzip.compress(payload)

        name = "深海一号".encode("utf-16-le")
        cases = (
            gz(struct.pack("<i", 0)),
            gz(struct.pack("<i", -3)),
            gz(struct.pack("<i", 5000)),
            gz(struct.pack("<i", 5) + name[:6]),
            gz(struct.pack("<i", len(name) // 2) + name + struct.pack("<i", -1)),
            gz(struct.pack("<i", len(name) // 2) + name + struct.pack("<i", 600 * 1024 * 1024)),
            gz(struct.pack("<i", len(name) // 2) + name + struct.pack("<i", 100) + b"x" * 50),
        )
        for data in cases:
            with self.subTest(data=data[:16]):
                with self.assertRaisesRegex(ValueError, BAD_ARCHIVE):
                    save_reader.parse_save(data)

    def test_duplicate_entries_rejected(self):
        entries = [("gamesession.xml", session_xml()), ("gamesession.xml", session_xml()), ("深海一号.sub", self.ship)]
        with self.assertRaisesRegex(ValueError, "存档中存在重复条目「gamesession.xml」"):
            self.parse(entries)

    def test_unsafe_entry_names_rejected(self):
        for name in ("../evil.sub", "..\\evil.sub", "/etc/passwd", "C:\\Windows\\x", "sub/dir.txt", "..", "."):
            with self.subTest(name=name):
                entries = [("gamesession.xml", session_xml()), (name, b"x")]
                with self.assertRaisesRegex(ValueError, "不安全的条目名称"):
                    self.parse(entries)

    def test_unicode_and_space_names_preserved(self):
        for name in ("💡潜艇", "好友 #1", "Test Sub"):
            with self.subTest(name=name):
                ship = make_ship(name)
                mode, data = self.parse(save_entries(ship, name=name, ismultiplayer="true"))
                self.assertEqual((mode, data), ("multiplayer", ship))

    def test_read_save_reads_file_and_rejects_missing(self):
        with TemporaryDirectory() as tmp:
            save = Path(tmp) / "测试.save"
            save.write_bytes(make_save(save_entries(self.ship, ismultiplayer="false")))
            self.assertEqual(save_reader.read_save(save), ("singleplayer", self.ship))
            with self.assertRaisesRegex(ValueError, "无法读取战役存档"):
                save_reader.read_save(Path(tmp) / "missing.save")


class ReaderSelectionTests(unittest.TestCase):
    def test_default_reader_uses_python_without_game_directory(self):
        ship = make_ship("深海一号")
        with TemporaryDirectory() as tmp:
            save = Path(tmp) / "campaign.save"
            save.write_bytes(make_save(save_entries(ship, ismultiplayer="false")))
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop(READER_ENV, None)
                self.assertEqual(read_campaign(save, Path(tmp) / "不存在的游戏目录"), ("singleplayer", ship))

    def test_python_value_is_explicit_default(self):
        ship = make_ship("深海一号")
        with TemporaryDirectory() as tmp:
            save = Path(tmp) / "campaign.save"
            save.write_bytes(make_save(save_entries(ship, ismultiplayer="true")))
            with patch.dict(os.environ, {READER_ENV: " Python "}):
                self.assertEqual(read_campaign(save, Path("game")), ("multiplayer", ship))

    def test_powershell_switch_uses_script_reader(self):
        with patch.dict(os.environ, {READER_ENV: "PowerShell"}), patch(
            "campaign_import._read_with_powershell", return_value=("singleplayer", b"ship")
        ) as reader:
            self.assertEqual(read_campaign(Path("x.save"), Path("game")), ("singleplayer", b"ship"))
            reader.assert_called_once_with(Path("x.save"), Path("game"))

    def test_unknown_reader_is_rejected(self):
        with patch.dict(os.environ, {READER_ENV: "ruby"}):
            with self.assertRaisesRegex(ValueError, "未知的战役存档读取器"):
                read_campaign(Path("x.save"), Path("game"))


@unittest.skipUnless(
    shutil.which("pwsh")
    and (DEFAULT_GAME / "Barotrauma.dll").is_file()
    and (DEFAULT_GAME / "Content/Submarines/Dugong.sub").is_file()
    and (BASE / "desktop/ReadCampaign.ps1").is_file(),
    "需要游戏和 PowerShell 7",
)
class PowerShellEquivalenceTests(unittest.TestCase):
    def test_matches_powershell_reader_on_synthetic_saves(self):
        original = (DEFAULT_GAME / "Content/Submarines/Dugong.sub").read_bytes()
        for multiplayer, ship_name in ((False, "深海一号"), (True, "好友 #1")):
            with self.subTest(name=ship_name):
                root = decode(original)
                root.set("name", ship_name)
                ship = encode(root)
                mode = "multiplayer" if multiplayer else "singleplayer"
                data = make_save(save_entries(ship, name=ship_name, ismultiplayer="true" if multiplayer else "false"))
                with TemporaryDirectory() as tmp:
                    save = Path(tmp).resolve() / "测试.save"
                    save.write_bytes(data)
                    self.assertEqual(save_reader.read_save(save), (mode, ship))
                    self.assertEqual(_read_with_powershell(save, DEFAULT_GAME), (mode, ship))


if __name__ == "__main__":
    unittest.main()
