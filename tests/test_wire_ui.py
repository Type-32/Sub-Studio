import unittest
from pathlib import Path

from blueprint import decode
from tests import test_editor as editor


@unittest.skipIf(getattr(editor.EditorTests, "__unittest_skip__", False), "需要本机游戏。")
class WireGridUI(unittest.TestCase):
    setUpClass = classmethod(editor.EditorTests.setUpClass.__func__)
    setUp = editor.EditorTests.setUp
    window = editor.EditorTests.window
    wait_for_workspace = editor.EditorTests.wait_for_workspace
    state = editor.EditorTests.state
    call = editor.EditorTests.call
    wait_state = editor.EditorTests.wait_state
    edit = editor.EditorTests.edit
    screen = editor.EditorTests.screen
    inspect = editor.EditorTests.inspect
    drag = editor.EditorTests.drag
    add_entities = editor.EditorTests.add_entities

    def start(self, source, rect):
        self.call("focus", ids=[source], mode="wires", rect=rect)
        self.page.locator('[data-tool="wire"]').click()
        self.page.locator('#right [data-pin="power"]').first.click()
        self.assertEqual(self.state()["wireStep"], 8)

    def bend(self, point, *modifiers):
        for key in modifiers:
            self.page.keyboard.down(key)
        self.page.mouse.click(*self.screen(point))
        for key in reversed(modifiers):
            self.page.keyboard.up(key)

    def finish(self, target):
        p = self.page
        p.keyboard.press("Control+f")
        p.locator("#obj-search").fill(f"#{target}")
        p.locator("#obj-search").press("Enter")
        with self.edit():
            p.locator('#right [data-pin="power"]').first.click()
        return self.state()["selected"][0]

    def test_door_bends_and_step_independence(self):
        p = self.page
        left, right = self.add_entities(
            dict(op="add", identifier="junctionbox", x=-160, y=296),
            dict(op="add", identifier="junctionbox", x=200, y=296),
        )
        original = self.inspect(32)["nodes"]
        self.assertEqual(self.inspect(27)["rect"], [76,104,24,208])
        self.start(left, [-255, 345, 710, 565])
        self.bend([88, 55], "Control")
        self.bend([96, -47], "Shift")
        wire = self.finish(right)
        nodes = self.inspect(wire)["nodes"]
        self.assertEqual([pt[0] for pt in nodes[1:-1]], [88, 88])
        self.assertEqual(self.inspect(32)["nodes"], original)
        self.assertEqual(nodes[0], self.inspect(left)["wireAnchor"])
        self.call("focus", ids=[wire], mode="wires")
        p.locator("#step").click()
        p.locator('[data-menu="step-4"]').click()
        self.assertEqual(self.state()["wireStep"], 4)
        self.call("focus", ids=[left], mode="design")
        self.assertEqual(p.locator("#step").inner_text().strip(), "16 px")
        self.call("focus", ids=[wire], mode="wires")
        self.assertEqual(self.state()["wireStep"], 4)

    def test_bend_follows_old_line_and_can_move_free(self):
        self.call("new", name="舱门走线", kind="Player", discard=True)
        a, b, old, c, d = self.add_entities(
            {"op":"add", "identifier":"junctionbox", "x":-220,"y":170,"as":"a"},
            {"op":"add", "identifier":"junctionbox", "x":154,"y":170,"as":"b"},
            {"op":"connect","from":["a","power"],"to":["b","power"],
             "nodes":[[-196,128],[-160,59.5],[144,59.5],[184,128]]},
            dict(op="add", identifier="junctionbox", x=-216, y=-10),
            dict(op="add", identifier="junctionbox", x=155, y=-10),
        )
        rect = [-265,206,530,420]
        before = self.inspect(old)["nodes"]
        self.start(c, rect)
        self.bend([-96, 60])
        self.bend([112, 59])
        wire = self.finish(d)
        self.assertEqual(self.inspect(wire)["nodes"][1:-1], [[-96,59.5],[112,59.5]])
        self.call("focus", ids=[wire], mode="wires", rect=rect)
        with self.edit():
            self.drag([-96,59.5], [-86,43], "Alt")
        moved = self.inspect(wire)["nodes"][1]
        self.assertAlmostEqual(moved[1],43,delta=1)
        with self.edit():
            self.drag(moved, [-88,61])
        self.assertEqual(self.inspect(wire)["nodes"][1], [-88,59.5])
        self.assertEqual(self.inspect(old)["nodes"], before)
        saved = decode(Path(self.call("save")["path"]).read_bytes())
        self.assertIn("-88;59.5;112;59.5", saved.find(f"./Item[@ID='{wire}']/Wire").get("nodes"))
