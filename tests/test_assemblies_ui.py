import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests import test_editor as editor


@unittest.skipIf(getattr(editor.EditorTests, "__unittest_skip__", False), "需要本机游戏。")
class AssemblyUITests(unittest.TestCase):
    setUpClass = classmethod(editor.EditorTests.setUpClass.__func__)
    window = editor.EditorTests.window
    wait_for_workspace = editor.EditorTests.wait_for_workspace
    state = editor.EditorTests.state
    call = editor.EditorTests.call
    wait_state = editor.EditorTests.wait_state
    edit = editor.EditorTests.edit
    screen = editor.EditorTests.screen
    inspect = editor.EditorTests.inspect

    def setUp(self):
        editor.EditorTests.setUp(self)
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(self.editor.studio.modules, "root", self.home / "组合"))
        self.page.emulate_media(reduced_motion="reduce")

    def test_game_library_without_blueprint(self):
        p = self.page
        self.call("close", discard=True)
        p.locator('[data-start="import"]').click()
        p.locator("#choose-assembly").click()
        p.locator("#module-filter").fill("airlockpump")
        p.locator(".module-preview img").wait_for()
        self.assertFalse(self.state()["hasDocument"])
        self.assertFalse(p.locator("#remove-module").is_visible())
        self.assertFalse(p.locator("#confirm").is_visible())
        p.locator("#assembly-name").fill("备用气闸水泵")
        p.locator("#assembly-name").press("Enter")
        p.locator('[data-module-source="saved"].active').wait_for()
        p.locator('.module-preview img[alt="备用气闸水泵"]').wait_for()
        module, = self.call("module_list")["items"]
        self.assertEqual(module["name"], "备用气闸水泵")
        self.assertGreater(module["wires"], 0)
        self.assertFalse(self.state()["hasDocument"])
        p.keyboard.press("Escape")
        self.call("new", name="插入测试", kind="Player")
        p.locator("[data-action=modules]").click()
        p.locator('.module-preview img[alt="备用气闸水泵"]').wait_for()
        with self.edit():
            p.locator("#confirm").click()
        self.assertEqual(len(self.state()["selected"]), module["count"])
        self.assertTrue(any(e.get("wire") for e in self.call("scene")["entities"]))

    def test_xml_at_context_point_then_undo(self):
        p = self.page
        source = self.home / "多组.XML"
        source.write_text("""<ItemAssemblies>
            <ItemAssembly name="开关"><Item identifier="button" ID="1" rect="-16,16,32,32"/></ItemAssembly>
            <ItemAssembly name="备用接线盒"><Item identifier="junctionbox" ID="1" rect="-24,40,48,80"/></ItemAssembly>
        </ItemAssemblies>""", encoding="utf8")
        self.call("copy", ids=[240])
        before = self.state()
        self.call("new", kind="Player", name="组合放置", discard=True)
        self.call("focus", ids=[], rect=[-512, 320, 1024, 640], mode="design")
        p.evaluate("SubStudio.ready()")
        p.mouse.click(*self.screen([128, 64]), button="right")
        p.locator("[data-menu=insert-module]").click()
        with p.expect_file_chooser() as picker:
            p.locator("#module-xml").click()
        picker.value.set_files(source)
        p.locator('[data-module-source="file"].active').wait_for()
        p.locator("#module-filter").fill("接线盒")
        p.locator('.module-preview img[alt="备用接线盒"]').wait_for()
        self.assertFalse(p.locator("#remove-module").is_visible())
        with self.edit():
            p.locator("#confirm").click()
        box, = self.state()["selected"]
        self.assertEqual(self.inspect(box)["rect"], [104, 104, 48, 80])
        self.assertEqual(self.state()["clipboard"], before["clipboard"])
        self.assertEqual(self.call("module_list")["items"], [])
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertFalse(self.call("scene")["entities"])

    def test_unknown_parts_and_invalid_xml_keep_selection(self):
        p = self.page
        self.call("edit", operations=[{"op": "move", "ids": [240], "dx": 16, "dy": 0}], dryRun=False)
        self.call("focus", ids=[240], mode="design")
        before = self.state()
        p.locator('header [data-action="import"]').click()
        source = self.home / "装饰.XML"
        source.write_text('<ItemAssembly name="招牌"><Item identifier="unknown_sign" ID="3" rect="0,0,16,16"/></ItemAssembly>', encoding="utf8")
        p.locator("#input").set_input_files(source)
        p.locator(".module-missing").filter(has_text="unknown_sign").wait_for()
        self.assertTrue(p.locator("#confirm").is_disabled())
        p.locator("#import-module").click()
        p.locator('[data-module-source="saved"].active').wait_for()
        p.locator(".module-missing").filter(has_text="unknown_sign").wait_for()
        self.assertTrue(p.locator("#confirm").is_disabled())
        source.write_text("<Characters/>", encoding="utf8")
        p.locator("#module-file").set_input_files(source)
        p.locator(".dialog-error").wait_for()
        p.keyboard.press("Escape")
        p.locator("#modal").wait_for(state="hidden")
        after = self.state()
        for key in ("name", "revision", "selected", "dirty"):
            self.assertEqual(after[key], before[key])
