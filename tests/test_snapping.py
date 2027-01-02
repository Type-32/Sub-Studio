import subprocess
import unittest
from pathlib import Path

from tests import test_editor as editor
from tests.js_runtime import NODE


class SnapGeometryTests(unittest.TestCase):
    def check(self, script):
        source = """
            import { strict as assert } from 'node:assert'
            import { createSnapper,selectionGuides } from './web/snapping.js'
            import { wallBox } from './web/structure-geometry.js'
            const item=(id,x,y,w=40,h=40,attrs={})=>({id,rect:[x,y,w,h],kind:'Item',key:'unit',attrs})
            const wall=(id,x,y,w,h,attrs={})=>({id,rect:[x,y,w,h],kind:'Structure',key:'wall',attrs})
            const view={zoom:1,selectable:e=>!e.locked && !e.filtered,
                prefabs:{unit:{scale:1},wall:{scale:1,hasBody:true,maxHealth:100}}}
            const a=item(1,0,0)
            const settings={edges:true,centers:true,equal:true,surfaces:true,distances:true,tolerance:6}
            const scene=(others,targets=[a])=>{
              view.order=[...others,...targets]
              return createSnapper(view,targets)
            }
            const move=(solve,raw,opts={},grid=raw,active=true)=>solve(raw,grid,{...settings,...opts},active)
        """
        subprocess.run(
            [NODE, "--input-type=module", "-e", source + script],
            check=True,
            cwd=Path(__file__).resolve().parents[1],
        )

    def test_center_edge_zoom_and_disabled_layers(self):
        self.check("""
            const solve=scene([item(2,100,200,100)])
            assert.deepEqual(move(solve,[132,80]).delta,[130,80])
            assert.deepEqual(move(solve,[132,80],{centers:false}).delta,[132,80])
            assert.deepEqual(move(solve,[105,80]).delta,[100,80])
            assert.deepEqual(move(solve,[105,80],{edges:false}).delta,[105,80])
            view.zoom=2
            assert.deepEqual(move(solve,[105,80]).delta,[105,80])
            assert.deepEqual(move(solve,[105,80],{tolerance:11}).delta,[100,80])
            assert.deepEqual(move(solve,[102,80],{},[102,80],false).delta,[102,80])
            for (const key of ['parent','wire','disabled','hidden','locked','filtered']){
                const ignored=scene([{...item(2,100,80),[key]:true}])
                assert.deepEqual(move(ignored,[102,80]).delta,[102,80])
            }
        """)

    def test_equal_gaps_and_measurements(self):
        self.check("""
            const left=item(2,100,100,50),right=item(3,250,100,30)
            const solve=scene([left,right])
            const centered=move(solve,[182,99])
            assert.deepEqual(centered.delta,[180,100])
            assert.deepEqual(centered.guides.filter(g=>g.equal).map(g=>g.end-g.start),[30,30])
            assert.deepEqual(move(solve,[182,99],{equal:false}).delta,[182,100])
            assert.deepEqual(move(solve,[382,101]).delta,[380,100])
            assert.deepEqual(move(solve,[-38,101]).delta,[-40,100])
            const hidden=move(solve,[182,99],{distances:false})
            assert.deepEqual(hidden.delta,[180,100])
            assert.ok(hidden.guides.every(g=>g.start===undefined))
            const inspect=move(solve,[182,99],{},[182,99],false)
            assert.deepEqual(inspect.guides.map(g=>g.end-g.start),[32,28])
            const vertical=scene([item(2,0,120),item(3,0,-120)])
            assert.deepEqual(move(vertical,[0,2]).delta,[0,0])
            const measurements=selectionGuides(view,[left,right,item(4,180,100)])
            assert.deepEqual(measurements.map(g=>g.end-g.start),[30,30])
            assert.deepEqual(selectionGuides(view,[a,left]).map(g=>g.end-g.start),[60,60])
        """)

    def test_group_and_rotated_item(self):
        self.check("""
            const pair=scene([item(3,200,100,200)],[a,item(2,60,0)])
            assert.deepEqual(move(pair,[253,103]).delta,[250,100])
            const rotated=scene([item(2,100,100,80,40,{Rotation:90})])
            assert.deepEqual(move(rotated,[122,250]).delta,[120,250])
            assert.deepEqual(move(rotated,[82,250]).delta,[80,250])
            const moving=scene([item(2,100,100)],[item(1,0,0,80,40,{Rotation:90})])
            assert.deepEqual(move(moving,[82,220]).delta,[80,220])
        """)

    def test_floor_ceiling_and_wall_body(self):
        self.check("""
            const floor=wall(2,-120,-40,400,16)
            const box=scene([floor])
            assert.deepEqual(move(box,[0,5]).delta,[0,0])
            assert.deepEqual(move(box,[0,-53]).delta,[0,-56])
            assert.deepEqual(move(box,[0,4],{surfaces:false}).delta,[0,4])
            assert.deepEqual(move(box,[3,4],{},[0,0]).delta,[0,0])
            const vertical=scene([wall(2,80,180,16,360)])
            assert.deepEqual(move(vertical,[42,0]).delta,[40,0])
            assert.deepEqual(move(vertical,[92,0]).delta,[96,0])
            floor.attrs.DisableCollision='true'
            assert.deepEqual(move(scene([floor]),[0,4]).delta,[0,4])
            floor.attrs={CastShadow:'false'}
            floor.components=[{name:'Section', attrs:{i:1,damage:100}}]
            assert.deepEqual(move(scene([floor]),[0,4]).delta,[0,4])
            assert.deepEqual(move(scene([floor]),[120,4]).delta,[120,0])
            const slim=wall(3,-200,-24,400,64,{Scale:2,FlippedY:'true'})
            view.prefabs.wall.bodyHeight=8
            view.prefabs.wall.bodyOffset=[0,4]
            assert.deepEqual(wallBox(slim,view.prefabs.wall),{x:0,y:-64,w:400,h:16,angle:0,fx:false,fy:true})
            assert.deepEqual(move(scene([slim]),[0,-14]).delta,[0,-16])
            slim.attrs.Rotation=90
            const transformed=wallBox(slim,view.prefabs.wall)
            assert.ok(Math.abs(transformed.x-8)<.001)
            assert.ok(Math.abs(transformed.y+56)<.001)
            assert.ok(Math.abs(transformed.angle-Math.PI/2)<.001)
        """)

    def test_sloped_collision_surface(self):
        self.check("""
            const floor=wall(2,-200,-40,400,16,{Rotation:30})
            const solve=scene([floor])
            const {delta:[x,y],guides}=move(solve,[2,3],{},[0,0])
            assert.ok(guides.some(g=>g.face))
            assert.ok(Math.abs((x*0.5+(y+8)*Math.sqrt(3)/2)-8)<0.55)
            const exterior=move(solve,[500,2])
            assert.deepEqual(exterior.delta,[500,2])
        """)


@unittest.skipIf(getattr(editor.EditorTests, "__unittest_skip__", False), "需要本机游戏。")
class SnapCanvasTests(unittest.TestCase):
    setUpClass = classmethod(editor.EditorTests.setUpClass.__func__)
    setUp = editor.EditorTests.setUp
    wait_for_workspace = editor.EditorTests.wait_for_workspace
    state = editor.EditorTests.state
    call = editor.EditorTests.call
    wait_state = editor.EditorTests.wait_state
    inspect = editor.EditorTests.inspect
    add_entities = editor.EditorTests.add_entities
    edit = editor.EditorTests.edit
    screen = editor.EditorTests.screen
    drag = editor.EditorTests.drag

    def window(self):
        return editor.EditorTests.window(self, "?agent=1")

    def prepare(self, *origins):
        self.call("new", name="吸附", kind="Player", discard=True)
        ids = self.add_entities(*(dict(op="add", identifier="junctionbox", x=x, y=y) for x, y in origins))
        self.call("focus", ids=[], mode="design", rect=[-390, 280, 780, 560])
        self.page.evaluate("SubStudio.ready()")
        return ids

    def test_settings_help_persistence_and_reset(self):
        p = self.page
        self.prepare((0, 0))
        trigger = p.locator("#snap-settings")
        panel = p.locator("#snap-options:popover-open")
        trigger.click()
        panel.wait_for()
        self.assertCountEqual(
            panel.locator("input[type=checkbox]").evaluate_all("rows => rows.map(r => r.name)"),
            ["grid", "edges", "centers", "equal", "surfaces", "wires", "distances"],
        )
        self.assertEqual(trigger.get_attribute("aria-expanded"), "true")
        option = panel.locator("[name=surfaces]")
        option.hover()
        tip = p.locator("#property-help:popover-open")
        tip.wait_for(timeout=2400)
        self.assertIn("舱壁", tip.inner_text())
        option.uncheck()
        self.assertFalse(tip.count())
        wires = panel.locator("[name=wires]")
        self.assertTrue(wires.is_checked())
        wires.uncheck()
        slider = panel.locator("[name=tolerance]")
        slider.focus()
        p.keyboard.press("ArrowRight")
        self.assertEqual(slider.input_value(), "7")
        p.keyboard.press("Escape")
        self.assertFalse(panel.count())
        p.reload(wait_until="domcontentloaded")
        self.wait_for_workspace(p)
        trigger.click()
        self.assertFalse(option.is_checked())
        self.assertFalse(wires.is_checked())
        self.assertEqual(slider.input_value(), "7")
        panel.locator("button").click()
        self.assertTrue(option.is_checked())
        self.assertTrue(wires.is_checked())
        self.assertEqual(slider.input_value(), "6")
        self.board.click(position={"x": 50, "y": 75})
        self.assertFalse(panel.count())

    def test_snap_cancel_and_alt(self):
        p = self.page
        left, middle, right = self.prepare((-260, 100), (0, -160), (120, 100))
        before = self.inspect(middle)["rect"]
        x, y, w, h = before
        start = [x + w / 2, y - h / 2]
        near = [-67 + w / 2, 103 - h / 2]
        p.mouse.move(*self.screen(start))
        p.mouse.down()
        p.mouse.move(*self.screen(near), steps=7)
        p.keyboard.press("Escape")
        p.mouse.up()
        self.assertEqual(self.inspect(middle)["rect"], before)
        with self.edit():
            self.drag(start, near)
        self.assertEqual(self.inspect(middle)["rect"][:2], [-70, 100])
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(self.inspect(middle)["rect"], before)
        with self.edit():
            self.drag(start, near, "Alt")
        self.assertEqual(self.inspect(middle)["rect"][:2], [-67, 103])
        self.assertEqual(self.inspect(left)["rect"][:2], [-260, 100])
        self.assertEqual(self.inspect(right)["rect"][:2], [120, 100])

    def test_multi_selection_moves_as_one(self):
        a, b, c = self.prepare((-230, -160), (-100, -160), (90, 80))
        self.call("focus", ids=[a, b], mode="design", rect=[-390, 280, 780, 560])
        x, y, w, h = self.inspect(a)["rect"]
        with self.edit():
            self.drag([x + w / 2, y - h / 2], [x + w / 2 + 66, 83 - h / 2])
        aa, bb = (self.inspect(n)["rect"] for n in (a, b))
        self.assertEqual(aa[1], 80)
        self.assertEqual(bb[1], 80)
        self.assertEqual(bb[0] - aa[0], 130)
        self.assertEqual(self.inspect(c)["rect"][:2], [90, 80])
        self.call("undo")
        self.assertEqual(self.inspect(a)["rect"][:2], [x, y])

    def test_placement_from_library_and_click(self):
        p = self.page
        (ref,) = self.prepare((-200, 115))
        _, _, w, h = self.inspect(ref)["rect"]
        p.locator("#part-search").fill("junctionbox")
        part = p.locator("[data-prefab=junctionbox]")
        board = self.board.bounding_box()
        x, y = self.screen([32, 118 - h / 2])
        with self.edit():
            part.drag_to(self.board, target_position={"x": x - board["x"], "y": y - board["y"]})
        middle = 32 - w // 2
        self.assertEqual(self.inspect(self.state()["selected"][0])["rect"][:2], [middle, 115])
        part.click()
        right = 2 * middle + 200
        with self.edit():
            p.mouse.click(*self.screen([right + 2 + w / 2, 112 - h / 2]))
        self.assertEqual(self.inspect(self.state()["selected"][0])["rect"][:2], [right, 115])
