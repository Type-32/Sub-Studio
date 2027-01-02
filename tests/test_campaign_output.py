import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from blueprint import (
    DEFAULT_GAME,
    Library,
    decode,
    encode,
    installed_version,
    new_design,
)
from campaign_output import CampaignOutput
from installation import BASE


class CampaignOutputTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.desktop = self.home / "重定向的桌面"
        self.library = Library(self.home, self.home / "Projects", self.home / "Save/sub")
        self.output = CampaignOutput(self.library, "1.15.41.0", self.desktop)
        calendar = self.enterContext(patch("campaign_output.date"))
        calendar.today.return_value = date(2027, 1, 9)
        self.save = "联机战役.save"
        self.root = new_design("原鲸级", "Player", "1.15.41.0", "Vanilla")
        ET.SubElement(self.root, "Hull", ID="1", rect="-120,80,240,160")
        ET.SubElement(self.root, "Item", ID="2", identifier="lamp", rect="0,0,32,48")
        self.ship = encode(self.root)

    def test_read_only_plan_and_independent_destinations(self):
        name = "联机战役27.1.9 原鲸级"
        plan = self.output.plan(self.save, self.ship)
        self.assertEqual(plan["modName"], name)
        self.assertEqual(plan["desktopName"], name + ".sub")
        self.assertEqual(plan["referenceName"], name + ".sub")
        self.assertFalse(list(self.home.iterdir()))
        desktop = self.output.extract(self.save, self.ship, "desktop", plan)
        self.assertEqual(Path(desktop["path"]), self.desktop / (name + ".sub"))
        self.assertEqual(Path(desktop["reference"]), self.library.extracted / (name + ".sub"))
        self.assertEqual(Path(desktop["path"]).read_bytes(), self.ship)
        self.assertFalse(self.library.locals.exists())
        output = self.output.extract(self.save, self.ship, "local", plan)
        self.assertEqual(output["reference"], desktop["reference"])
        self.assertEqual(Path(output["reference"]).read_bytes(), self.ship)
        folder = self.library.locals / name
        self.assertEqual(Path(output["folder"]), folder)
        mod = ET.parse(folder / "filelist.xml").getroot()
        self.assertEqual(mod.get("name"), name)
        self.assertEqual(mod.find("Submarine").get("file"), f"%ModDir%/{name}.sub")
        sub = decode(Path(output["path"]).read_bytes())
        self.assertEqual(sub.get("name"), name)
        sub.set("name", self.root.get("name"))
        self.assertEqual(ET.tostring(sub), ET.tostring(self.root))

    def test_player_type_normalized_only_for_local_mod(self):
        self.root.set("type", "player")
        ship = encode(self.root)
        output = self.output.extract(self.save, ship, "local")
        self.assertEqual(decode(Path(output["path"]).read_bytes()).get("type"), "Player")
        self.assertEqual(Path(output["reference"]).read_bytes(), ship)

    def test_preserves_previous_exports_and_player_edits(self):
        first = self.output.extract(self.save, self.ship, "local")
        edited = Path(first["path"])
        edited.write_bytes(b"player edits")
        second = self.output.extract(self.save, self.ship, "local")
        self.assertEqual(edited.read_bytes(), b"player edits")
        self.assertNotEqual(first["folder"], second["folder"])
        self.assertEqual(first["reference"], second["reference"])
        self.root.set("price", "12400")
        newer = encode(self.root)
        result = self.output.extract(self.save, newer, "desktop")
        self.assertNotEqual(first["reference"], result["reference"])
        self.assertEqual(Path(first["reference"]).read_bytes(), self.ship)
        self.assertEqual(Path(result["reference"]).read_bytes(), newer)
        repeat = self.output.extract(self.save, newer, "desktop")
        self.assertNotEqual(result["path"], repeat["path"])
        self.assertEqual(result["reference"], repeat["reference"])

    def test_long_unicode_names_keep_date_and_valid_utf16(self):
        self.root.set("name", "💡潜艇" * 7)
        ship = encode(self.root)
        for save in ("中文.SAVE", "超长战役名称" * 9 + ".save"):
            with self.subTest(save=save):
                plan = self.output.plan(save, ship)
                self.assertEqual(plan["desktopName"], f"{save[:-5]}27.1.9 {self.root.get('name')}.sub")
                first = self.output.extract(save, ship, "local", plan)
                second = self.output.extract(save, ship, "local")
                for result in (first, second):
                    name = result["name"]
                    self.assertIn("27.1.9 💡", name)
                    self.assertLessEqual(len(name.encode("utf-16-le")), 60)
                    self.assertEqual(Path(result["path"]).stem, name)
                    self.assertEqual(decode(Path(result["path"]).read_bytes()).get("name"), name)

    def test_invalid_source_and_stale_destination_never_overwrite(self):
        for save in ("../escape.save", r"X:\campaign.save", ".save", "bad:dir.save", "save.bk0"):
            with self.assertRaises(ValueError):
                self.output.plan(save, self.ship)
        self.root.set("name", r"..\unsafe")
        with self.assertRaises(ValueError):
            self.output.extract(self.save, encode(self.root), "local")
        with self.assertRaises(ValueError):
            self.output.extract(self.save, self.ship, "../")
        self.assertFalse(list(self.home.iterdir()))
        plan = self.output.plan(self.save, self.ship)
        self.desktop.mkdir()
        busy = self.desktop / plan["desktopName"]
        busy.write_bytes(b"new content")
        with self.assertRaisesRegex(ValueError, "文件名已变化"):
            self.output.extract(self.save, self.ship, "desktop", plan)
        self.assertEqual(busy.read_bytes(), b"new content")
        self.assertFalse(self.library.extracted.exists())

    def test_failed_output_does_not_leave_new_reference(self):
        self.library.locals.write_bytes(b"not a directory")
        with self.assertRaises(OSError):
            self.output.extract(self.save, self.ship, "local")
        self.assertFalse(list(self.library.extracted.glob("*.sub")))
        desktop = self.output.extract(self.save, self.ship, "desktop")
        with self.assertRaises(OSError):
            self.output.extract(self.save, self.ship, "local")
        self.assertEqual(Path(desktop["reference"]).read_bytes(), self.ship)

    @unittest.skipUnless(
        (DEFAULT_GAME / "Barotrauma.dll").is_file()
        and (DEFAULT_GAME / "Content/Submarines/Dugong.sub").is_file()
        and shutil.which("pwsh"),
        "需要游戏和 PowerShell 7",
    )
    def test_game_reads_campaign_mod_with_chinese_name(self):
        output = CampaignOutput(self.library, installed_version(DEFAULT_GAME), self.desktop)
        ship = (DEFAULT_GAME / "Content/Submarines/Dugong.sub").read_bytes()
        result = output.extract("深海远征.save", ship, "local")
        process = subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(BASE / "tests/Test-GameFiles.ps1"),
                "-GameDir",
                str(DEFAULT_GAME),
                "-PackageRoot",
                str(self.library.locals),
            ],
            text=True,
            encoding="utf-8",
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertIn(result["name"] + " Player SubmarineFile", process.stdout)
