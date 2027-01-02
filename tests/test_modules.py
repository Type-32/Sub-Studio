import asyncio
import base64
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET

from PIL import Image

from agent import Client, mcp_server
from blueprint import DEFAULT_GAME, decode, encode, new_design
from catalog import Catalog
from edits import apply, copy_selection
from modules import ModuleLibrary, SUFFIX
from scene import Scene
from studio import Studio

GAME = Path(os.environ.get("BAROTRAUMA_DIR", DEFAULT_GAME))
ASSEMBLY = GAME / "Content/Items/Assemblies/DockingHatchDelayed.xml"

SOURCE = """<Submarine name="主艇" requiredcontentpackages="Vanilla">
  <Item ID="1" name="" identifier="button" rect="-10,12,20,24" linked="2,3">
    <ConnectionPanel><output name="signal_out"><link w="4" i="1"/><link w="5" i="0"/></output></ConnectionPanel>
    <Controller PermanentSaveId="421"/>
  </Item>
  <Item ID="2" name="" identifier="pump" rect="54,12,20,24" linked="1">
    <ConnectionPanel><input name="set_active"><link w="4" i="0"/></input></ConnectionPanel>
    <Pump MaxFlow="150"/>
  </Item>
  <Item ID="3" name="" identifier="pump" rect="246,12,20,24">
    <ConnectionPanel><input name="set_active"><link w="5" i="1"/></input></ConnectionPanel>
  </Item>
  <Item ID="4" name="" identifier="redwire" rect="0,0,0,0"><Wire nodes="64;0;32;80;0;0"/></Item>
  <Item ID="5" name="" identifier="redwire" rect="0,0,0,0"><Wire nodes="0;0;256;0"/></Item>
</Submarine>"""


class ModuleTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        content = home / "Content"
        content.mkdir()
        self.png = content / "button.png"
        Image.new("RGBA", (20, 24), "orange").save(self.png)
        (content / "Vanilla.xml").write_text(
            '<contentpackage name="Vanilla"><Item file="Content/Items.xml"/></contentpackage>', encoding="utf-8"
        )
        (content / "Items.xml").write_text("""<Items>
          <Item identifier="button"><Sprite texture="Content/button.png" sourcerect="0,0,20,24"/>
            <ConnectionPanel><output name="signal_out"/></ConnectionPanel></Item>
          <Item identifier="pump"><Sprite sourcerect="0,0,20,24"/><Pump maxflow="40"/>
            <ConnectionPanel><input name="set_active"/></ConnectionPanel></Item>
          <Item identifier="redwire"><Sprite sourcerect="0,0,8,8"/><Wire/></Item>
        </Items>""", encoding="utf-8")
        (home / "config_player.xml").write_text(
            '<config><contentpackages><corepackage path="Content/Vanilla.xml"/></contentpackages></config>',
            encoding="utf-8",
        )
        self.editor = Studio(home, home / "Projects", home / "originals", "1.0", workshop=home / "Workshop")
        self.addCleanup(self.editor.pool.shutdown)
        self.folder = home / "Projects/.modules"
        self.open_xml(SOURCE)

    def call(self, action, **args):
        return self.editor.dispatch(dict(action=action, session=self.editor.session, revision=self.editor.revision, **args))

    def open_xml(self, xml):
        data = base64.b64encode(encode(ET.fromstring(xml))).decode()
        self.call("import", data=data, discard=True)

    def test_review_rejects_changed_paste_sources(self):
        self.call("view", window="local", sequence=1, selected=[2])
        self.call("copy", ids=[2])
        preview = self.call("propose", operations=[dict(op="paste", x=200, y=180)])
        self.call("copy", ids=[3])
        self.assertEqual(self.call("proposal_apply", window="local", id=preview["id"])["state"], "stale")
        saved = self.call("module_save", name="泵", ids=[2], dryRun=False)["module"]
        review = self.call("propose", operations=[dict(op="paste", module="泵")])
        self.call("module_delete", name="泵", token=saved["token"], dryRun=False)
        self.call("module_save", name="泵", ids=[3], dryRun=False)
        response = self.call("proposal_apply", window="local", id=review["id"])
        self.assertEqual(response["state"], "stale")
        self.assertFalse(self.editor.undo_list)
        self.assertEqual(self.editor.revision, review["revision"])

    def test_preview_insert_into_linked_sub_and_undo(self):
        token = self.call("copy", ids=[3])["clipboard"]["token"]
        revision = self.editor.revision
        save = dict(name="水泵控制", ids=[1, 2])
        self.assertFalse(self.call("module_save", **save)["committed"])
        self.assertFalse(self.folder.exists())
        saved = self.call("module_save", **save, dryRun=False)
        self.assertTrue(saved["committed"])
        self.assertEqual(saved["revision"], revision)
        self.assertEqual(saved["externalWires"], 1)
        self.assertEqual(ModuleLibrary(self.folder).get(save["name"]), saved["module"])
        self.open_xml("""<Submarine name="目标">
            <Item ID="1" name="" identifier="button" rect="0,0,20,24"/>
            <LinkedSubmarine name="子艇" originalmyport="2">
              <Item ID="1" name="" identifier="button" rect="0,0,20,24"/>
            </LinkedSubmarine></Submarine>""")
        self.call("scope", scope=0)
        insert = dict(name=save["name"], x=100, y=60)
        preview = self.call("module_insert", **insert)
        self.assertFalse(preview["committed"])
        self.assertEqual(list(self.editor.scene.entities), [1])
        done = self.call("module_insert", **insert, dryRun=False)
        self.assertTrue(done["committed"])
        self.assertEqual(done["result"]["created"], preview["result"]["created"])
        self.assertEqual(done["result"]["pasted"], [3, 4])
        button, pump, wire = list(self.editor.scene.root)[-3:]
        self.assertEqual((button.get("linked"), pump.get("linked")), ("4", "3"))
        self.assertIsNone(button.find("Controller").get("PermanentSaveId"))
        self.assertEqual(pump.find("Pump").get("MaxFlow"), "150")
        self.assertEqual([e.get("w") for e in button.findall(".//link")], ["5"])
        self.assertEqual(wire.find("Wire").get("nodes"), "132;60;100;140;68;60")
        self.assertEqual(len(self.editor.root.findall("Item")), 1)
        self.assertEqual(self.call("undo")["clipboard"]["token"], token)
        self.assertEqual(list(self.editor.scene.entities), [1])
        self.call("redo")
        self.assertEqual(self.call("module_insert", **insert, dryRun=False)["result"]["pasted"], [6, 7])

    def test_skins_follow_module_and_survive_reopening(self):
        data = base64.b64encode(self.png.read_bytes()).decode()
        keys = [self.call("texture", data=data, name=name, base=base)["key"]
                for name, base in (("按钮", "button"), ("标牌", ""), ("不用", ""))]
        result = self.call("edit", operations=[dict(op="add", identifier=k) for k in keys], dryRun=False)
        saved = self.call("module_save", name="按钮标牌", ids=result["result"]["created"][:2], dryRun=False)
        self.assertEqual(saved["module"]["textures"], 2)
        self.call("new", name="贴图新艇", kind="Player", discard=True)
        self.call("module_insert", name="按钮标牌")
        self.assertFalse(self.editor.textures.skins)
        self.call("module_insert", name="按钮标牌", dryRun=False)
        self.assertCountEqual(self.editor.textures.skins, keys[:2])
        self.call("save")
        self.call("close")
        key = self.call("library", source="project")["items"][0]["key"]
        self.call("open", key=key)
        self.assertEqual(self.editor.textures.skins[keys[0]].base_key, "button")
        self.assertEqual(self.editor.textures.skins[keys[1]].name, "标牌")
        path = self.folder / ("按钮标牌" + SUFFIX)
        document = ET.parse(path)
        document.find("Skins/Skin").set("name", "冲突")
        document.write(path, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "同标识符"):
            self.call("module_insert", name="按钮标牌", dryRun=False)
        self.assertEqual(self.editor.textures.skins[keys[0]].name, "按钮")
        self.assertEqual(len(self.editor.scene.entities), 2)

    def test_malformed_or_unrelated_files_are_not_deleted(self):
        for name in ("", "a/b", "CON", "结尾.", "字" * 31):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.call("module_save", name=name, ids=[1], dryRun=False)
        with self.assertRaises(ValueError):
            self.call("module_save", name="控制字符", description="a\v", ids=[1], dryRun=False)
        self.assertFalse(self.folder.exists())
        self.call("module_save", name="Pump", ids=[1], dryRun=False)
        with self.assertRaises(ValueError):
            self.call("module_save", name="pump", ids=[1], dryRun=False)
        other = self.folder / "另一个.xml"
        other.write_text("<contentpackage/>", encoding="utf-8")
        path = self.folder / ("错误" + SUFFIX)
        library = self.editor.modules
        for data in (b"<contentpackage/>", (self.folder / ("Pump" + SUFFIX)).read_bytes(),
                     "<!DOCTYPE CircuitModule><CircuitModule/>".encode("utf-16")):
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                library.delete("错误")
            self.assertTrue(path.exists())
        with self.assertRaises(ValueError):
            library.delete("另一个")
        self.assertTrue(other.exists())
        self.call("close")
        listed = self.editor.dispatch(dict(action="module_list"))
        self.assertEqual([m["name"] for m in listed["items"]], ["Pump"])
        self.assertEqual(len(listed["warnings"]), 1)

    def test_unreferenced_artwork_is_rejected(self):
        self.call("module_save", name="开关", ids=[1], dryRun=False)
        path = self.folder / ("开关" + SUFFIX)
        doc = ET.parse(path)
        bank = ET.SubElement(doc.getroot(), "Skins")
        skin = ET.SubElement(bank, "Skin", identifier="ss_" + "a" * 24, name="多余贴图")
        skin.text = base64.b64encode(self.png.read_bytes()).decode()
        doc.write(path, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "未使用"):
            self.call("module_insert", name="开关", dryRun=False)
        self.assertFalse(self.editor.textures.skins)

    @unittest.skipUnless(os.name == "nt", "需要 Windows 目录联接")
    def test_linked_folder_cannot_redirect_the_library(self):
        import _winapi

        self.call("module_save", name="配电", ids=[1], dryRun=False)
        library = ModuleLibrary(self.folder.parent / "联接")
        _winapi.CreateJunction(str(self.folder), str(library.root))
        with self.assertRaises(ValueError):
            library.delete("配电")
        with self.assertRaisesRegex(ValueError, "链接目录"):
            ModuleLibrary(library.root / "下级").scan()
        self.assertTrue((self.folder / ("配电" + SUFFIX)).is_file())

    def test_mcp_preview_and_commit(self):
        async def exercise():
            app = mcp_server()
            args = dict(name="配电", session=self.editor.session, revision=self.editor.revision)
            await app.call_tool("module", dict(action="save", ids=[1], **args))
            self.assertFalse(self.folder.exists())
            await app.call_tool("module", dict(action="save", ids=[1], dryRun=False, **args))
            await app.call_tool("module", dict(action="insert", **args))
            self.assertEqual(self.editor.revision, args["revision"])
            await app.call_tool("module", dict(action="insert", dryRun=False, **args))
            self.assertEqual(self.editor.revision, args["revision"] + 1)
            await app.call_tool("module", dict(action="delete", name="配电"))
            token = self.editor.modules.get("配电")["token"]
            await app.call_tool("module", dict(action="delete", name="配电", token=token, dryRun=False))
            self.assertEqual(self.editor.modules.scan(), ([], []))

        with patch.object(Client, "_ready", return_value=None), patch.object(Client, "_request", self.editor.dispatch):
            asyncio.run(exercise())

    def test_delete_checks_previewed_file(self):
        self.call("module_save", name="配电", ids=[1], dryRun=False)
        preview = self.editor.dispatch(dict(action="module_delete", name="配电"))
        self.assertFalse(preview["committed"])
        path = self.folder / ("配电" + SUFFIX)
        path.write_bytes(path.read_bytes().replace(b'description=""', b'description="new"'))
        for change in ({}, {"token": preview["module"]["token"]}):
            with self.assertRaises(ValueError):
                self.call("module_delete", name="配电", dryRun=False, **change)
            self.assertTrue(path.exists())
        token = self.call("module_get", name="配电")["module"]["token"]
        self.assertTrue(self.call("module_delete", name="配电", token=token, dryRun=False)["committed"])
        self.assertFalse(path.exists())


@unittest.skipUnless(ASSEMBLY.is_file(), "需要游戏内容包")
class CircuitModuleTests(unittest.TestCase):
    def test_vanilla_circuit_box_wires_survive_save_and_paste(self):
        catalog = Catalog(GAME, regular_paths=[])
        root = ET.parse(ASSEMBLY).getroot()
        box = int(root.find("./Item[@identifier='circuitbox']").get("ID"))
        library = ModuleLibrary(Path(self.enterContext(TemporaryDirectory())))
        info = library.save("延时对接", copy_selection(root, catalog, [box]))
        target = new_design("子艇", "Player", "1.0", "Vanilla")
        clip = library.load("延时对接").data
        result = apply(target, catalog, [dict(op="paste", x=100, y=-50)], clipboard=clip)
        pasted = result["pasted"][0]
        scene = Scene(decode(encode(target)), catalog)
        wires = scene.circuit(pasted)["wires"]
        self.assertEqual(info["wires"], len(wires))
        self.assertEqual(len(wires), len(root.findall("./Item/CircuitBox/Wire")))
        self.assertTrue(any(w["wire"] for w in wires))
        for wire in wires:
            if wire["wire"]:
                self.assertEqual(scene.get(wire["wire"])["parent"], pasted)
                self.assertCountEqual([e["id"] for e in scene.endpoints[wire["wire"]]],
                                      [wire["from"][0], wire["to"][0]])
