import unittest
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from edits import apply
from property_info import properties
from scene import Scene


def equipment(saved, definition="", *, attrs="", override=False):
    item = f'<Item ID="7" identifier="test" rect="0,0,64,32" {attrs}>{saved}</Item>'
    root = ET.fromstring(f'<Submarine name="测试" type="Player">{item}</Submarine>')
    catalog = SimpleNamespace(
        texts={},
        key=lambda kind, identifier: identifier,
        prefabs={"test": dict(kind="Item", identifier="test", scale=1, resizeX=False, resizeY=False,
                              package="测试包", isOverride=override)},
        definitions={"test": ET.fromstring(f'<Item identifier="test">{definition}</Item>')},
    )
    return Scene(root, catalog)


class PropertyInfoTests(unittest.TestCase):
    def test_pump_saved_prefab_editor_and_inspector_are_distinct(self):
        scene = equipment(
            '<Pump MaxFlow="720" FlowPercentage="25" PowerConsumption="200"/>',
            '<Pump maxflow="600" PowerConsumption="300"/>',
            override=True,
        )
        fields = properties(scene, 7, "pump", detail=True)["components"][0]["fields"]
        flow = fields["MaxFlow"]
        self.assertEqual((flow["value"], flow["default"], flow["defaultSource"]), ("720", "600", "prefab"))
        self.assertEqual(flow["type"], "number")
        self.assertTrue(flow["enforced"])
        self.assertIn("供电", flow["help"])
        self.assertEqual(flow["ui"], {"step": 1})
        self.assertEqual(fields["IsOn"]["defaultSource"], "editor")
        self.assertEqual(fields["IsOn"]["sameAs"], "IsActive")
        self.assertEqual(fields["FlowPercentage"]["unit"], "%")
        power = fields["PowerConsumption"]
        self.assertEqual((power["value"], power["loaded"], power["unit"]), ("200", "300", "kW"))
        self.assertIn("水泵", power["help"])
        apply(scene.root, scene.catalog, [dict(op="set", id=7, component="Pump", attrs={"MaxFlow": 720.5})])
        self.assertEqual(scene.elements[7].find("Pump").get("MaxFlow"), "720.5")

    def test_repeated_nested_light_and_unsaved_instance(self):
        scene = equipment(
            '<LightComponent Range="48"/>',
            '<LightComponent Range="32"/><Wearable><Sprite><LightComponent range="120"/></Sprite></Wearable>',
        )
        before = ET.tostring(scene.root)
        rows = properties(scene, 7, "LIGHTCOMPONENT", key="range")["components"]
        self.assertEqual([(r["index"], r["source"]) for r in rows], [(0, "saved"), (1, "prefab")])
        self.assertEqual(rows[0]["fields"]["Range"]["value"], "48")
        field = rows[1]["fields"]["Range"]
        self.assertIsNone(field["value"])
        self.assertEqual(field["default"], "120")
        self.assertEqual(field["ui"], dict(step=10, min=0, max=4096))
        self.assertEqual(properties(scene, 7, "LightComponent", 1, key="Range")["components"], rows[1:])
        self.assertEqual(ET.tostring(scene.root), before)
        apply(scene.root, scene.catalog, [dict(op="set", id=7, component="LightComponent", index=1,
                                              attrs={"Range": 4097})])
        self.assertEqual([c.get("Range") for c in scene.elements[7].findall("LightComponent")], ["48", "4097"])

    def test_unknown_mod_fields_are_not_inferred_from_values(self):
        scene = equipment('<Alien Flux="1" Range="false"/>', '<Alien Flux="0"/><Sprite texture="unused"/>')
        summary = properties(scene, 7)
        self.assertEqual([c["name"] for c in summary["components"]], ["Alien"])
        fields = properties(scene, 7, "Alien", detail=True)["components"][0]["fields"]
        self.assertEqual(fields["Flux"]["value"], "1")
        self.assertEqual(fields["Flux"]["default"], "0")
        for field in fields.values():
            self.assertEqual(field["metadata"], "unknown")
            self.assertEqual(field["type"], "unknown")
            self.assertNotIn("help", field)
            self.assertNotIn("ui", field)
            self.assertNotIn("enforced", field)

    def test_write_restrictions_and_real_limits(self):
        scene = equipment('<DelayComponent Delay="0.5"/>', attrs='condition="50" conditionpercentage="80"')
        fields = properties(scene, 7)["fields"]
        for key in ("ID", "identifier", "condition"):
            self.assertFalse(fields[key]["writable"])
            self.assertIn("reason", fields[key])
        self.assertTrue(fields["conditionpercentage"]["writable"])
        self.assertEqual(fields["SpriteDepth"]["max"], 1)
        self.assertEqual(fields["SpriteDepth"]["ui"]["max"], 0.9)
        delay = properties(scene, 7, "DelayComponent", 0, key="delay")["components"][0]["fields"]["Delay"]
        self.assertEqual((delay["min"], delay["max"], delay["unit"]), (0, 60, "s"))
        self.assertNotIn("help", delay)
        for value in (-1, 61):
            with self.assertRaisesRegex(ValueError, "信号延迟"):
                apply(scene.root, scene.catalog, [dict(op="set", id=7, component="DelayComponent", attrs={"Delay": value})])

    def test_dynamic_terminal_keys_are_discoverable_before_first_write(self):
        scene = equipment("<Terminal/>")
        result = properties(scene, 7, "Terminal", key="Msg12")
        field = result["components"][0]["fields"]["msg12"]
        self.assertTrue(field["writable"])
        self.assertIsNone(field["value"])
        apply(scene.root, scene.catalog, [dict(op="set", id=7, component="Terminal", attrs={"Msg12": "ready"})])
        self.assertEqual(scene.elements[7].find("Terminal").get("msg12"), "ready")

    def test_impossible_query_never_falls_back(self):
        scene = equipment('<Pump MaxFlow="1"/>')
        for query in (dict(id=42), dict(id=7, component="Door"), dict(id=7, index=0),
                      dict(id=7, component="Pump", index=1), dict(id=7, component="Pump", index=-1),
                      dict(id=7, component="Pump", key="Missing"), dict(id=7, key="MaxFlow")):
            with self.subTest(query=query), self.assertRaises(ValueError):
                properties(scene, **query)
