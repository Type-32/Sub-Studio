import unittest
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from blueprint import decode, encode
from edits import apply, wire_grid
from scene import Scene
from studio import _fork


class WireAnchors(unittest.TestCase):
    def setUp(self):
        self.catalog = SimpleNamespace(
            texts={},
            prefabs={"redwire": dict(
                identifier="redwire", kind="Item", width=8, height=8, scale=1, tags="", depth=0.8,
                color=[255] * 4, resizeX=False, resizeY=False,
            )},
            definitions={"redwire": ET.fromstring('<Item identifier="redwire"><Wire/></Item>')},
            key=lambda kind, identifier: identifier,
        )
        self.root = ET.fromstring("""<Submarine name="测试艇" type="Player">
            <Item ID="1" rect="76,104,24,208" identifier="door">
                <Door horizontal="false"/>
                <ConnectionPanel><output name="a"/><output name="b"/></ConnectionPanel>
            </Item>
            <Item ID="2" rect="160,26,128,49" identifier="hatch">
                <Door horizontal="true"/>
                <ConnectionPanel><input name="signal_in"/></ConnectionPanel>
            </Item>
            <Item ID="3" rect="0,8,25,16" identifier="relay">
                <ConnectionPanel><input name="input"/></ConnectionPanel>
            </Item>
        </Submarine>""")

    def wire(self, n, points, root=None):
        node = ET.SubElement(self.root if root is None else root, "Item",
                             ID=str(n), identifier="redwire", rect="0,0,8,8")
        ET.SubElement(node, "Wire", nodes=points)

    def test_grid_requires_consistent_independent_routes(self):
        line = [[1, 1], [16, -44.001], [56, 3.999], [38, 5]]
        other = [[0, 0], [48, 8], [40, 40], [0, 0]]
        self.assertEqual(wire_grid([line, line]), [0, 0])
        self.assertEqual(wire_grid([line * 20]), [0, 0])
        self.assertEqual(wire_grid([line] * 3 + [other] * 3), [0, 0])
        self.assertEqual(wire_grid([line] * 3 + [other]), [0, 4])

    def test_ship_grid_excludes_inventory_and_linked_boat(self):
        for i in (11, 12, 13):
            self.wire(i, "-91;87;0;-44;24;-52.001;71;96")
        locker = ET.SubElement(self.root, "Item", ID="4", identifier="locker", rect="0,48,22,10")
        ET.SubElement(locker, "ItemContainer", contained="14;15;16;17")
        for i in (14, 15, 16, 17):
            self.wire(i, "3;8;7;3;15;11;23;19;30;29")
        child = ET.SubElement(self.root, "LinkedSubmarine", name="子艇", pos="1,3")
        for i in (21, 22, 23):
            self.wire(i, "0;0;-3;-1;5;7;48;0", child)
        scene = Scene(self.root, self.catalog)
        self.assertEqual(scene.data()["wireGrid"], [0, 4])
        self.assertEqual(scene.attached[0]["wireGrid"], [5, 7])
        self.assertEqual(scene.inspect(3)["wireAnchor"], [16, -4])
        self.assertEqual(scene.inspect(2)["wireAnchor"], [224, 1.5])
        created = apply(self.root, self.catalog, [{"op": "connect", "from": [1, "a"], "to": [3, "input"]}])
        fresh = Scene(decode(encode(self.root)), self.catalog)
        self.assertEqual(fresh.get(created["created"][0])["nodes"], [[88, -4], [16, -4]])

    def test_odd_width_and_half_grid_ties(self):
        scene = Scene(self.root, self.catalog)
        self.assertEqual(scene.get(1)["wireAnchor"], [88, 0])
        self.assertEqual(scene.get(2)["wireAnchor"], [224, 1.5])
        self.assertEqual(scene.get(3)["wireAnchor"], [16, 0])
        for left, expected in ((0, 8), (8, 24), (-16, -8), (-24, -8)):
            self.root[2].set("rect", f"{left},8,24,16")
            self.assertEqual(Scene(self.root, self.catalog).get(3)["wireAnchor"], [expected, 0])

    def test_reuse_pin_and_preserve_manual_points(self):
        self.wire(4, "88;96;132;84")
        self.wire(5, "136;71;88;-92.5")
        ET.SubElement(self.root[0].find("ConnectionPanel")[0], "link", w="4", i="0")
        ET.SubElement(self.root[0].find("ConnectionPanel")[1], "link", w="5")
        scene = Scene(self.root, self.catalog)
        self.assertEqual(scene.get(1)["wireAnchor"], [88, -92.5])
        self.assertEqual(scene.get(1)["wireAnchors"], {"a": [88, 96]})
        apply(self.root, self.catalog, [
            {"op": "connect", "from": [1, "a"], "to": [3, "input"], "via": [[11.75, 15]], "as": "wire"},
            {"op": "rewire", "from": [3, "input"], "to": [2, "signal_in"], "id": "wire"},
            {"op": "connect", "from": [1, "b"], "to": [3, "input"], "nodes": [[85, -93], [11, 5.5]]},
        ])
        next_scene = Scene(decode(encode(self.root)), self.catalog)
        self.assertEqual(next_scene.get(6)["nodes"], [[88, 96], [11.75, 15], [224, 1.5]])
        self.assertEqual(next_scene.get(7)["nodes"], [[85, -93], [11, 5.5]])
        self.assertEqual(next_scene.get(5)["nodes"], scene.get(5)["nodes"])

    def test_geometry_preview_keeps_cached_anchors_isolated(self):
        for i in (11, 12, 13):
            self.wire(i, "-91;87;0;-44;24;-52;71;96")
        scene = Scene(self.root, self.catalog)
        before = scene.data()
        draft = _fork(self.root)
        apply(draft, self.catalog, [dict(op="move", ids=[11, 12, 13], dx=-3, dy=3)], copy_on_write=True)
        preview = scene._geometry_edit(draft)
        self.assertIsNotNone(preview)
        self.assertEqual(preview.data()["wireGrid"], [5, 7])
        self.assertEqual(preview.data(scene)["entityUpdates"][2]["wireAnchor"], [13, -1])
        self.assertEqual(preview.entities, Scene(draft, self.catalog).entities)
        self.assertEqual(before["entities"][2]["wireAnchor"], [16, -4])
        self.assertEqual(scene.wire_grid, [0, 4])
