import base64
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

import edits
from agent import schema
from blueprint import encode
from operation_help import lookup
from studio import Studio
from tests.test_skinpack import png


class OperationHelpTests(unittest.TestCase):
    def test_rank_new_connection_and_existing_endpoint(self):
        examples = schema()
        for query, expected in (
            ("CONNECT", "connect"), ("wire", "connect"), ("新建电线", "connect"), ("如何接线？", "connect"),
            ("how do I rewire?", "rewire"), ("existing wire endpoint", "rewire"),
            ("改接电线", "rewire"), ("重新接线", "rewire"), ("调整走线", "route"),
        ):
            with self.subTest(query=query):
                first = lookup(examples, query)["items"][0]
                self.assertEqual((first["operation"], first["tool"]), (expected, "edit"))
                self.assertNotIn("example", first)
        for query in ("wire", "接线"):
            names = [row["operation"] for row in lookup(examples, query)["items"]]
            self.assertEqual(names[:2], ["connect", "rewire"])
        self.assertEqual(lookup(examples, "no_such_operation")["items"], [])
        with self.assertRaises(ValueError):
            lookup(examples, operation="no_such_operation")

    def test_detail_distinguishes_new_wire_from_rewire(self):
        examples = schema()
        new = lookup(examples, operation="connect")
        existing = lookup(examples, operation="rewire")
        self.assertNotIn("id", new["required"])
        self.assertEqual(set(existing["required"]), {"id", "from", "to"})
        self.assertIn("connect", existing["related"])
        self.assertIn("via", new["optional"])
        self.assertNotIn("via", existing["optional"])
        self.assertIn("端口", existing["constraints"])
        self.assertIn("wire", new["defaults"])

    def test_game_assembly_sources(self):
        self.assertEqual(lookup(None, "ItemAssembly")["items"][0]["operation"], "paste")
        paste = lookup(schema(), operation="paste")
        for source in ("module", "assemblyKey", "assemblyPath", "clipboard", "token"):
            self.assertIn(source, paste["optional"])

    def test_every_schema_example_previews_without_committing(self):
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        content = home / "Content"
        (content / "ContentPackages").mkdir(parents=True)
        (content / "ContentPackages/Vanilla.xml").write_text(
            '<contentpackage name="Vanilla"><Item file="Content/items.xml"/></contentpackage>', encoding="utf-8"
        )
        (content / "items.xml").write_text(ITEMS, encoding="utf-8")
        (content / "pump.png").write_bytes(png((16, 16)))
        editor = Studio(home, home / "Projects", home / "Save", "1.0", workshop=home / "Workshop")
        self.addCleanup(editor.pool.shutdown)

        def call(action, **args):
            return editor.dispatch(dict(action=action, session=editor.session, revision=editor.revision, **args))

        examples = schema()
        call("import", data=base64.b64encode(encode(ET.fromstring(BOAT))).decode())
        token = call("copy", ids=examples["clipboard"]["copy"]["ids"])["clipboard"]["token"]
        key = call("texture", base="pump", data=base64.b64encode(png()).decode())["key"]
        bindings = {"<copy.clipboard.token>": token, "<replacement.key>": key}
        revision = editor.revision
        original = ET.tostring(editor.root)
        names = [row["operation"] for row in lookup(examples)["items"]]
        self.assertCountEqual(names, edits._OPERATIONS.keys())
        source = [*examples["operationExamples"], *examples["edit"]["operations"], *examples["generate"]["operations"],
                  *examples["circuitBox"]["examples"], *examples["design"].values(), examples["clipboard"]["paste"],
                  examples["appearance"]["apply"]]
        for name in names:
            with self.subTest(operation=name):
                detail = lookup(examples, operation=name)
                example = detail["example"]
                self.assertEqual(example["op"], name)
                self.assertTrue(any(example is op for op in source))
                op = {k: bindings.get(v, v) if isinstance(v, str) else v for k, v in example.items()}
                operations = [*detail.get("setup", []), op]
                result = call("edit", operations=operations, dryRun=True)["result"]
                self.assertFalse(result["noChange"])
                self.assertFalse(result["committed"])
                if name == "connect":
                    self.assertEqual(len(result["created"]), 3)
                if name == "rewire":
                    self.assertIn(557, result["changed"])
                    self.assertFalse(result["created"] or result["deleted"])
        self.assertEqual(editor.revision, revision)
        self.assertEqual(ET.tostring(editor.root), original)


ITEMS = """<Items>
  <Item identifier="button"><Sprite sourcerect="0,0,16,16"/>
    <ConnectionPanel><output name="signal_out"/></ConnectionPanel></Item>
  <Item identifier="pump"><Sprite texture="Content/pump.png" sourcerect="0,0,16,16"/><Pump maxflow="40"/>
    <ConnectionPanel><input name="toggle"/></ConnectionPanel></Item>
  <Item identifier="redwire"><Sprite sourcerect="0,0,8,8"/><Wire/></Item>
  <Item identifier="steel" maxstacksize="8"><Sprite sourcerect="0,0,16,16"/></Item>
  <Item identifier="locker"><Sprite sourcerect="0,0,16,16"/><ItemContainer capacity="1"/></Item>
  <Item identifier="box"><Sprite sourcerect="0,0,16,16"/><ConnectionPanel><input name="power"/></ConnectionPanel></Item>
  <Item identifier="circuitbox"><Sprite sourcerect="0,0,16,16"/><CircuitBox/></Item>
  <Item identifier="logic" tags="circuitboxcomponent"><Sprite sourcerect="0,0,16,16"/><DelayComponent/>
    <ConnectionPanel><input name="signal_in"/><output name="signal_out"/></ConnectionPanel></Item>
</Items>"""

BOAT = """<Submarine name="操作示例" type="Player" requiredcontentpackages="Vanilla">
  <Hull ID="1" rect="-400,400,1200,720"/>
  <Item ID="12" identifier="logic" rect="0,240,16,16"><ConnectionPanel><input name="signal_in"/>
    <output name="signal_out"><link w="24" i="0"/></output></ConnectionPanel></Item>
  <Item ID="18" identifier="logic" rect="160,128,16,16"><ConnectionPanel>
    <input name="signal_in"><link w="24" i="1"/></input></ConnectionPanel></Item>
  <Item ID="27" identifier="logic" rect="240,176,16,16"/>
  <Item ID="24" identifier="redwire" rect="0,0,8,8"><Wire nodes="8;232;168;120"/></Item>
  <Item ID="90" identifier="steel" rect="0,0,16,16"/>
  <Item ID="154" identifier="button" rect="16,0,16,16"/>
  <Item ID="155" identifier="button" rect="32,0,16,16"/>
  <Item ID="212" identifier="locker" rect="48,0,16,16"><ItemContainer/></Item>
  <Item ID="240" identifier="box" rect="64,0,16,16"><ConnectionPanel>
    <input name="power"><link w="557" i="0"/></input></ConnectionPanel></Item>
  <Item ID="252" identifier="box" rect="80,0,16,16"><ConnectionPanel><input name="power"/></ConnectionPanel></Item>
  <Item ID="267" identifier="box" rect="96,0,16,16"><ConnectionPanel>
    <input name="power"><link w="557" i="1"/></input></ConnectionPanel></Item>
  <Item ID="273" identifier="pump" rect="112,0,16,16"/>
  <Item ID="274" identifier="pump" rect="128,0,16,16"/>
  <Item ID="557" identifier="redwire" rect="0,0,8,8"><Wire nodes="72;-8;104;-8"/></Item>
  <Item ID="655" identifier="steel" rect="144,0,16,16"/>
  <Item ID="707" identifier="circuitbox" rect="160,0,16,16"><CircuitBox/></Item>
</Submarine>"""
