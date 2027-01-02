import base64
import gzip
import math
import os
import socket
import struct
import time
import unittest
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from PIL import Image

from blueprint import DEFAULT_GAME, decode, encode

GAME = Path(os.environ.get("BAROTRAUMA_DIR", DEFAULT_GAME))


@unittest.skipUnless(
    (GAME / "Content/Submarines/Dugong.sub").is_file(),
    "需要本机游戏。",
)
class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from renderer import browser_session
        from server import LocalEditor

        projects = Path(cls.enterClassContext(TemporaryDirectory())) / "Projects"
        listener = cls.enterClassContext(socket.socket())
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        cls.url = f"http://127.0.0.1:{port}/"
        cls.editor = editor = LocalEditor(
            GAME, port, projects, extracted=projects.parent / "Save/sub", desktop=projects.parent / "Desktop"
        )
        editor.create_server()
        worker = Thread(target=editor.server.run, kwargs={"sockets": [listener]})
        worker.start()

        def stop():
            editor.server.should_exit = True
            worker.join()

        cls.addClassCleanup(stop)
        while not editor.server.started:
            if not worker.is_alive():
                raise RuntimeError("独立测试服务启动失败。")
            time.sleep(0.05)

        cls.browser = cls.enterClassContext(browser_session())

    def setUp(self):
        studio = self.editor.studio
        if studio is not None and studio.root is not None:
            studio.dispatch(dict(action="close", session=studio.session, revision=studio.revision, discard=True))
        self.context = self.browser.new_context(viewport={"width": 1440, "height": 900})
        self.errors = []
        self.addCleanup(self.assertEqual, self.errors, [])
        self.addCleanup(self.context.close)
        self.page = self.window()
        self.board = self.page.locator("#board")
        ships = self.call("library", source="vanilla", kind="Player", q="Dugong")["items"]
        source = next(s for s in ships if s["file"] == "Dugong.sub")
        self.call("open", key=source["key"], discard=True)
        self.page.evaluate("SubStudio.ready()")

    def window(self, query=""):
        page = self.context.new_page()
        self.addCleanup(page.close)
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.set_default_timeout(8000)
        page.goto(self.url + query, wait_until="domcontentloaded")
        self.wait_for_workspace(page)
        return page

    def wait_for_workspace(self, page):
        page.locator("#loading").wait_for(state="hidden", timeout=30000)
        self.assertFalse(page.locator("#studio").evaluate("studio => studio.inert"))

    def state(self, page=None):
        return (page or self.page).evaluate("SubStudio.state()")

    def call(self, action, *, page=None, **args):
        return (page or self.page).evaluate(
            """([action, args]) => {
            const {session, revision} = SubStudio.state()
            return SubStudio.call(action, {session, revision, ...args})
        }""",
            [action, args],
        )

    def inspect(self, entity_id):
        return self.call("inspect", id=entity_id)["items"][0]

    def wait_state(self, page=None, **expected):
        target = page or self.page
        deadline = time.monotonic() + 10
        while True:
            state = self.state(target)
            current = {k: state[k] for k in expected}
            if current == expected:
                return
            if time.monotonic() > deadline:
                message = target.locator("#toast").text_content()
                self.fail(f"等待 {expected}，当前 {current}，界面提示 {message}")
            time.sleep(0.05)

    @contextmanager
    def edit(self):
        revision = self.state()["revision"]
        yield
        self.wait_state(revision=revision + 1)

    def screen(self, point):
        return self.page.evaluate("xy => SubStudio.worldToScreen(...xy)", point)

    def drag(self, start, end, *modifiers):
        mouse = self.page.mouse
        for key in modifiers:
            self.page.keyboard.down(key)
        mouse.move(*self.screen(start))
        mouse.down()
        mouse.move(*self.screen(end), steps=8)
        mouse.up()
        for key in reversed(modifiers):
            self.page.keyboard.up(key)

    def drag_handle(self, start, end):
        with self.edit():
            self.drag(start, end)

    def move_device(self, x, y):
        panel = self.page.locator("#device")
        grip = panel.locator(".device-grip i")
        grip.hover()
        box, handle = panel.bounding_box(), grip.bounding_box()
        self.page.mouse.down()
        self.page.mouse.move(
            handle["x"] + handle["width"] / 2 + x - box["x"],
            handle["y"] + handle["height"] / 2 + y - box["y"],
            steps=8,
        )
        self.page.mouse.up()
        after = panel.bounding_box()
        self.assertAlmostEqual(after["x"], x, delta=1)
        self.assertAlmostEqual(after["y"], y, delta=1)
        return (after["x"], after["y"])

    def add_entities(self, *operations):
        return self.call("edit", dryRun=False, operations=list(operations))["result"]["created"]

    def control(self, key):
        self.page.evaluate("SubStudio.ready()")
        return next(h["point"] for h in self.state()["controls"] if h["key"] == key)

    def test_turret_layers_follow_aim(self):
        self.call("new", kind="Player", name="炮管", discard=True)
        guns = self.add_entities(*(
            dict(op="add", identifier=key, x=i * 400, y=0)
            for i, key in enumerate(("chaingun", "pulselaser"))
        ))
        for angle in (270, 225, 315):
            self.add_entities(*(
                dict(op="set", id=n, component="Turret", attrs=dict(RotationLimits=[angle-30, angle+30]))
                for n in guns
            ))
            layers = self.page.evaluate("""async ids => {
                const {Art, turretPose} = await import('./art.js')
                const art = new Art()
                const {prefabs} = await (await fetch('/api/catalog')).json()
                const {entities} = await SubStudio.call('scene')
                return ids.map(id => {
                    const e = entities.find(row => row.id === id), p = prefabs[e.key]
                    const pose = turretPose(e, p)
                    return art.shapes(e, p).filter(s => s.sprite !== p.sprite).map(s => {
                        const dx = (0.5-s.sprite.origin[0])*s.width, dy = (0.5-s.sprite.origin[1])*s.height
                        const x = s.cx-pose.x, y = s.cy-pose.y, c = Math.cos(s.angle), b = Math.sin(s.angle)
                        return [Math.round(s.angle*180/Math.PI)%360, Math.round(c*x+b*y-dx), Math.round(c*y-b*x-dy)]
                    })
                })
            }""", guns)
            chain, laser = layers
            self.assertEqual(len(chain), 6)
            self.assertEqual(len(laser), 4)
            self.assertEqual({a for a, _, _ in chain + laser}, {(angle + 90) % 360})
            self.assertEqual({y for _, _, y in chain + laser}, {0})
            self.assertEqual({x for _, x, _ in laser}, {0})
            self.assertGreater(len({x for _, x, _ in chain}), 2)

    def test_turret_arc_crossing_zero_presets_and_cancel(self):
        p = self.page
        source = next(
            s
            for s in self.call("library", q="Barsuk", kind="Player", source="vanilla")["items"]
            if s["file"] == "Barsuk.sub"
        )
        self.call("open", key=source["key"])
        self.call("focus", ids=[4], mode="design", lighting=True)
        x, y = self.control("arc-max")
        initial = self.state()
        arc = initial["turretArc"]
        self.assertEqual(arc["pivot"], self.inspect(4)["turret"]["pivot"])
        cx, cy = self.screen(arc["pivot"])
        r = math.hypot(x - cx, y - cy)
        p.mouse.move(x, y)
        p.mouse.down()
        p.mouse.move(cx + r * math.cos(math.radians(24)), cy + r * math.sin(math.radians(24)), steps=9)
        p.evaluate("SubStudio.ready()")
        self.assertEqual(self.state()["revision"], initial["revision"])
        lo, hi = self.state()["turretArc"]["limits"]
        self.assertEqual(lo, arc["limits"][0])
        self.assertEqual(hi, 384)
        self.assertEqual(p.locator('.arc-properties [data-axis="1"]').input_value(), "384")
        with self.edit():
            p.mouse.up()
        self.assertEqual(self.inspect(4)["turret"]["limits"], [lo, hi])
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(self.inspect(4)["turret"]["limits"], arc["limits"])
        for span in [0, 360, 90]:
            with self.edit():
                p.locator(f'[data-arc-span="{span}"]').click()
            p.evaluate("SubStudio.ready()")
            new = self.state()["turretArc"]
            self.assertAlmostEqual(new["span"], span, places=5)
            self.assertAlmostEqual(new["center"], arc["center"], places=5)
            points = list(new["handles"].values())
            for i, pt in enumerate(points):
                for other in points[i + 1 :]:
                    self.assertGreater(math.dist(pt, other), 23)
        revision = self.state()["revision"]
        x, y = self.control("arc-center")
        p.mouse.move(x, y)
        p.mouse.down()
        p.mouse.move(x + 70, y + 20, steps=6)
        p.keyboard.press("Escape")
        p.mouse.up()
        p.evaluate("SubStudio.ready()")
        self.assertEqual(self.state()["revision"], revision)
        self.assertEqual(self.state()["turretArc"]["limits"], new["limits"])
        p.keyboard.press("p")
        p.evaluate("SubStudio.ready()")
        self.assertIsNone(self.state()["turretArc"])
        self.assertEqual(self.state()["controls"], [])

    def test_range_handles_change_component_without_moving_its_item(self):
        p = self.page
        for item, handle, component, key, lighting in [
            (28, "MotionSensor:0:sensor:move", "MotionSensor", "DetectOffset", False),
            (180, "Engine:0::move", "Engine", "PropellerPos", False),
            (9, "ElectricalDischarger:0:Range:radius", "ElectricalDischarger", "Range", False),
            (204, "LightComponent:0:Range:radius", "LightComponent", "Range", True),
        ]:
            with self.subTest(item=item):
                self.call("focus", ids=[item], mode="design", lighting=lighting)
                x, y = self.control("range:" + handle)
                original = self.inspect(item)
                field = p.locator(f'.inspected [data-component="{component}"][data-field="{key}"]').first
                before = field.input_value()
                p.mouse.move(x, y)
                p.mouse.down()
                p.mouse.move(x + 30, y - 25, steps=6)
                after = field.input_value()
                self.assertNotEqual(before, after)
                with self.edit():
                    p.mouse.up()
                self.assertEqual(field.input_value(), after)
                self.assertEqual(self.inspect(item)["rect"], original["rect"])
                with self.edit():
                    p.keyboard.press("Control+z")
                self.assertEqual(field.input_value(), before)
                self.assertEqual(self.inspect(item)["components"], original["components"])

    def test_rotation_fields_preview_commit_and_cancel(self):
        p = self.page
        self.call("new", kind="Player", name="设置角度", discard=True)
        (wall,) = self.add_entities(
            dict(op="add", kind="Structure", identifier="bwbc", rect=[-120, 40, 240, 80], attrs={"Rotation": 50})
        )
        self.call("focus", ids=[wall], mode="design", rect=[-300, 220, 600, 440])
        absolute = p.get_by_label("绝对旋转角度", exact=True)
        relative = p.get_by_label("相对旋转角度", exact=True)

        def angle():
            return float(self.inspect(wall)["attrs"]["Rotation"])

        def outline(degrees):
            p.evaluate("SubStudio.ready()")
            a = math.radians(degrees)
            c, s = math.cos(a), math.sin(a)
            point = self.screen([60 * c + 40 * s, 40 * c - 60 * s])
            yellow = self.board.evaluate(
                '''(canvas, [x,y]) => {
                  const r = canvas.getBoundingClientRect()
                  const data = canvas.getContext('2d').getImageData(
                    (x-r.x)*canvas.width/r.width-3, (y-r.y)*canvas.height/r.height-3, 7, 7).data
                  for (let i=0; i<data.length; i+=4)
                    if (data[i]>235 && data[i+1]>175 && data[i+2]<45) return true
                  return false
                }''',
                point,
            )
            self.assertTrue(yellow, f"未找到 {degrees}° 的选框")

        revision = self.state()["revision"]
        self.assertEqual(absolute.input_value(), "50")
        outline(50)
        absolute.fill("15")
        p.wait_for_function("() => !!SubStudio.state().transformOverlaps")
        self.assertEqual(relative.input_value(), "-35")
        self.assertEqual(angle(), 50)
        self.assertEqual(self.state()["revision"], revision)
        outline(15)
        with self.edit():
            absolute.press("Enter")
        self.assertEqual(angle(), 15)
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(angle(), 50)
        relative.fill("15")
        p.wait_for_function("() => !!SubStudio.state().transformOverlaps")
        self.assertEqual(absolute.input_value(), "65")
        outline(65)
        with self.edit():
            relative.press("Enter")
        self.assertEqual(angle(), 65)
        revision = self.state()["revision"]
        relative.fill("-70")
        p.wait_for_function("() => !!SubStudio.state().transformOverlaps")
        self.assertEqual(absolute.input_value(), "355")
        relative.press("Escape")
        self.assertNotIn("transformOverlaps", self.state())
        self.assertEqual(self.state()["revision"], revision)
        self.assertEqual(absolute.input_value(), "65")
        outline(65)
        relative.fill("")
        relative.press_sequentially("-10")
        self.assertEqual(absolute.input_value(), "55")
        relative.blur()
        self.assertEqual(self.state()["revision"], revision)
        self.assertEqual(absolute.input_value(), "65")
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(angle(), 50)
        with self.edit():
            p.keyboard.press("Control+y")
        self.assertEqual(angle(), 65)

    def test_flipped_wall_rotation_handles_and_local_resize(self):
        p = self.page
        self.call("new", kind="Player", name="翻转墙体", discard=True)
        (wall,) = self.add_entities(
            dict(op="add", kind="Structure", identifier="bwbc", rect=[-120, 40, 240, 80],
                 attrs=dict(Rotation=5, flippedx=True))
        )
        self.call("focus", ids=[wall], mode="design", rect=[-300, 220, 600, 440])
        absolute = p.get_by_label("绝对旋转角度", exact=True)
        relative = p.get_by_label("相对旋转角度", exact=True)
        self.assertEqual(absolute.input_value(), "355")
        cx, cy = self.screen([0, 0])

        def drag(mode, start, target):
            p.get_by_role("button", name=mode, exact=True).click()
            x, y = self.control("transform")
            self.assertAlmostEqual(math.degrees(math.atan2(y - cy, x - cx)), start, delta=0.2)
            radius = math.hypot(x - cx, y - cy)
            a = math.radians(target)
            p.mouse.move(x, y)
            p.mouse.down()
            p.mouse.move(cx + radius * math.cos(a), cy + radius * math.sin(a), steps=4)
            p.wait_for_function("() => !!SubStudio.state().transformOverlaps")

        revision = self.state()["revision"]
        drag("绝对旋转", -5, 10)
        self.assertEqual((absolute.input_value(), relative.input_value()), ("10", "15"))
        p.keyboard.press("Escape")
        p.mouse.up()
        self.assertEqual(self.state()["revision"], revision)
        self.assertEqual(absolute.input_value(), "355")
        drag("相对旋转", 0, 15)
        self.assertEqual(absolute.input_value(), "10")
        with self.edit():
            p.mouse.up()
        self.assertEqual(float(self.inspect(wall)["attrs"]["Rotation"]), -10)
        drag("绝对旋转", 10, 90)
        with self.edit():
            p.mouse.up()
        self.assertEqual(float(self.inspect(wall)["attrs"]["Rotation"]), -90)
        p.keyboard.press("t")
        p.evaluate("SubStudio.ready()")
        with self.edit():
            self.drag([0, -120], [0, -152], "Alt")
        x, y, w, h = self.inspect(wall)["rect"]
        self.assertEqual((w, h), (272, 80))
        self.assertEqual((x + w / 2, y - h / 2), (0, -16))

    def test_combined_selection_transform_keeps_group_and_undo(self):
        p = self.page
        self.call("new", kind="Shuttle", name="组合变换", discard=True)
        gun, box = self.add_entities(
            dict(op="add", identifier="coilgun", x=12, y=80),
            dict(op="add", identifier="junctionbox", x=300, y=80),
        )
        self.call("focus", ids=[gun, box], mode="design")
        original = [self.inspect(n) for n in (gun, box)]
        centers = [(x + w / 2, y - h / 2) for x, y, w, h in (obj["rect"] for obj in original)]
        cx, cy = self.screen([sum(axis) / 2 for axis in zip(*centers)])
        p.locator('[data-action="transform-rotation"]').click()
        self.assertEqual(p.locator("[data-rotation]").count(), 0)
        p.keyboard.press("Shift+t")
        x, y = self.control("transform")
        handle = next(h for h in self.state()["controls"] if h["key"] == "transform")
        self.assertIn("相对旋转", handle["title"])
        self.assertGreater(x, cx)
        before = self.state()["revision"]
        p.mouse.move(x, y)
        p.mouse.down()
        p.mouse.move(cx, cy + 1.5 * (x - cx), steps=9)
        self.assertEqual(self.state()["revision"], before)
        with self.edit():
            p.mouse.up()
        moved = self.inspect(gun)["turret"]
        self.assertAlmostEqual(moved["scale"], 1.5 * original[0]["turret"]["scale"])
        self.assertAlmostEqual(moved["limits"][0], original[0]["turret"]["limits"][0] + 90)
        self.assertNotEqual(self.inspect(box)["rect"], original[1]["rect"])
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(self.inspect(gun)["turret"], original[0]["turret"])
        self.assertEqual(self.inspect(box)["rect"], original[1]["rect"])

    def test_room_transform_reports_new_overlap_and_escape_discards_it(self):
        p = self.page
        self.call("new", kind="Player", name="舱室变换", discard=True)
        a, b = self.add_entities(
            dict(op="add", kind="Hull", rect=[-200, 100, 200, 200]),
            dict(op="add", kind="Hull", rect=[0, 100, 200, 200]),
        )
        self.call("focus", ids=[a, b], mode="rooms")
        self.board.focus()
        revision = self.state()["revision"]
        p.keyboard.press("t")
        x, y = self.control("transform")
        cx, cy = self.screen([0, 0])
        p.mouse.move(x, y)
        p.mouse.down()
        p.mouse.move(cx + 95, cy + 95, steps=6)
        p.wait_for_function("SubStudio.state().transformOverlaps?.length === 1")
        self.assertEqual(self.state()["transformOverlaps"], [[a, b]])
        p.keyboard.press("Escape")
        p.mouse.up()
        self.assertNotIn("transformOverlaps", self.state())
        self.assertEqual(self.state()["revision"], revision)
        self.assertEqual(self.inspect(a)["rect"], [-200, 100, 200, 200])
        self.assertEqual(self.inspect(b)["rect"], [0, 100, 200, 200])

    def test_mod_loader_draft_is_cancelled_without_applying(self):
        p = self.page
        state = self.call("mods")
        p.locator("#mod-status").click()
        modal = p.locator("dialog.mod-loader[open]")
        modal.locator("#mod-core[title]").wait_for()
        self.assertFalse(modal.locator("#mod-write-game").is_checked())
        self.assertTrue(modal.locator("#mod-apply").is_disabled())
        self.assertEqual(modal.locator(".pkg").count(), len(state["items"]))
        modal.locator('[data-mod-filter="enabled"]').click()
        self.assertEqual(modal.locator(".pkg").count(), len(state["enabled"]))
        if state["enabled"]:
            modal.locator("[data-mod-toggle]").first.click()
            self.assertTrue(modal.locator("#mod-apply").is_enabled())
            self.assertEqual(modal.locator(".pkg").count(), len(state["enabled"]) - 1)
        modal.locator(".dialog-actions [data-action=close]").click()
        self.assertEqual(self.call("mods")["enabled"], state["enabled"])
        self.assertEqual(self.state()["revision"], state["revision"])

    def test_canvas_focus_restores_layout_camera_and_device(self):
        p = self.page
        self.call("focus", ids=[240], mode="design", rect=[-980, 130, 520, 440])
        panels = p.locator('[data-action="panels"]')
        inspect = p.locator('[data-action="inspect-panel"]')
        p.locator("[data-left=layers]").click()
        p.locator("[data-right=history]").click()
        for left, right in ((True, True), (False, True), (False, False), (True, False)):
            for side, show in (("left", left), ("right", right)):
                if p.locator("#" + side).is_visible() != show:
                    p.locator(f"[data-action={side}]").click()
            p.evaluate("SubStudio.ready()")
            before = self.state()
            self.board.focus()
            p.keyboard.press("Tab")
            inspect.wait_for()
            self.assertFalse(p.locator("header, footer, .bar, #left, #right").evaluate_all(
                "els => els.some(el => el.getClientRects().length)"
            ))
            self.assertGreater(self.board.bounding_box()["height"], before["viewport"]["h"])
            inspect.click()
            self.assertTrue(p.locator("#right .inspected").is_visible())
            inspect.click()
            p.keyboard.press("Escape")
            self.assertFalse(self.state()["selected"])
            p.mouse.move(500, 400)
            p.mouse.wheel(0, -240)
            p.wait_for_function("z => SubStudio.state().zoom !== z", arg=before["zoom"])
            panels.click()
            self.assertEqual(p.locator("#left").is_visible(), left)
            self.assertEqual(p.locator("#right").is_visible(), right)
            self.assertEqual(p.locator("[data-left].active").get_attribute("data-left"), "layers")
            self.assertEqual(p.locator("[data-right].active").get_attribute("data-right"), "history")
            self.wait_state(selected=[240], rect=before["rect"], zoom=before["zoom"])
            self.assertTrue(self.board.evaluate("el => document.activeElement === el"))
        self.call("focus", ids=[240], mode="design", openDevices=True)
        device = p.locator("#device")
        device.wait_for()
        panels.click()
        self.assertFalse(device.is_visible())
        p.keyboard.press("Tab")
        device.wait_for()
        self.assertEqual(device.get_attribute("data-entity"), "240")

    def test_collapsed_inspector_follows_manual_choice(self):
        p = self.page
        panel = p.locator("#right")
        p.locator('[data-action="right"]').click()
        self.assertFalse(panel.is_visible())
        self.call("focus", ids=[240], mode="design")
        self.assertTrue(panel.is_visible())
        self.call("new", name="换艇", kind="Player", discard=True)
        self.assertFalse(panel.is_visible())
        p.locator('[data-action="right"]').click()
        self.call("new", name="第二艘", kind="Player", discard=True)
        self.assertTrue(panel.is_visible())

    def test_canvas_focus_responsive_keyboard_and_restart(self):
        p = self.page
        panels = p.locator('[data-action="panels"]')
        search = p.locator("#part-search")
        search.press("Tab")
        self.assertEqual(panels.get_attribute("aria-pressed"), "false")
        panels.click()
        p.set_viewport_size(dict(width=850, height=600))
        p.locator('[data-action="inspect-panel"]').click()
        self.assertTrue(p.locator("#right").is_visible())
        p.keyboard.press("Control+s")
        p.locator("#save-name").press("Tab")
        self.assertTrue(p.locator("#modal").is_visible())
        self.assertEqual(panels.get_attribute("aria-pressed"), "true")
        p.keyboard.press("Escape")
        panels.click()
        self.assertTrue(p.locator("#left").is_visible())
        self.assertFalse(p.locator("#right").is_visible())
        panels.click()
        p.set_viewport_size(dict(width=1440, height=900))
        p.keyboard.press("Tab")
        self.assertTrue(p.locator("#left").is_visible())
        self.assertFalse(p.locator("#right").is_visible())
        panels.click()
        p.set_viewport_size(dict(width=630, height=600))
        p.locator('[data-action="inspect-panel"]').click()
        panels.click()
        self.assertFalse(p.locator("#left").is_visible())
        self.assertFalse(p.locator("#right").is_visible())
        panels.click()
        p.set_viewport_size(dict(width=1440, height=900))
        p.emulate_media(reduced_motion="reduce")
        p.reload()
        self.wait_for_workspace(p)
        self.assertEqual(panels.get_attribute("aria-pressed"), "false")
        self.assertTrue(p.locator("#right").is_visible())
        panels.click()
        self.call("close", discard=True)
        p.keyboard.press("Tab")
        self.assertTrue(p.locator("#start-screen").is_visible())
        self.assertFalse(panels.is_visible())
        self.assertEqual(panels.get_attribute("aria-pressed"), "false")

    def test_empty_workspace_shortcuts_library_and_discard(self):
        p = self.page
        p.keyboard.press("Control+w")
        self.wait_state(hasDocument=False, dirty=False, name=None)
        p.reload()
        p.locator("#loading.playing:not(.preparing)").wait_for(timeout=15000)
        self.assertEqual(p.locator("#boot-title").text_content(), "Welcome to UDS")
        self.assertEqual(p.locator("#loading button, #start-screen button:not([data-start])").count(), 0)
        p.locator("#start-screen").wait_for()
        self.wait_for_workspace(p)
        self.assertFalse(self.board.is_visible())
        self.assertEqual(p.locator(".start-actions > :first-child").text_content(), "SubStudio")
        self.assertEqual(p.title(), "SubStudio")
        self.assertFalse(self.state()["hasDocument"])
        for key in ["Control+s", "Control+v", "i", "Delete"]:
            p.keyboard.press(key)
        self.assertFalse(p.locator("dialog[open], #toast:not([hidden])").count())
        p.locator('[data-start="library"]').click()
        p.locator("#lib-search").fill("Dugong")
        p.locator(".library-entry").first.wait_for()
        p.keyboard.press("Escape")
        self.assertFalse(self.state()["hasDocument"])
        p.keyboard.press("Control+n")
        p.locator("#new-name").fill("照明试验")
        p.locator("#confirm").click()
        self.wait_state(hasDocument=True, name="照明试验", dirty=True)
        p.keyboard.press("Control+w")
        p.locator('#close-document [value="cancel"]').click()
        self.assertTrue(self.state()["dirty"])
        p.locator('[data-action="export"]').click()
        p.locator('[data-menu="close-document"]').click()
        p.locator('#close-document [value="discard"]').click()
        self.wait_state(hasDocument=False, dirty=False, document=None)
        p.locator("#input").set_input_files(GAME / "Content/Submarines/Dugong.sub")
        self.wait_state(hasDocument=True, name="Dugong", dirty=False)
        self.assertFalse(p.evaluate("SubStudio.ready().then(state => state.missing)"))
        self.assertTrue(self.board.is_visible())

    def test_campaign_import_selects_main_sub_and_preserves_open_document(self):
        def archive(multiplayer):
            mode = "true" if multiplayer else "false"
            session = f'<Gamesession submarine="深海一号" ismultiplayer="{mode}"/>'.encode()
            payload = BytesIO()
            for name, data in (
                ("Dugong.sub", original),
                ("gamesession.xml", session),
                ("深海一号.sub", ship),
            ):
                encoded = name.encode("utf-16-le")
                payload.write(struct.pack("<i", len(encoded) // 2) + encoded)
                payload.write(struct.pack("<i", len(data)) + data)
            return gzip.compress(payload.getvalue())

        p = self.page
        campaigns = self.editor.campaigns
        library = self.editor.studio.library
        home = library.projects.parent
        original = (GAME / "Content/Submarines/Dugong.sub").read_bytes()
        player = decode(original)
        player.set("name", "深海一号")
        ship = encode(player)
        single = home / "单人测试.save"
        single.write_bytes(archive(False))
        folder = home / "联机测试"
        folder.mkdir()
        multi = folder / "好友 #1.SAVE"
        multi.write_bytes(archive(True))
        (folder / "好友 #1_CharacterData.xml").write_bytes(b"<Characters/>")
        (folder / "好友 #1.save.bk0").write_bytes(archive(False))
        self.add_entities(dict(op="add", identifier="lamp", x=300, y=880))
        previous = self.state()
        self.assertTrue(previous["dirty"])
        self.assertEqual(campaigns.output.desktop, (home / "Desktop").resolve())
        self.assertEqual(library.extracted, (home / "Save/sub").resolve())
        with patch.object(library, "locals", home / "LocalMods"):
            p.locator('header [data-action="import"]').click()
            self.assertEqual(p.locator(".import-note").text_content(), "单人和联机存档均可以w")
            with p.expect_file_chooser() as picker:
                p.locator("#choose-file").click()
            picker.value.set_files([single, multi])
            self.assertEqual(p.locator(".dialog-error").text_content(), "请选中一份存档")
            p.locator("#input").set_input_files(single)
            p.locator("#campaign-preview img").wait_for(timeout=20000)
            self.assertEqual(p.locator(".campaign-info span").inner_text(), "单人战役")
            self.assertEqual(p.locator(".campaign-info strong").inner_text(), "深海一号")
            self.assertFalse(campaigns.output.desktop.exists())
            self.assertFalse(library.extracted.exists())
            p.locator("#campaign-reselect").click()
            with p.expect_file_chooser() as picker:
                p.locator("#choose-folder").click()
            picker.value.set_files(folder)
            p.locator("#campaign-submit").wait_for(timeout=20000)
            self.assertEqual(p.locator(".campaign-info span").inner_text(), "联机战役")
            p.locator('[value="local"]').check()
            p.locator("#campaign-submit").click()
            local = Path(p.locator(".campaign-result code").text_content())
            self.assertTrue(local.is_relative_to(home / "LocalMods"))
            self.assertEqual(decode(local.read_bytes()).get("name"), local.stem)
            self.assertTrue((local.parent / "filelist.xml").is_file())
            self.assertFalse(campaigns.output.desktop.exists())
            self.assertEqual(next(library.extracted.glob("*.sub")).read_bytes(), ship)
            self.assertFalse(campaigns.pending)
            p.locator("#campaign-open").click()
            self.assertEqual(p.locator("#modal-title").inner_text(), "放弃当前修改？")
            p.keyboard.press("Escape")
            p.locator("#modal").wait_for(state="hidden")
            p.keyboard.press("Control+o")
            p.locator('#modal [data-action="import"]').click()
            p.locator("#input").set_input_files(single)
            p.locator("#campaign-submit").click(timeout=20000)
            desktop = Path(p.locator(".campaign-result code").text_content())
            self.assertEqual(desktop.parent, campaigns.output.desktop)
            self.assertEqual(desktop.read_bytes(), ship)
            p.keyboard.press("Escape")
            p.locator("#modal").wait_for(state="hidden")
            status = self.call("status")
            self.assertTrue(status["dirty"] and status["canUndo"])
            self.assertEqual(status["document"], previous["document"])
            self.assertEqual(status["revision"], previous["revision"])
            self.assertFalse(campaigns.pending)
        self.call("library", refresh=True, limit=1)

    def hold_light_texture(self):
        self.call("new", kind="Player", name="灯光准备", discard=True)
        _, wall = self.add_entities(
            {"op": "add", "identifier": "lamp", "x": -16, "y": 24, "as": "lamp"},
            dict(
                op="set", id="lamp", component="LightComponent",
                attrs=dict(IsOn=True, Range=460, LightColor="255,0,0,255", Voltage=0, CastShadows=True),
            ),
            dict(op="add", kind="Structure", identifier="shella0deg", rect=[-200, -48, 400, 96]),
        )
        self.call("focus", ids=[], mode="clean", rect=[-300, 240, 600, 480], lighting=False)
        p = self.page
        p.evaluate("SubStudio.ready()")
        key = p.evaluate("async () => (await (await fetch('/api/catalog')).json()).prefabs.lamp.lights[0].texture.texture")
        url = self.url + "texture/" + key
        held = []
        p.route(url, held.append, times=1)
        with p.expect_request(url):
            p.locator('[data-action="lighting"]').click()
        p.locator("#light-status").wait_for()
        self.assertTrue(self.state()["layers"]["lighting"])
        return held[0], wall

    def test_light_preparation_cancel_and_wall_change(self):
        p = self.page
        route, wall = self.hold_light_texture()
        revision = self.state()["revision"]
        self.board.focus()
        p.keyboard.press("i")
        self.assertTrue(p.locator("#light-status").is_hidden())
        self.assertFalse(self.state()["layers"]["lighting"])
        self.assertEqual(self.state()["revision"], revision)
        p.keyboard.press("i")
        p.locator("#light-status").wait_for()
        self.add_entities(dict(op="move", ids=[wall], dx=500, dy=0))
        route.continue_()
        p.locator("#light-status").wait_for(state="hidden")

        def red_behind_wall():
            p.evaluate("SubStudio.ready()")
            return self.board.evaluate(
                '''(canvas, [x,y]) => {
                    const r = canvas.getBoundingClientRect()
                    return canvas.getContext('2d').getImageData(
                      (x-r.x)*canvas.width/r.width, (y-r.y)*canvas.height/r.height, 1, 1).data[0]
                }''',
                self.screen([0, -175]),
            )

        self.assertGreater(red_behind_wall(), 12)
        self.call("undo")
        self.assertLess(red_behind_wall(), 4)
        p.keyboard.press("i")
        p.keyboard.press("i")
        self.assertLess(red_behind_wall(), 4)
        self.assertTrue(p.locator("#light-status").is_hidden())

    def test_light_preparation_does_not_cross_documents(self):
        route, _ = self.hold_light_texture()
        new = self.call("new", kind="Player", name="无灯光", discard=True)
        route.continue_()
        self.page.evaluate("SubStudio.ready()")
        self.assertTrue(self.page.locator("#light-status").is_hidden())
        self.assertFalse(self.state()["layers"]["lighting"])
        self.assertEqual(self.state()["revision"], new["revision"])

    def test_light_texture_failure_leaves_editable_unlit_scene(self):
        p = self.page
        route, wall = self.hold_light_texture()
        revision = self.state()["revision"]
        route.abort()
        p.locator("#toast.error", has_text="灯光预览失败").wait_for()
        self.assertFalse(self.state()["layers"]["lighting"])
        self.assertTrue(p.locator("#light-status").is_hidden())
        self.assertEqual(self.state()["revision"], revision)
        self.add_entities(dict(op="move", ids=[wall], dx=10, dy=0))
        self.assertEqual(self.inspect(wall)["rect"][0], -190)
        p.locator('[data-action="lighting"]').click()
        p.locator("#light-status").wait_for(state="hidden")
        self.assertTrue(self.state()["layers"]["lighting"])

    def test_light_preview_edit_and_undo(self):
        p = self.page
        self.call("focus", ids=[204], mode="design")
        initial = self.state()
        light = p.locator('[data-action="lighting"]')
        light.click()
        self.assertTrue(self.state()["layers"]["lighting"])
        self.assertEqual(self.state()["revision"], initial["revision"])
        self.assertFalse(self.state()["dirty"])
        self.assertEqual(self.state()["selected"], [204])
        slider = p.locator("[data-light-level]")
        slider.scroll_into_view_if_needed()
        box = slider.bounding_box()
        y = box["y"] + box["height"] / 2
        p.mouse.move(box["x"] + box["width"] / 2, y)
        p.mouse.down()
        p.mouse.move(box["x"] + box["width"] - 2, y, steps=4)
        self.assertEqual(p.locator(".light-level output").text_content(), "255")
        self.assertEqual(self.state()["revision"], initial["revision"])
        with self.edit():
            p.mouse.up()
        field = p.locator('input[data-field="LightColor"]')
        self.assertEqual(field.input_value(), "255,0,0,255")
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(field.input_value(), "255,0,0,100")
        self.assertFalse(self.state()["dirty"])
        self.board.focus()
        p.keyboard.press("p")
        self.assertEqual(self.state()["layers"]["mode"], "clean")
        self.assertTrue(self.state()["layers"]["lighting"])
        p.keyboard.press("i")
        self.assertEqual(light.get_attribute("aria-pressed"), "false")
        self.call("focus", ids=[205], mode="design", lighting=True)
        with self.edit():
            p.locator("[data-light-level]").click()
        self.assertGreater(int(self.inspect(205)["attrs"]["AmbientLight"].split(",")[-1]), 100)

    def test_random_decorations_and_planter_contents(self):
        p = self.page
        self.call("new", name="随机装饰", kind="Player", discard=True)
        keys = ["diamond", "chalcopyrite", "elastinplant", "op_gardenplanter2"]
        warning = "随机装饰"
        for key in keys:
            p.locator("#part-search").fill(key)
            part = p.locator(f'[data-prefab="{key}"]')
            part.hover()
            self.assertIn(warning, p.locator("#tip").inner_text())
        ids = self.add_entities(
            *(dict(op="add", identifier=key, x=x, y=300 - i * 200)
              for i, key in enumerate(keys) for x in (-100, 100))
        )
        planter, seed = self.add_entities(
            dict(op="add", identifier="smallplanter", x=600, y=50),
            dict(op="add", identifier="saltvineseed", x=700, y=50),
        )
        self.add_entities(dict(op="contain", id=seed, container=planter, slot=0))
        self.assertEqual(self.inspect(ids[-1])["containers"], [])

        def artwork():
            self.call("focus", ids=[], mode="clean", rect=[-400, 400, 800, 800])
            p.mouse.move(0, 0)
            p.evaluate("SubStudio.ready()")
            return self.board.evaluate("canvas => canvas.toDataURL()")

        before = artwork()
        x, y = self.screen([0, 0])
        p.mouse.move(x, y)
        p.mouse.down(button="middle")
        p.mouse.move(x + 80, y - 40, steps=3)
        p.mouse.up(button="middle")
        zoom = self.state()["zoom"]
        p.mouse.wheel(0, -240)
        p.wait_for_function("z => SubStudio.state().zoom > z", arg=zoom)
        self.add_entities(dict(op="move", ids=[planter], dx=50, dy=0))
        self.assertTrue(before == artwork(), "移动视图或无关对象改变了装饰")
        self.call("save")
        entry = next(v for v in self.call("library", source="project")["items"] if v["name"] == "随机装饰")
        self.call("open", key=entry["key"], discard=True)
        self.assertEqual(self.inspect(planter)["containers"][0]["slots"][0], [seed])
        self.assertTrue(before == artwork(), "重新打开相同蓝图后预览发生变化")
        shot = p.evaluate("SubStudio.snapshot({mode:'clean', width:400, height:800, rect:[-170,400,400,800]})")
        self.assertFalse(shot["failed"])
        with Image.open(BytesIO(base64.b64decode(shot["png"]))) as image:
            for i, key in enumerate(keys):
                y = i * 200
                left = image.crop((0, y, 200, y + 200))
                right = image.crop((200, y, 400, y + 200))
                self.assertNotEqual(left, right, key)
        (cabinet,) = self.add_entities(dict(op="add", identifier="mediumwindowedsteelcabinet", x=500, y=50))
        self.add_entities(dict(op="contain", id=ids[0], container=cabinet, slot=0))
        self.add_entities(dict(op="contain", id=ids[0], container=None))
        self.assertNotIn("parent", self.inspect(ids[0]))

    def test_display_scroll_clipping_wrap_and_idle(self):
        p = self.page
        self.call("new", kind="Player", name="滚动", discard=True)
        text = "潜艇电力 ABCDEFGHIJKLMNOP 末尾"
        display, = self.add_entities(
            {"op": "add", "identifier": "textdisplay", "x": 0, "y": 0, "as": "lcd"},
            dict(op="set", id="lcd", component="ItemLabel", attrs=dict(Text=text, ScrollSpeed=80)),
        )
        self.call("focus", ids=[display], mode="design", rect=[-40, 50, 150, 100])
        field = p.locator('[data-component="ItemLabel"][data-field="Text"]')
        field.wait_for(state="attached")
        self.assertEqual(field.input_value(), text)
        self.call("focus", ids=[], mode="clean", rect=[-40, 50, 150, 100])
        p.evaluate("SubStudio.ready()")
        p.evaluate("""async () => {
            const {View} = await import('./view.js')
            const draw = View.prototype.draw
            window.framesDrawn = 0
            View.prototype.draw = function(...args) {
              window.framesDrawn++
              return draw.apply(this, args)
            }
        }""")
        first = self.board.evaluate("c => c.toDataURL()")
        p.wait_for_function("() => framesDrawn >= 4")
        self.assertNotEqual(first, self.board.evaluate("c => c.toDataURL()"))
        p.emulate_media(reduced_motion="reduce")

        def idle():
            p.evaluate("SubStudio.ready()")
            p.wait_for_timeout(150)
            count = p.evaluate("framesDrawn")
            p.wait_for_timeout(200)
            self.assertEqual(p.evaluate("framesDrawn"), count)

        idle()
        p.emulate_media(reduced_motion="no-preference")
        p.wait_for_function("n => framesDrawn > n + 2", arg=p.evaluate("framesDrawn"))
        self.call("focus", ids=[], mode="clean", rect=[300, 300, 100, 100])
        idle()
        self.call("focus", ids=[], mode="clean", rect=[-40, 50, 150, 100])
        for attrs in (dict(Text="好"), dict(Text=""), dict(Text=text, Scrollable=False)):
            self.add_entities(dict(op="set", id=display, component="ItemLabel", attrs=attrs))
            idle()

        result = p.evaluate("""async text => {
            const {Art} = await import('./art.js')
            const art = new Art()
            const canvas = document.createElement('canvas')
            const g = canvas.getContext('2d')
            const part = {label:{scrollable:'true', scrollspeed:80, padding:'10,2,10,2'},
              left:0, top:0, width:76, height:24, scale:1, text, tint:[255,255,255,255]}
            const paint = t => {
              g.clearRect(0,0,300,150)
              art.drawPart(g, part, 1, t)
              return canvas.toDataURL()
            }
            const start = paint(0)
            g.font = '12px "Segoe UI", "Microsoft YaHei UI", sans-serif'
            const length = g.measureText(text).width, space = g.measureText(' ').width
            const end = paint((length-50)/80)
            const outside = g.getImageData(66,0,100,24).data.some(Boolean) ||
                            g.getImageData(0,0,10,24).data.some(Boolean)
            const blank = paint(length/80)
            g.clearRect(0,0,300,150)
            const empty = canvas.toDataURL()
            return [start !== end, end !== empty, !outside, blank === empty,
              start === paint((length+Math.ceil(56/space)*space)/80)]
        }""", text)
        self.assertEqual(result, [True] * 5)
        opts = dict(mode="clean", width=480, height=320, rect=[-40, 50, 150, 100])
        self.add_entities(dict(op="set", id=display, component="ItemLabel", attrs=dict(Scrollable=True)))
        self.assertEqual(self.call("snapshot", **opts)["png"], self.call("snapshot", **opts)["png"])

    def test_export_png_from_preview(self):
        page = self.page
        page.locator('[data-action="export"]').click()
        page.locator('[data-menu="png"]').click()
        page.locator("#shot-width").select_option("1280")
        page.locator("#shot-size", has_text="1280 × 720").wait_for(timeout=30000)
        preview = page.locator("#shot-preview img").get_attribute("src")
        self.assertIsNotNone(self.editor.renderer.page)
        with page.expect_download() as event:
            page.locator("#confirm").click()
        data = Path(event.value.path()).read_bytes()
        self.assertEqual(data, base64.b64decode(preview.split(",", 1)[1]))
        with Image.open(BytesIO(data)) as image:
            self.assertEqual((image.format, image.size), ("PNG", (1280, 720)))

    def test_light_projection_shadows_hull_and_animation(self):
        self.call("new", kind="Shuttle", name="灯光", discard=True)
        lamp, door, _ = self.add_entities(
            {"op": "add", "identifier": "lamp", "x": -16, "y": 24, "as": "source"},
            dict(
                op="set",
                id="source",
                component="LightComponent",
                attrs=dict(IsOn=True, Range=460, LightColor="255,0,0,255", Voltage=0, CastShadows=True),
            ),
            dict(op="add", identifier="doorwbuttons", x=60, y=100),
        )

        def paint(**options):
            args = dict(mode="clean", width=520, height=320, rect=[-260, 160, 520, 320], lighting=True)
            shot = self.page.evaluate("o=>SubStudio.snapshot(o)", args | options)
            self.assertFalse(shot["failed"])
            with Image.open(BytesIO(base64.b64decode(shot["png"]))) as image:
                return image.convert("RGBA")

        def red(image):
            return image.getpixel((435, 160))[0]

        def adjust(**attrs):
            return dict(op="set", id=lamp, component="LightComponent", attrs=attrs)

        dark = paint()
        self.assertLess(red(dark), 4)
        self.assertGreater(dark.getpixel((285, 160))[0], 20)
        rev = self.state()["revision"]
        self.assertGreater(
            red(paint(operations=[dict(op="set", id=door, component="Door", attrs={"IsOpen": True})])), 12
        )
        self.assertGreater(red(paint(operations=[adjust(CastShadows=False)])), 12)
        self.assertEqual(self.state()["revision"], rev)
        self.add_entities(adjust(CastShadows=False, BlinkFrequency=1))
        self.assertGreater(red(paint(lightTime=0.25)), 12)
        self.assertLess(red(paint(lightTime=0.75)), 4)
        self.add_entities(adjust(BlinkFrequency=0, PulseFrequency=1, PulseAmount=1))
        self.assertLess(red(paint(lightTime=0.25)), 4)
        self.assertGreater(red(paint(lightTime=0.75)), 12)
        self.add_entities(
            adjust(PulseFrequency=0, DrawBehindSubs=True),
            dict(op="add", kind="Hull", rect=[-210, 120, 420, 240], attrs=dict(AmbientLight="0,0,255,200")),
        )
        lit = paint()
        self.assertLess(red(lit), 4)
        self.assertGreater(lit.getpixel((435, 160))[2], 50)
        self.assertGreater(lit.getpixel((480, 160))[0], 10)
        alpha = paint(transparent=True).getchannel("A")
        self.assertEqual(alpha.getpixel((435, 160)), 0)
        self.assertEqual(alpha.tobytes(), paint(transparent=True, lighting=False).getchannel("A").tobytes())

    def marquee(self, start, end, expected, *modifiers):
        p = self.page
        before = self.state()
        for key in modifiers:
            p.keyboard.down(key)
        p.mouse.move(*self.screen(start))
        p.mouse.down()
        p.mouse.move(*self.screen(end), steps=3)
        p.locator("#box-count").wait_for()
        p.evaluate("SubStudio.ready()")
        preview = self.state()
        self.assertEqual(preview["selected"], before["selected"])
        ids = preview["marquee"]["ids"]
        self.assertCountEqual(ids, expected)
        self.assertIn(f"{len(ids)} 个", p.locator("#box-count").inner_text())
        p.mouse.up()
        for key in reversed(modifiers):
            p.keyboard.up(key)
        after = self.state()
        self.assertEqual(after["selected"], ids)
        self.assertEqual(after["revision"], before["revision"])
        self.assertNotIn("marquee", after)
        self.assertTrue(p.locator("#box-count").is_hidden())

    def test_marquee_rendered_stack_and_crossing(self):
        self.call("new", name="框选", kind="Player", discard=True)
        *stack, cabinet, wrench = self.add_entities(
            *(
                dict(
                    op="add", identifier="junctionbox", x=-140, y=80,
                    attrs=dict(Rotation=90, SpriteDepth=i / 40),
                )
                for i in range(1, 33)
            ),
            dict(op="add", identifier="mediumwindowedsteelcabinet", x=80, y=100),
            dict(op="add", identifier="wrench", x=90, y=80),
        )
        self.add_entities(dict(op="contain", id=wrench, container=cabinet, slot=0))
        self.call("focus", ids=[], mode="design", rect=[-260, 200, 560, 400])
        p = self.page
        p.evaluate("SubStudio.ready()")
        self.marquee([-64, 5], [-160, 67], stack, "Control")
        self.marquee([-160, 67], [-64, 5], stack, "Control", "Shift")
        self.marquee([70, 110], [180, -100], [*stack, cabinet], "Shift")
        self.marquee([-159, 44], [-149, 28], [], "Control")
        self.marquee([-159, 44], [-149, 28], stack, "Control", "Alt")
        self.marquee([-121, 78], [-100, 70], [], "Control", "Alt")
        toggle = p.get_by_role("button", name="交叉框选", exact=True)
        toggle.click()
        self.assertEqual(toggle.get_attribute("aria-pressed"), "true")
        self.marquee([80, 100], [82, 97], [])
        self.marquee([98, 82], [114, 72], [cabinet], "Control")
        p.keyboard.down("Alt")
        p.mouse.click(*self.screen([-112, 36]))
        first = self.state()["selected"]
        p.mouse.click(*self.screen([-112, 36]))
        p.keyboard.up("Alt")
        self.assertIn(first[0], stack)
        self.assertIn(self.state()["selected"][0], stack)
        self.assertNotEqual(self.state()["selected"], first)

    def test_marquee_rotated_corner_and_flipped_alpha(self):
        self.call("new", name="轮廓", kind="Player", discard=True)
        box, cabinet = self.add_entities(
            dict(op="add", identifier="junctionbox", x=-140, y=80, attrs=dict(Rotation=45)),
            dict(
                op="add", identifier="mediumwindowedsteelcabinet", x=10, y=200,
                attrs=dict(Scale=1, flippedx=True),
            ),
        )
        self.call("focus", ids=[], mode="design", rect=[-230, 240, 480, 480])
        self.page.evaluate("SubStudio.ready()")
        self.marquee([-158, 83], [-149, 74], [], "Control", "Alt")
        self.marquee([-142, 17], [-134, 10], [box], "Control", "Alt")
        x, y, w, h = self.inspect(cabinet)["rect"]
        left, top = x + w / 2 - 84, y - h / 2 + 188.5
        self.marquee([left + 9, top - 21], [left + 13, top - 28], [], "Control", "Alt")
        self.marquee([left + 155, top - 21], [left + 159, top - 28], [cabinet], "Control", "Alt")

    def test_marquee_modifiers_and_cancel(self):
        p = self.page
        a, b, wire = self.add_wired_devices()
        self.call("focus", ids=[b], mode="wires", rect=[-300, 1250, 600, 500])
        revision = self.state()["revision"]
        for cancel in ("Escape", "pointercancel", "release", "new"):
            p.keyboard.down("Control")
            p.mouse.move(*self.screen([-120, 960]))
            p.mouse.down()
            p.mouse.move(*self.screen([-60, 920]))
            badge = p.locator("#box-count")
            badge.wait_for()
            self.assertIn("包含 · 0 个", badge.inner_text())
            p.keyboard.down("Alt")
            badge.filter(has_text="交叉 · 1 个").wait_for()
            self.assertEqual(self.state()["marquee"]["ids"], [wire])
            p.keyboard.down("Shift")
            badge.filter(has_text="交叉 · 2 个").wait_for()
            self.assertCountEqual(self.state()["marquee"]["ids"], [b, wire])
            if cancel == "Escape":
                p.keyboard.press("Escape")
            elif cancel == "pointercancel":
                self.board.dispatch_event("pointercancel")
            elif cancel == "release":
                p.keyboard.up("Shift")
            else:
                revision = self.call("new", kind="Player", name="新蓝图", discard=True)["revision"]
            p.mouse.up()
            for key in ("Shift", "Alt", "Control"):
                p.keyboard.up(key)
            self.assertTrue(badge.is_hidden())
            self.assertNotIn("marquee", self.state())
            self.assertEqual(self.state()["revision"], revision)
            if cancel == "release":
                self.assertEqual(self.state()["selected"], [wire])
                self.marquee([-115, 995], [-235, 1150], [a], "Control")
                self.marquee([135, 930], [-170, 1070], [wire], "Control")
                self.call("focus", ids=[b], mode="wires", rect=[-300, 1250, 600, 500])
            else:
                self.assertEqual(self.state()["selected"], [] if cancel == "new" else [b])

    def test_box_selection_and_locked_layers(self):
        p = self.page
        a, b, hull = self.add_entities(
            dict(op="add", identifier="junctionbox", x=-150, y=1080, attrs={"Layer": "Test"}),
            dict(op="add", identifier="junctionbox", x=60, y=1080, attrs={"HiddenInGame": True}),
            dict(op="add", kind="Hull", rect=[-175, 1100, 380, 180]),
        )
        self.call("focus", ids=[], mode="design", rect=[-300, 1250, 600, 500])
        revision = self.state()["revision"]
        self.drag([-200, 1140], [210, 890])
        self.assertCountEqual(self.state()["selected"], [a, b], p.locator("#toast").text_content())
        p.locator('[data-left="layers"]').click()
        p.locator('[data-lock="Test"]').click()
        self.assertEqual(self.state()["selected"], [b])
        p.locator('[data-lock="@Hidden"]').click()
        self.assertEqual(self.state()["selected"], [])
        self.marquee([-200, 1140], [210, 890], [])
        self.board.focus()
        p.keyboard.press("Control+a")
        self.assertFalse({a, b, hull}.intersection(self.state()["selected"]))
        p.locator('[data-eye="@Hull"]').click()
        self.drag([-200, 1140], [210, 890])
        self.assertEqual(self.state()["selected"], [hull])
        p.locator('[data-lock="Test"]').click()
        self.marquee([-175, 1100], [20, 920], [a], "Control")
        p.locator('[data-eye="@Item"]').click()
        self.assertEqual(self.state()["selected"], [])
        self.marquee([-175, 1100], [20, 920], [], "Control")
        self.assertEqual(self.state()["revision"], revision)

    def test_rapid_nudges_and_history(self):
        p = self.page
        (box,) = self.add_entities(dict(op="add", identifier="junctionbox", x=20, y=880))
        self.call("focus", ids=[box], mode="design")
        before = self.state()["revision"]
        self.board.focus()
        for key in ("ArrowRight", "ArrowRight", "Shift+ArrowUp", "ArrowLeft"):
            p.keyboard.press(key)
        self.wait_state(revision=before + 4)
        self.assertEqual(self.inspect(box)["rect"][:2], [21, 896])
        p.keyboard.press("Control+z")
        p.keyboard.press("Control+z")
        self.wait_state(revision=before + 6)
        self.assertEqual(self.inspect(box)["rect"][:2], [22, 880])
        p.keyboard.press("Control+y")
        p.keyboard.press("Control+Shift+z")
        self.wait_state(revision=before + 8)
        self.assertEqual(self.inspect(box)["rect"][:2], [21, 896])
        self.assertFalse(p.locator("#toast.error").is_visible())

    def test_property_hints_delay_dismissal_and_dialog(self):
        p = self.page
        p.locator("#theme-toggle").click()
        self.call("focus", ids=[240], mode="design")
        p.get_by_text("其他属性", exact=True).click()
        field = p.locator('[data-help-key="ImpactTolerance" i]')
        field.scroll_into_view_if_needed()
        p.mouse.move(400, 440)
        p.evaluate("""()=>{
            window.hintTime={}
            document.addEventListener('pointerover',e=>{
                if(e.target.closest('[data-help-key="ImpactTolerance" i]')) hintTime.enter=performance.now()
            },true)
            document.addEventListener('beforetoggle',e=>{
                if(e.target.id==='property-help' && e.newState==='open') hintTime.shown=performance.now()
            },true)
        }""")
        tip = p.locator("#property-help:popover-open")
        field.locator(".key").hover()
        p.wait_for_timeout(520)
        self.assertFalse(tip.count())
        p.mouse.move(400, 440)
        p.wait_for_timeout(570)
        self.assertFalse(tip.count())
        field.locator(".key").hover()
        tip.wait_for(timeout=2300)
        elapsed = p.evaluate("hintTime.shown-hintTime.enter")
        self.assertGreaterEqual(elapsed, 985)
        self.assertLess(elapsed, 1800)
        self.assertIn("0", tip.inner_text())
        self.assertEqual(tip.locator("small,code,strong").count(), 0)
        self.assertNotIn("ImpactTolerance", tip.inner_text())
        self.assertEqual(field.get_attribute("data-help-key").lower(), "impacttolerance")
        self.assertFalse(field.locator("[title]").count())
        self.assertEqual(tip.evaluate("el=>getComputedStyle(el).pointerEvents"), "none")
        self.assertLess(tip.bounding_box()["x"] + tip.bounding_box()["width"], field.bounding_box()["x"])
        p.mouse.move(400, 440)
        self.assertFalse(tip.count())
        group = p.locator('[data-help-component="PowerTransfer" i]').first
        group.hover()
        tip.wait_for(timeout=2300)
        self.assertIn("电力", tip.inner_text())
        group.click()
        self.assertFalse(tip.count())
        field.locator("input").hover()
        tip.wait_for(timeout=2300)
        p.mouse.wheel(0, -165)
        tip.wait_for(state="hidden", timeout=650)
        p.locator("#doc-title").click()
        price = p.locator('#modal [data-meta="price"]')
        price.hover()
        tip.wait_for(timeout=2300)
        self.assertTrue(tip.evaluate("n=>!!n.closest('dialog[open]')"))
        self.assertIn("马克", tip.inner_text())
        price.click()
        self.assertFalse(tip.count())
        p.keyboard.press("Escape")
        self.assertFalse(tip.count())

    def test_help_for_editable_fields_and_component_specific_meanings(self):
        import edits

        fields = []
        for owner, attrs in edits._ENTITY_FIELDS.items():
            fields.extend((owner, k) for k in attrs.values())
        for owner, attrs in edits._PREFAB_FIELDS.items():
            fields.extend((owner, k) for k in attrs)
        for owner, attrs in edits._EDITABLE.items():
            fields.extend((owner, k) for k in attrs)
        for owner, attrs in edits._COMPONENT_EXTRAS.items():
            fields.extend((owner, k) for k in attrs.split())
        fields.extend(("ItemComponent", key) for key in edits._COMPONENT_FIELDS)
        fields.extend(
            [
                ("Terminal", "msg8"),
                ("Terminal", "Color12"),
                ("Terminal", "welcomemessage0"),
                ("Submarine", "price"),
                ("WayPoint", "spawn"),
            ]
        )
        result = self.page.evaluate(
            """async fields=>{
            const zh=await import('/zh.js')
            const missing=fields.filter(([owner,key])=>!zh.propertyHelp(key,owner) || zh.propertyName(key,owner)===key)
            const modules=await Promise.all(['entities','devices','signals','resources'].map(n=>import('/help-'+n+'.js')))
            const mapped=new Set()
            for (const {default:entries} of modules) {
                for(const [id,help] of Object.entries(entries)) {
                    const parts=id.split('.'), key=parts.pop(),owner=parts[0]||''
                    if(mapped.has(id.toLowerCase()) || !help || zh.propertyHelp(key,owner)!==help || zh.propertyName(key,owner)===key) missing.push(id)
                    mapped.add(id.toLowerCase())
                }
            }
            const groups=(await import('/help-components.js')).default
            for(const k in groups) if(!zh.componentHelp(k) || zh.componentName(k)===k) missing.push(k)
            return {missing,range:['LightComponent','WifiComponent','MeleeWeapon'].map(c=>zh.propertyHelp('range',c)),
                power:zh.propertyHelp('Capacity','PowerContainer'),slots:zh.propertyHelp('capacity','ItemContainer')}
        }""",
            fields,
        )
        self.assertEqual(result["missing"], [])
        self.assertEqual(len(set(result["range"])), 3)
        self.assertNotEqual(result["power"], result["slots"])

    def test_repeated_coordinate_steps(self):
        (box,) = self.add_entities(dict(op="add", identifier="junctionbox", x=20, y=880))
        self.call("focus", ids=[box], mode="design")
        p = self.page
        before = self.state()["revision"]
        increase = p.locator('[aria-label^="增加横坐标 "]')
        increase.click(click_count=3)
        p.locator('[aria-label^="减少纵坐标 "]').click(modifiers=["Shift"])
        for _ in range(4):
            increase.click()
        self.wait_state(revision=before + 8)
        self.assertEqual(self.inspect(box)["rect"][:2], [27, 870])
        self.assertFalse(p.locator("#toast.error").is_visible())

    def test_label_respects_locked_hull(self):
        p = self.page
        (hull,) = self.add_entities(dict(op="add", kind="Hull", rect=[-175, 1100, 380, 180]))
        self.call("focus", ids=[hull], mode="rooms")
        p.locator('[data-left="layers"]').click()
        p.locator('[data-lock="@Hull"]').click()
        self.assertFalse(self.state()["selected"])
        labels = p.evaluate("SubStudio.ready()")["labels"]
        label = next(s for s in labels if s["id"] == hull)
        board = self.board.bounding_box()
        p.mouse.click(board["x"] + label["x"] + 4, board["y"] + label["y"] + 4)
        self.assertFalse(self.state()["selected"])

    def test_locked_wire_cannot_be_disconnected_from_a_device(self):
        p = self.page
        a, b, wire = self.add_wired_devices()
        self.call("focus", ids=[b], mode="wires")
        p.locator('[data-tool="wire"]').click()
        p.locator('[data-left="layers"]').click()
        disconnect = p.locator(f'[data-disconnect="{wire}"]')
        self.assertTrue(disconnect.is_enabled())
        p.locator('[data-lock="@Wire"]').click()
        self.assertFalse(disconnect.is_enabled())
        p.locator('[data-lock="@Wire"]').click()
        self.assertTrue(disconnect.is_enabled())
        with self.edit():
            disconnect.click()
        self.assertEqual(self.inspect(a)["pins"][0]["wires"], [])

    def test_numeric_input_keeps_keyboard_focus_after_change(self):
        p = self.page
        (box,) = self.add_entities(dict(op="add", identifier="junctionbox", x=20, y=880))
        self.call("focus", ids=[box], mode="design")
        x = p.get_by_label("横坐标", exact=True)
        x.focus()
        for _ in range(2):
            with self.edit():
                p.keyboard.press("ArrowUp")
            self.assertTrue(x.evaluate("input => input === document.activeElement"))
        self.assertEqual(self.inspect(box)["rect"][:2], [22, 880])
        start = self.state()["revision"]
        p.keyboard.press("ArrowDown")
        p.keyboard.press("ArrowUp")
        self.wait_state(revision=start + 2)
        self.assertEqual(self.inspect(box)["rect"][:2], [22, 880])

    def test_signal_text_keeps_booleans_and_leading_zeros(self):
        memory, terminal = self.add_entities(
            dict(op="add", identifier="memorycomponent", x=0, y=900),
            dict(op="add", identifier="terminal", x=96, y=910),
        )
        self.call(
            "edit",
            dryRun=False,
            operations=[
                dict(op="set", id=memory, component="MemoryComponent", attrs={"Value": "false"}),
                dict(
                    op="set",
                    id=terminal,
                    component="Terminal",
                    attrs=dict(msg0="true", color0="00110022", welcomemessage0=True, WelcomeMessage="0001"),
                ),
            ],
        )
        self.call("focus", ids=[memory], mode="design")
        p = self.page
        value = p.locator('[data-component="MemoryComponent"][data-field="Value"]')
        self.assertEqual(value.get_attribute("type"), "text")
        value.locator("xpath=ancestor::details[1]/summary").click()
        with self.edit():
            value.fill("0012")
            value.press("Enter")
        self.assertEqual(value.input_value(), "0012")
        self.call("focus", ids=[terminal], mode="design")
        for field, text in (("msg0", "true"), ("color0", "00110022"), ("WelcomeMessage", "0001")):
            el = p.locator(f'[data-component="Terminal"][data-field="{field}"]')
            self.assertEqual(el.get_attribute("type"), "text")
            self.assertEqual(el.input_value(), text)
        self.assertTrue(p.locator('[data-component="Terminal"][data-field="welcomemessage0"]').is_checked())

    def test_save_download_and_publish_destinations(self):
        p = self.page
        self.call("new", kind="Player", name="导出位置", discard=True)
        p.locator('[data-action="save"]').click()
        self.assertIn("Projects", p.locator(".save-target").inner_text())
        p.locator("#confirm").click()
        notice = p.locator("#toast")
        p.locator("#publish-saved").wait_for()
        project = self.editor.studio.library.projects / "导出位置.sub"
        self.assertTrue(project.is_file())
        self.assertIn(str(project), notice.inner_text())
        self.assertIn("项目已保存", notice.inner_text())
        p.locator("#publish-saved").click()
        self.assertIn("LocalMods", p.locator(".save-target").first.inner_text())
        self.assertIn(str(project), p.locator("#modal").inner_text())
        p.keyboard.press("Escape")
        p.locator('[data-action="export"]').click()
        p.locator('[data-menu="download"]').click()
        self.assertIn("浏览器下载", p.locator(".save-target").inner_text())
        with p.expect_download() as event:
            p.locator("#confirm").click()
        self.assertEqual(decode(event.value.path().read_bytes()).get("name"), "导出位置")
        self.assertIn("已生成", notice.inner_text())
        self.assertNotIn("已保存", notice.inner_text())

    def test_ship_sale_dialog_and_quick_save(self):
        p = self.page
        p.locator('[data-action="save"]').click()
        p.locator("#save-name").fill("配备测试艇")
        p.locator("#save-price").fill("28450")
        p.locator("#save-ismanuallyoutfitted").check()
        p.locator("#modal .save-more summary").first.click()
        p.locator("#save-recommendedcrewsizemin").fill("8")
        p.locator("#save-recommendedcrewsizemax").fill("12")
        p.locator("#confirm").click()
        p.locator("#modal").wait_for(state="hidden")
        pending = []

        def hold_save(route):
            if route.request.method == "POST" and route.request.post_data_json.get("action") == "save":
                pending.append(route)
            else:
                route.continue_()

        p.route("**/api", hold_save)
        self.board.focus()
        with self.edit():
            with p.expect_request(lambda req: req.url.endswith("/api") and req.method == "POST"
                                  and req.post_data_json.get("action") == "save"):
                p.keyboard.press("Control+s")
            self.assertFalse(p.locator("#modal").is_visible())
            p.locator('[data-action="save"]').click()
            pending[0].continue_()
        self.assertFalse(self.state()["dirty"])
        self.assertEqual(p.locator("#save-price").input_value(), "28450")
        self.assertTrue(p.locator("#save-ismanuallyoutfitted").is_checked())
        self.assertEqual(p.locator("#save-recommendedcrewsizemin").input_value(), "8")
        self.assertEqual(p.locator("#save-recommendedcrewsizemax").input_value(), "12")

    def test_harbor_module_draft(self):
        p = self.page
        self.call("new", name="港口草稿", kind="OutpostModule", discard=True)
        p.locator('[data-action="save"]').click()
        p.locator("#save-HarborSale").check()
        self.assertTrue(p.locator("#save-publish").is_visible())
        p.locator("#save-HarborCategory").select_option("medical")
        p.locator("#save-BuildSteps").fill("3")
        p.locator("#add-cost").click()
        p.locator("#cost-search").fill("steel")
        p.locator('[data-material="steel"]').click()
        p.locator('[data-cost="steel"] input').fill("4")
        p.locator("#confirm").click()
        p.locator("#modal").wait_for(state="hidden")
        settings = self.call("save_options")["harbor"]
        self.assertEqual(settings["category"], "medical")
        self.assertEqual(settings["timeStepsToBuild"], 3)
        self.assertEqual(settings["materials"], [dict(item="steel", amount=4)])

    def test_invalid_properties_restore_without_losing_dialog_edits(self):
        p = self.page
        original = self.state()["revision"]
        p.locator("#doc-title").click()
        description = p.locator('[data-meta="description"]')
        description.fill("保留这次修改")
        p.locator("#modal details summary").click()
        cargo = p.locator('[data-meta="cargocapacity" i]')
        previous = cargo.input_value()
        for submit in ("blur", "Enter", "click"):
            cargo.fill("104; ; ; ;")
            if submit == "blur":
                cargo.blur()
            elif submit == "Enter":
                cargo.press("Enter")
            else:
                p.locator("#confirm").click()
            self.assertIn("货物容量", p.locator(".dialog-error").inner_text())
            self.assertEqual(cargo.input_value(), previous)
            self.assertEqual(description.input_value(), "保留这次修改")
            self.assertEqual(self.state()["revision"], original)
        with self.edit():
            cargo.fill("104")
            cargo.press("Enter")
        p.locator("#modal").wait_for(state="hidden")
        meta = self.call("scene")["meta"]
        self.assertEqual((meta["cargocapacity"], meta["description"]), ("104", "保留这次修改"))
        for target, submit in ((240, "blur"), (1, "Enter")):
            self.call("focus", ids=[target], mode="design")
            tint = p.locator('[data-field="SpriteColor" i]')
            previous = tint.input_value()
            tint.fill("255,255,; ;255,255")
            if submit == "blur":
                tint.blur()
            else:
                tint.press("Enter")
            p.wait_for_function("v => document.querySelector('[data-field=SpriteColor i]')?.value === v", arg=previous)
            self.assertIn("贴图颜色", p.locator("#toast.error").inner_text())
            self.assertTrue(tint.locator("../input[@data-tint]").is_visible())
            with self.edit():
                tint.fill("0,64,255,128")
                tint.press("Enter")
            self.assertEqual(self.inspect(target)["attrs"]["SpriteColor"], "0,64,255,128")
        self.assertEqual(self.state()["revision"], original + 3)

    def test_numeric_edit_survives_tab_and_save_shortcut(self):
        p = self.page
        (item,) = self.add_entities(dict(op="add", identifier="junctionbox", x=20, y=880))
        self.call("focus", ids=[item], mode="design")
        x = p.get_by_label("横坐标", exact=True)
        x.focus()
        with self.edit():
            p.keyboard.down("ArrowUp")
            p.keyboard.press("Tab")
            p.keyboard.up("ArrowUp")
        self.assertEqual(self.inspect(item)["rect"][0], 21)
        x.fill("388")
        p.keyboard.press("Control+s")
        p.locator("#save-name").fill("坐标保存")
        p.locator("#confirm").click()
        self.wait_state(dirty=False, name="坐标保存")
        saved = decode((self.editor.projects / "坐标保存.sub").read_bytes())
        self.assertEqual(saved.find(f"./Item[@ID='{item}']").get("rect").split(",")[0], "388")

    def test_door_gap_alignment_and_coordinate_edits(self):
        self.call("new", kind="Player", name="舱门", discard=True)
        door, gap, box = self.add_entities(
            dict(op="add", identifier="doorwbuttons", x=0, y=128),
            dict(op="add", identifier="junctionbox", x=304, y=88),
        )
        p = self.page
        self.call("focus", ids=[door, gap, box], mode="rooms")
        with self.edit():
            p.locator('[data-action="align-right"]').click()
        d = self.inspect(door)["rect"]
        b = self.inspect(box)["rect"]
        self.assertEqual(d[0] + d[2], b[0] + b[2])
        self.assertEqual(d, self.inspect(gap)["rect"])
        self.call("focus", ids=[gap], mode="rooms")
        x = p.get_by_label("横坐标", exact=True)
        with self.edit():
            x.fill("77")
            x.press("Enter")
        self.assertEqual([self.inspect(i)["rect"][0] for i in (door, gap)], [77, 77])
        self.call("undo")
        self.assertEqual(self.inspect(door)["rect"], d)
        self.assertEqual(self.inspect(gap)["rect"], d)

    def test_texture_source_and_preview_follow_the_last_choice(self):
        p = self.page
        self.call("focus", ids=[240], mode="design")
        p.locator('[data-action="texture"]').click()
        p.locator("#art-search").fill("junctionbox")
        donor = p.locator('[data-donor="junctionbox"]')
        donor.click()
        p.locator("#art-pic").wait_for()
        p.locator("#art-search").fill("junction")
        self.assertTrue(donor.evaluate("el=>el.classList.contains('active')"))
        image = BytesIO()
        Image.new("RGBA", (61, 18), (40, 170, 205, 255)).save(image, "PNG")
        file = dict(name="外观.png", mimeType="image/png", buffer=image.getvalue())
        source = p.locator("#art-file")
        source.set_input_files(file)
        p.locator("#art-image").wait_for()
        self.assertEqual(p.locator("#art-info").text_content(), "61 × 18 px")
        self.assertFalse(p.locator("[data-donor].active").count())
        source.set_input_files(dict(file, buffer=b"invalid"))
        p.locator("#art-info").filter(has_text="无法读取").wait_for()
        self.assertTrue(p.locator("#apply-image").is_disabled())
        self.assertFalse(p.locator("#art-image").is_visible())
        self.assertTrue(p.locator("#art-drop span").is_visible())
        donor.click()
        p.locator("#art-pic").wait_for()
        source.set_input_files(file)
        p.locator("#art-image").wait_for()
        p.locator('[data-use="skin"]').click()
        with self.edit():
            p.locator("#apply-image").click()
        self.assertTrue(self.inspect(240)["identifier"].startswith("ss_"))
        self.call("undo")
        self.assertEqual(self.inspect(240)["identifier"], "junctionbox")

    def add_wired_devices(self):
        return self.add_entities(
            {"op": "add", "identifier": "junctionbox", "x": -200, "y": 1100, "as": "box"},
            {"op": "add", "identifier": "pump", "x": 20, "y": 1000, "as": "pump"},
            {
                "op": "connect",
                "from": ["box", "power"],
                "to": ["pump", "power_in"],
                "nodes": [[-160, 1060], [-160, 940], [120, 940]],
            },
        )

    def test_external_change_during_wire_drag(self):
        p = self.page
        _, _, wire = self.add_wired_devices()
        self.call("focus", ids=[wire], mode="wires", rect=[-300, 1250, 600, 500])
        p.mouse.move(*self.screen([-160, 940]))
        p.mouse.down()
        p.mouse.move(*self.screen([-100, 920]), steps=4)
        result = self.call("edit", dryRun=False, operations=[dict(op="remove", ids=[wire])])
        p.evaluate("SubStudio.ready()")
        p.mouse.up()
        self.assertEqual(self.state()["selected"], [])
        self.assertEqual(self.state()["revision"], result["revision"])
        self.assertFalse(p.locator("#toast.error").is_visible())

    def test_prefab_drag_cannot_cross_documents(self):
        p = self.page
        part = p.locator('[data-prefab="junctionbox"]')
        part.hover()
        p.mouse.down()
        self.board.hover()
        p.locator("#studio.stock-drag").wait_for()
        opened = self.call("new", kind="Player", name="新蓝图", discard=True)
        self.board.hover()
        p.mouse.up()
        p.locator("#studio.stock-drag").wait_for(state="detached")
        self.assertEqual(self.call("find", q="junctionbox")["total"], 0)
        self.assertEqual(self.state()["revision"], opened["revision"])

    def test_wire_creation_and_backspace(self):
        p = self.page
        a, b = self.add_entities(
            dict(op="add", identifier="junctionbox", x=-200, y=1100),
            dict(op="add", identifier="pump", x=20, y=1000),
        )
        self.call("focus", ids=[a], mode="wires", rect=[-300, 1250, 600, 500])
        revision = self.state()["revision"]
        p.locator('[data-tool="wire"]').click()
        p.locator('[data-pin="power"]').click()
        p.mouse.click(*self.screen([-80, 960]))
        p.keyboard.press("Backspace")
        p.keyboard.press("Backspace")
        self.assertEqual(self.state()["selected"], [a])
        self.assertFalse(p.locator("#modal").is_visible())
        p.mouse.click(*self.screen([-48, 960]))
        p.keyboard.press("Control+f")
        p.locator("#obj-search").fill(f"#{b}")
        p.locator("#obj-search").press("Enter")
        p.locator('[data-pin="power_in"]').click()
        self.wait_state(revision=revision + 1)
        (wire,) = self.state()["selected"]
        info = self.inspect(wire)
        self.assertEqual([(e["id"], e["pin"]) for e in info["endpoints"]], [(a, "power"), (b, "power_in")])
        self.assertEqual(info["nodes"][1:-1], [[-48, 960]])
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(self.inspect(a)["pins"][0]["wires"], [])

    def test_use_devices_without_losing_a_wire(self):
        p = self.page
        box, pump, cabinet = self.add_entities(
            dict(op="add", identifier="junctionbox", x=-200, y=1100),
            dict(op="add", identifier="pump", x=20, y=1000),
            dict(op="add", identifier="mediumwindowedsteelcabinet", x=40, y=1230),
        )
        self.call("focus", ids=[], mode="design", rect=[-300, 1250, 600, 500])

        def use(entity, pane):
            x, y, w, h = self.inspect(entity)["rect"]
            p.mouse.move(*self.screen([x + w / 2, y - h / 2]))
            p.keyboard.press("e")
            p.locator(f'#device[data-entity="{entity}"][data-pane="{pane}"]').wait_for()
            self.assertEqual(self.state()["selected"], [entity])

        self.board.focus()
        use(cabinet, "inventory")
        p.keyboard.press("e")
        self.assertFalse(p.locator("#device").is_visible())
        p.keyboard.press("c")
        use(box, "pins")
        self.assertEqual(p.locator('#device [data-device="inventory"]').count(), 0)
        position = self.move_device(945, 182)
        p.locator('[data-pin="power"]').click()
        p.mouse.click(*self.screen([-96, 960]))
        use(cabinet, "inventory")
        self.assertEqual(tuple(p.locator("#device").bounding_box()[k] for k in ("x", "y")), position)
        self.assertEqual(self.state()["tool"], "wire")
        self.assertEqual(self.state()["layers"]["mode"], "wires")
        p.locator("#part-search").fill("steel")
        p.locator('[data-prefab="steel"]').drag_to(p.locator("#device .slot").first)
        p.locator("#stock-count").fill("3")
        with self.edit():
            p.locator("#confirm").click()
        self.assertEqual(p.locator("#device .slot b").first.inner_text(), "×3")
        p.keyboard.press("Escape")
        self.assertFalse(p.locator("#device").is_visible())
        use(pump, "pins")
        self.assertTrue(p.locator('[data-pin="toggle"]').is_disabled())
        with self.edit():
            p.locator('[data-pin="power_in"]').click()
        self.assertEqual(self.state()["selected"], [pump])
        self.assertEqual(tuple(p.locator("#device").bounding_box()[k] for k in ("x", "y")), position)
        wire = self.inspect(self.inspect(box)["pins"][0]["wires"][0])
        self.assertEqual(wire["nodes"][1:-1], [[-96, 960]])
        self.assertEqual([t["id"] for t in wire["endpoints"]], [box, pump])
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(self.inspect(box)["pins"][0]["wires"], [])
        self.assertEqual(len(self.inspect(cabinet)["contents"]), 3)

    def test_floating_box_color_bends_and_move_one_end(self):
        p = self.page
        p.set_viewport_size({"width": 1740, "height": 980})
        a, b, c = self.add_entities(
            dict(op="add", identifier="junctionbox", x=-200, y=1100),
            dict(op="add", identifier="pump", x=30, y=1000),
            dict(op="add", identifier="junctionbox", x=35, y=1170),
        )
        self.call("focus", ids=[a], mode="wires", rect=[-300, 1250, 600, 500])
        p.mouse.move(12, 38)
        self.board.focus()
        p.keyboard.press("e")
        panel = p.locator("#device")
        p.locator("#device .jack-board").wait_for()
        self.assertFalse(panel.evaluate("element => !!element.closest('#right')"))
        self.assertTrue(p.locator('#right [data-field="Scale"]').is_visible())
        self.assertEqual(panel.locator(".socket-target.output").count(), 8)
        pos = self.move_device(1136, 236)
        before = self.state()["revision"]

        def check_position():
            box = panel.bounding_box()
            self.assertEqual((box["x"], box["y"]), pos)

        def use(entity):
            x, y, w, h = self.inspect(entity)["rect"]
            p.mouse.move(*self.screen([x + w / 2, y - h / 2]))
            p.keyboard.press("e")
            self.assertEqual(self.state()["selected"], [entity])
            check_position()

        p.locator('[data-wire-key="orangewire"]').drag_to(panel.locator('[data-pin="power"] i'))
        self.assertTrue(p.locator("#hint").is_visible())
        check_position()
        p.mouse.click(*self.screen([-160, 928]))
        p.mouse.move(*self.screen([-16, 910]))
        self.assertEqual(self.state()["revision"], before)
        use(b)
        with self.edit():
            panel.locator('[data-pin="power_in"] i').click()
        link = self.inspect(a)["pins"][0]["wires"][0]
        first = self.inspect(link)
        self.assertEqual(first["identifier"], "orangewire")
        self.assertEqual(first["nodes"][1:-1], [[-160, 928]])
        check_position()
        peer = panel.locator(".cable-peer")
        self.assertIn("接线盒", peer.inner_text())
        peer.hover()
        p.mouse.down()
        p.mouse.move(*self.screen([0, 1000]), steps=10)
        p.mouse.up()
        self.assertTrue(p.locator('[data-wire-key="redwire"]').is_disabled())
        self.assertEqual(self.state()["revision"], before + 1)
        use(c)
        with self.edit():
            panel.locator('[data-pin="power"] i').click()
        moved = self.inspect(link)
        self.assertEqual(moved["nodes"][:-1], first["nodes"][:-1])
        self.assertEqual(moved["identifier"], "orangewire")
        self.assertCountEqual([end["id"] for end in moved["endpoints"]], [a, c])
        self.assertTrue(p.locator('[data-wire-key="redwire"]').is_enabled())
        check_position()
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(self.inspect(link)["endpoints"], first["endpoints"])
        self.assertEqual(self.inspect(link)["nodes"], first["nodes"])
        p.mouse.move(*self.screen([-96, 928]))
        p.mouse.wheel(0, -90)
        p.keyboard.press("w")
        check_position()

    def test_same_box_rewire_cancel_and_menu(self):
        p = self.page
        self.call("focus", ids=[240], mode="wires")
        self.board.focus()
        p.keyboard.press("e")
        panel = p.locator("#device")
        self.assertTrue(panel.locator('[data-pin="power"]').is_disabled())
        self.assertEqual(panel.locator(".cable-peer").count(), 5)

        def get(n):
            return panel.locator(f'[data-pin="signal_{n}"] i')

        with self.edit():
            get(0).drag_to(get(1))
        wire = self.inspect(240)["pins"][1]["wires"][0]
        peer = panel.locator(f'.cable-peer[data-wire="{wire}"][data-source="signal_1"]')
        peer.click(button="right")
        p.locator('[data-menu="rewire"]').click()
        self.assertTrue(p.locator("#hint").is_visible())
        rev = self.state()["revision"]
        p.keyboard.press("Escape")
        self.assertEqual(self.state()["revision"], rev)
        self.assertFalse(p.locator("#hint").is_visible())
        self.assertTrue(peer.is_visible())
        with self.edit():
            peer.drag_to(get(2))
        self.assertCountEqual([i["pin"] for i in self.inspect(wire)["endpoints"]], ["signal_0", "signal_2"])
        self.assertFalse(self.inspect(240)["pins"][2]["wires"])
        panel.locator(f'.cable-peer[data-wire="{wire}"]').first.click(button="right")
        with self.edit():
            p.locator('[data-menu="delete-wire"]').click()
        self.assertEqual(panel.locator(".cable-peer").count(), 5)
        self.assertFalse(self.inspect(240)["pins"][1]["wires"])

    def test_use_ignores_crossing_wire_and_respects_input_and_locks(self):
        p = self.page
        _, _, wire = self.add_wired_devices()
        (locker,) = self.add_entities(
            dict(op="add", identifier="divingsuitlocker", x=-140, y=980, attrs={"Layer": "Cabinets"})
        )
        self.call("focus", ids=[], mode="wires", rect=[-300, 1250, 600, 500])
        cabinet = self.inspect(locker)
        x, y, w, h = cabinet["rect"]
        point = self.screen([x + w / 2, 940])
        self.assertGreater(y, 940)
        self.assertLess(y - h, 940)
        hits = p.evaluate("point=>SubStudio.pick(...point).map(e=>e.id)", point)
        self.assertIn(wire, hits)
        self.assertIn(locker, hits)
        p.locator("#part-search").focus()
        p.mouse.move(*point)
        p.keyboard.press("e")
        self.assertEqual(p.locator("#part-search").input_value(), "e")
        self.assertFalse(p.locator("#device").is_visible())
        self.board.focus()
        p.keyboard.press("e")
        self.assertEqual(p.locator("#device").get_attribute("data-pane"), "pins")
        p.locator('#device [data-device="inventory"]').click()
        slots = sum(c["capacity"] for c in cabinet["containers"] if c["drawInventory"] and c["allowDragAndDrop"])
        self.assertGreater(slots, 0)
        self.assertEqual(p.locator(f'#device .slot[data-stow="{locker}"]').count(), slots)
        p.locator('[data-action="device-close"]').click()
        p.locator('[data-left="layers"]').click()
        p.locator('[data-lock="Cabinets"]').click()
        self.board.focus()
        p.mouse.move(*point)
        p.keyboard.press("e")
        self.assertFalse(p.locator("#device").is_visible())
        self.assertFalse(self.state()["selected"])

    def copy_selection(self):
        p = self.page
        previous = self.state()["clipboard"]
        self.board.focus()
        p.keyboard.press("Control+c")
        p.wait_for_function(
            "old=>SubStudio.state().clipboard?.token && SubStudio.state().clipboard.token!==old",
            arg=previous and previous["token"],
        )
        return self.state()["clipboard"]

    def test_module_menu_across_blueprints(self):
        p = self.page
        self.call("new", name="接线选区", kind="Player", discard=True)
        a, b, _ = self.add_entities(
            dict(op="add", identifier="button", x=-120, y=16, **{"as": "switch"}),
            dict(op="add", identifier="relaycomponent", x=64, y=16, **{"as": "relay"}),
            {"op": "connect", "from": ["switch", "signal_out"], "to": ["relay", "toggle"]},
        )
        self.call("copy", ids=[a])
        clipboard = self.state()["clipboard"]
        self.call("focus", ids=[a, b], rect=[-240, 160, 480, 320], mode="design")
        p.evaluate("SubStudio.ready()")
        x, y, w, h = self.inspect(b)["rect"]
        p.mouse.click(*self.screen([x + w / 2, y - h / 2]), button="right")
        p.locator("[data-menu=save-module]").click()
        p.locator("#module-name").fill("继电开关")
        p.locator("#confirm").click()
        p.locator("#modal").wait_for(state="hidden")
        self.call("new", name="目标艇", kind="Player", discard=True)
        self.call("focus", ids=[], rect=[-512, 320, 1024, 640], mode="design")
        p.evaluate("SubStudio.ready()")
        p.mouse.click(*self.screen([128, 64]), button="right")
        p.locator("[data-menu=insert-module]").click()
        p.locator(".module-preview img").wait_for()
        stage = p.locator(".module-preview .lib-stage")
        width = stage.bounding_box()["width"]
        stage.click()
        self.assertGreater(stage.bounding_box()["width"], width)
        stage.click()
        with self.edit():
            p.locator("#confirm").click()
        first, last = self.state()["selected"]
        self.assertEqual(self.state()["clipboard"], clipboard)
        one, two = self.inspect(first), self.inspect(last)
        self.assertTrue(any(pin["wires"] for pin in one["pins"]))
        for axis, goal in enumerate((128, 64)):
            edges = [e["rect"][axis] for e in (one, two)]
            edges.extend(e["rect"][axis] + (1 if axis == 0 else -1) * e["rect"][axis + 2] for e in (one, two))
            self.assertAlmostEqual((min(edges) + max(edges)) / 2, goal, delta=1)
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertFalse(self.call("scene")["entities"])
        p.locator("[data-action=modules]").click()
        p.locator("#remove-module").click()
        p.locator("#confirm").click()
        p.locator(".module-library .empty").wait_for()
        self.assertEqual(self.call("module_list")["items"], [])

    def test_copy_paste_across_submarines(self):
        p = self.page
        box, pump, wire = self.add_wired_devices()
        self.add_entities(
            dict(op="set", id=pump, component="Pump", attrs={"MaxFlow": 782}),
            dict(op="set", id=box, attrs={"Rotation": 37, "Layer": "应急排水", "SpriteDepth": 0.27}),
        )
        self.call("focus", ids=[box, pump], mode="wires", rect=[-300, 1250, 600, 500])
        originals = [self.inspect(i) for i in (box, pump, wire)]
        stamp = self.state()["revision"]
        clip = self.copy_selection()
        self.assertEqual((clip["wires"], clip["total"], clip["count"]), (1, 3, 2))
        self.assertEqual(self.state()["revision"], stamp)
        self.add_entities(dict(op="remove", ids=[box, pump], cascade=True))
        target = next(
            s
            for s in self.call("library", source="vanilla", q="Azimuth")["items"]
            if s["file"] == "Azimuth.sub"
        )
        self.call("open", key=target["key"], discard=True)
        self.call("focus", ids=[], mode="design", rect=[-400, 1500, 800, 550])
        self.assertEqual(self.state()["clipboard"], clip)
        self.board.focus()
        for x, y in ((144, 1200), (-240, 1376)):
            p.mouse.move(*self.screen([x, y]))
            with self.edit():
                p.keyboard.press("Control+v")
            ids = self.state()["selected"]
            self.assertEqual(len(ids), 2)
            copies = [self.inspect(i) for i in ids]
            self.assertEqual(copies[0]["attrs"]["Layer"], "应急排水")
            self.assertEqual(copies[0]["attrs"]["Rotation"], "37")
            self.assertEqual(copies[0]["attrs"]["SpriteDepth"], originals[0]["attrs"]["SpriteDepth"])
            self.assertEqual(copies[1]["components"], originals[1]["components"])
            x0, y0, w0, h0 = copies[0]["rect"]
            x1, y1, w1, h1 = copies[1]["rect"]
            self.assertAlmostEqual((min(x0, x1) + max(x0 + w0, x1 + w1)) / 2, x, delta=0.5)
            self.assertAlmostEqual((max(y0, y1) + min(y0 - h0, y1 - h1)) / 2, y, delta=0.5)
            dx, dy = x0 - originals[0]["rect"][0], y0 - originals[0]["rect"][1]
            new_wire = self.inspect(copies[0]["pins"][0]["wires"][0])
            self.assertEqual(new_wire["nodes"], [[a + dx, b + dy] for a, b in originals[2]["nodes"]])
            self.assertCountEqual([t["id"] for t in new_wire["endpoints"]], ids)
        self.assertEqual(self.state()["clipboard"], clip)
        with self.edit():
            p.keyboard.press("Control+Shift+v")
        restored = self.state()["selected"]
        self.assertEqual([self.inspect(i)["rect"] for i in restored], [o["rect"] for o in originals[:2]])
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertTrue(set(restored).isdisjoint(e["id"] for e in self.call("scene")["entities"]))
        with self.edit():
            p.keyboard.press("Control+y")
        self.assertEqual(self.inspect(restored[0])["attrs"]["Layer"], "应急排水")

    def test_wire_tool_marquee_and_immediate_paste(self):
        a, b, original = self.add_wired_devices()
        self.add_entities(dict(op="add", identifier="mediumwindowedsteelcabinet", x=-110, y=1110))
        self.call("focus", ids=[], mode="design", rect=[-400, 1280, 850, 590])
        p = self.page
        self.board.focus()
        p.keyboard.press("c")
        self.marquee([-246, 1150], [260, 865], [a, b], "Control")
        p.mouse.move(*self.screen([128, 800]))
        with self.edit():
            p.keyboard.press("Control+c")
            p.keyboard.press("Control+v")
        pasted = self.state()["selected"]
        self.assertEqual(len(pasted), 2)
        self.assertTrue(set(pasted).isdisjoint([a, b, original]))
        wires = {n for item in pasted for pin in self.inspect(item)["pins"] for n in pin["wires"]}
        self.assertEqual(len(wires), 1)
        self.assertCountEqual([end["id"] for end in self.inspect(wires.pop())["endpoints"]], pasted)
        with self.edit():
            p.keyboard.press("Control+d")
        self.assertEqual(len(self.state()["selected"]), 2)
        self.assertEqual(self.state()["clipboard"]["total"], 3)

    def test_copy_drag_priority_and_expiry(self):
        self.call("new", kind="Player", name="副本", discard=True)
        original, cover = self.add_entities(
            dict(op="add", identifier="junctionbox", x=0, y=100, attrs={"SpriteDepth": 0.9}),
            dict(op="add", identifier="junctionbox", x=16, y=84, attrs={"SpriteDepth": 0.1}),
        )
        self.call("focus", ids=[original], mode="design", rect=[-240, 280, 660, 510])
        p = self.page
        self.board.focus()
        before = [self.inspect(i)["rect"] for i in (original, cover)]
        ox, oy, ow, oh = before[0]
        p.mouse.click(*self.screen([ox + ow / 2, oy - oh / 2]), button="right")
        with self.edit():
            p.locator('#popup [data-menu="duplicate"]').click()
        (copy,) = self.state()["selected"]
        self.assertNotIn(copy, (original, cover))
        x, y, w, h = self.inspect(copy)["rect"]
        start = [x + w / 2, y - h / 2]
        hits = p.evaluate("point => SubStudio.pick(...point)", self.screen(start))
        self.assertEqual(hits[0]["id"], cover)
        with self.edit():
            self.drag(start, [start[0] + 96, start[1]])
        self.assertEqual(self.state()["selected"], [copy])
        self.assertGreater(self.inspect(copy)["rect"][0], x + 60)
        self.assertEqual([self.inspect(i)["rect"] for i in (original, cover)], before)
        with self.edit():
            p.keyboard.press("Control+z")
        self.call("focus", ids=[original], mode="design", rect=[-240, 280, 660, 510])
        self.board.focus()
        with self.edit():
            p.keyboard.press("Control+d")
        (later,) = self.state()["selected"]
        p.wait_for_timeout(5100)
        with self.edit():
            self.drag(start, [start[0] + 96, start[1]])
        self.assertEqual(self.state()["selected"], [cover])
        self.assertEqual(self.inspect(later)["rect"], [x, y, w, h])

    def test_pasted_group_drags_from_gap_over_another_item(self):
        self.call("new", kind="Player", name="整组复制", discard=True)
        a, b, middle = self.add_entities(
            *(dict(op="add", identifier="junctionbox", x=x, y=100) for x in (-128, 128, 0))
        )
        self.call("focus", ids=[a, b], mode="design", rect=[-270, 260, 640, 480])
        before = [self.inspect(i)["rect"] for i in (a, b, middle)]
        self.copy_selection()
        with self.edit():
            self.page.keyboard.press("Control+Shift+v")
        group = self.state()["selected"]
        self.assertEqual(len(group), 2)
        x, y, w, h = before[-1]
        with self.edit():
            self.drag([x + w / 2, y - h / 2], [x + w / 2, y - h / 2 - 96], "Alt")
        self.assertEqual(self.state()["selected"], group)
        self.assertEqual([self.inspect(i)["rect"] for i in (a, b, middle)], before)
        for item in group:
            self.assertAlmostEqual(self.inspect(item)["rect"][1], y - 96, delta=1)

    def test_copy_and_paste_uses_original_attributes_and_latest_pointer(self):
        p = self.page
        (box,) = self.add_entities(
            dict(op="add", identifier="junctionbox", x=120, y=1020, attrs={"Rotation": 15})
        )
        self.call("focus", ids=[box], mode="design", rect=[-360, 1320, 720, 540])
        self.copy_selection()
        self.add_entities(dict(op="set", id=box, attrs={"Rotation": 96}))
        p.mouse.move(*self.screen([-77, 1127]))
        p.keyboard.press("b")
        with self.edit():
            p.keyboard.press("Control+v")
        item = self.inspect(self.state()["selected"][0])
        self.assertEqual(item["attrs"]["Rotation"], "15")
        x, y, w, h = item["rect"]
        self.assertAlmostEqual(x + w / 2, -77, delta=1)
        self.assertAlmostEqual(y - h / 2, 1127, delta=1)
        self.assertEqual(self.inspect(box)["attrs"]["Rotation"], "96")
        p.reload(wait_until="domcontentloaded")
        self.wait_for_workspace(p)
        self.assertTrue(self.state()["clipboard"])
        p.locator("#part-search").fill("扳手")
        before = self.state()["revision"]
        p.keyboard.press("Control+a")
        p.keyboard.press("Control+c")
        p.keyboard.press("Control+v")
        self.assertEqual(self.state()["revision"], before)
        self.assertEqual(self.state()["clipboard"]["count"], 1)

    def test_paste_in_second_window_before_status_poll(self):
        a, b = self.add_entities(
            dict(op="add", identifier="junctionbox", x=20, y=900),
            dict(op="add", identifier="pump", x=140, y=900),
        )
        self.call("focus", ids=[a], mode="design")
        self.copy_selection()
        peer = self.window()
        self.call("focus", ids=[b], mode="design")
        self.copy_selection()
        peer.locator("#board").focus()
        peer.locator("#board").hover()
        revision = self.state()["revision"]
        peer.keyboard.press("Control+v")
        self.wait_state(peer, revision=revision + 1)
        (pasted,) = self.state(peer)["selected"]
        self.assertEqual(self.inspect(pasted)["identifier"], "pump")

    def test_context_menu_selection_and_paste_at_cursor(self):
        p = self.page
        a, b = self.add_entities(
            dict(op="add", identifier="junctionbox", x=-200, y=1100),
            dict(op="add", identifier="junctionbox", x=35, y=1100),
        )
        self.call("focus", ids=[], mode="design", rect=[-300, 1250, 600, 500])

        def right_click(entity):
            x, y, w, h = self.inspect(entity)["rect"]
            p.mouse.click(*self.screen([x + w / 2, y - h / 2]), button="right")
            p.locator("#popup.context").wait_for()

        def choose(key):
            p.locator(f'#popup [data-menu="{key}"]').click()

        right_click(a)
        self.assertEqual(self.state()["selected"], [a])
        choose("device-pins")
        self.assertTrue(p.locator('#device [data-pin="power"]').is_visible())
        p.keyboard.press("e")
        right_click(b)
        choose("copy-selection")
        p.mouse.click(*self.screen([176, 928]), button="right")
        with self.edit():
            choose("paste-here")
        (new,) = self.state()["selected"]
        x, y, w, h = self.inspect(new)["rect"]
        self.assertAlmostEqual(x + w / 2, 176, delta=0.51)
        self.assertAlmostEqual(y - h / 2, 928, delta=0.51)
        right_click(new)
        choose("select-same")
        selection = self.state()["selected"]
        self.assertTrue({a, b, new}.issubset(selection))
        right_click(b)
        self.assertEqual(self.state()["selected"], selection)
        self.assertTrue(p.locator('#popup [data-menu="batch"]').is_visible())
        self.assertFalse(p.locator('#popup [data-menu="flipX"]').is_visible())
        p.keyboard.press("Escape")
        self.assertEqual(self.state()["selected"], selection)
        self.assertFalse(p.locator("#popup").is_visible())
        p.locator('[data-prefab="junctionbox"]').click(button="right")
        choose("favorite")
        self.assertTrue(p.locator('[data-prefab="junctionbox"] .fav.on').is_visible())
        p.locator('[data-prefab="junctionbox"]').click(button="right")
        choose("place")
        self.assertEqual(self.state()["tool"], "place")
        self.board.click(button="right")
        self.assertEqual(self.state()["tool"], "select")
        self.assertFalse(p.locator("#popup").is_visible())
        p.locator('[data-left="objects"]').click()
        p.locator("#obj-search").fill(f"#{a}")
        p.locator(f'#left [data-select="{a}"]').click(button="right")
        self.assertEqual(self.state()["selected"], [a])
        choose("device-pins")
        self.assertEqual(p.locator("#device").get_attribute("data-entity"), str(a))

    def test_wire_context_and_node_editing(self):
        p = self.page
        a, _, wire = self.add_wired_devices()
        self.call("focus", ids=[wire], mode="wires", rect=[-300, 1250, 600, 500])
        before = self.inspect(wire)["nodes"]
        middle = [-80, 940]
        p.mouse.click(*self.screen(middle), button="right")
        with self.edit():
            p.locator('[data-menu="insert-node"]').click()
        nodes = self.inspect(wire)["nodes"]
        self.assertEqual(len(nodes), len(before) + 1)
        self.assertAlmostEqual(nodes[2][0], middle[0], delta=1)
        self.assertEqual(nodes[2][1], middle[1])
        p.mouse.click(*self.screen(nodes[2]), button="right")
        with self.edit():
            p.locator('[data-menu="remove-node"]').click()
        self.assertEqual(self.inspect(wire)["nodes"], before)
        p.keyboard.down("Control")
        with self.edit():
            p.mouse.click(*self.screen(middle))
        p.keyboard.up("Control")
        self.assertEqual(self.inspect(wire)["nodes"], nodes)
        p.mouse.click(*self.screen(nodes[0]), button="right")
        self.assertFalse(p.locator('[data-menu="remove-node"]').is_visible())
        p.keyboard.press("Escape")
        self.call("focus", ids=[a], mode="wires")
        self.board.focus()
        p.mouse.move(*self.screen(nodes[0]))
        p.keyboard.press("e")
        power = p.locator('#device [data-pin="power"]')
        self.assertTrue(power.is_visible())
        row = p.locator(f'#device .cable-peer[data-wire="{wire}"]')
        self.assertTrue(row.is_visible())
        self.assertIn("水泵", row.inner_text())
        row.click(button="right")
        p.locator('[data-menu="locate-wire"]').click()
        self.assertEqual(self.state()["selected"], [wire])

    def test_slot_context_and_wire_cancel(self):
        p = self.page
        (box, cabinet) = self.add_entities(
            dict(op="add", identifier="junctionbox", x=-200, y=1100),
            dict(op="add", identifier="mediumwindowedsteelcabinet", x=20, y=1000),
        )
        self.call("focus", ids=[box], mode="wires")
        p.locator('[data-pin="power"]').click()
        self.assertTrue(p.locator("#hint").is_visible())
        self.board.click(button="right")
        self.assertFalse(p.locator("#popup").is_visible())
        self.assertFalse(p.locator("#hint").is_visible())
        self.assertEqual(self.state()["tool"], "wire")
        self.call("focus", ids=[cabinet], mode="wires")
        self.board.focus()
        p.mouse.move(20, 30)
        p.keyboard.press("e")
        p.locator("#device .slot").last.click(button="right")
        p.locator('[data-menu="stow"]').click()
        p.locator("#stow-search").fill("steel")
        self.assertFalse(p.locator('[data-stow-id="steel"]').count())
        p.locator("#stow-search").fill("toolbox")
        self.assertTrue(p.locator('[data-stow-id="toolbox"]').is_visible())
        with self.edit():
            p.locator('[data-stow-id="toolbox"]').click()
        self.assertEqual(p.locator("#device .slot").last.locator("b").inner_text(), "×1")
        with self.edit():
            p.keyboard.press("Control+z")
        cell = p.locator('#device .slot[data-slot="19"]')
        cell.click(button="right")
        p.locator('[data-menu="stow"]').click()
        p.locator("#stow-search").fill("steel")
        p.locator('[data-stow-id="steel"]').click()
        with self.edit():
            p.locator("#stock-count").press("Enter")
        cell.click(button="right")
        bounds = p.locator("#popup").bounding_box()
        self.assertLessEqual(bounds["x"] + bounds["width"], 1440)
        self.assertLessEqual(bounds["y"] + bounds["height"], 900)
        p.locator('[data-menu="restock"]').click()
        p.locator("#stock-count").fill("2")
        with self.edit():
            p.locator("#confirm").click()
        self.assertEqual(cell.locator("b").inner_text(), "×3")
        cell.click(button="right")
        with self.edit():
            p.locator('[data-menu="delete-one"]').click()
        self.assertEqual(cell.locator("b").inner_text(), "×2")
        cell.click(button="right")
        with self.edit():
            p.locator('[data-menu="take-one"]').click()
        self.assertEqual(len(self.inspect(cabinet)["contents"]), 1)
        self.assertEqual(self.inspect(self.state()["selected"][0])["identifier"], "steel")

    def test_layer_menu_and_stock_from_parts(self):
        p = self.page
        (cabinet,) = self.add_entities(
            dict(op="add", identifier="mediumwindowedsteelcabinet", x=-180, y=1140, attrs={"Layer": "Stock"})
        )
        self.call("focus", ids=[], mode="wires", rect=[-300, 1250, 600, 500])
        p.locator('[data-left="layers"]').click()
        lock = p.locator('[data-lock="Stock"]')
        lock.click(button="right")
        p.locator('[data-menu="select-layer"]').click()
        self.assertEqual(self.state()["selected"], [cabinet])
        lock.click(button="right")
        p.locator('[data-menu="lock-layer"]').click()
        self.assertEqual(self.state()["selected"], [])
        self.assertEqual(lock.get_attribute("aria-pressed"), "true")
        lock.click()
        p.locator('[data-left="parts"]').click()
        x, y, w, h = self.inspect(cabinet)["rect"]
        p.locator('[data-tool="wire"]').click()
        p.mouse.click(*self.screen([x + w / 2, y - h / 2]))
        p.locator("#device .inventory").wait_for()
        for item, expected in (("toolbox", 21), ("steel", 1)):
            p.locator("#part-search").fill(item)
            p.locator(f'[data-prefab="{item}"]').click(button="right")
            store = p.locator('[data-menu="store-here"]')
            self.assertIn(f"槽位 {expected}", store.inner_text())
            with self.edit():
                store.click()
                if item == "steel":
                    p.locator("#stock-max").click()
                    p.locator("#confirm").click()
            self.assertEqual(self.state()["selected"], [cabinet])
        inventory = self.inspect(cabinet)["containers"][0]["slots"]
        self.assertEqual(self.inspect(inventory[20][0])["identifier"], "toolbox")
        self.assertEqual(len(inventory[0]), 32)

    def test_wiring_inspection_and_selection(self):
        p = self.page
        a, b, wire = self.add_wired_devices()
        self.call("focus", ids=[], mode="wires", rect=[-300, 1250, 600, 500])
        revision = self.state()["revision"]
        self.drag([-100, 1050], [-10, 990], "Alt")
        self.assertEqual(self.state()["selected"], [])
        self.drag([-100, 965], [-10, 920], "Alt")
        self.assertEqual(self.state()["selected"], [wire])
        p.locator('[data-left="layers"]').click()
        p.locator('[data-lock="@Wire"]').click()
        self.assertEqual(self.state()["selected"], [])
        self.drag([-100, 965], [-10, 920], "Alt")
        self.assertEqual(self.state()["selected"], [])
        p.keyboard.press("Control+f")
        p.locator("#obj-search").fill(f"#{b}")
        p.locator("#obj-search").press("Enter")
        self.assertEqual(self.state()["selected"], [b])
        port = p.locator(".port").filter(has=p.locator('[data-pin="power_in"]'))
        self.assertIn(f"#{a}", port.inner_text())
        self.assertIn("接线盒", port.inner_text())
        self.assertIn("power", port.inner_text())
        port.locator(f'[data-select="{a}"]').click()
        self.assertEqual(self.state()["selected"], [a])
        self.assertEqual(self.state()["revision"], revision)

    def test_navigation_restores_full_detail(self):
        p = self.page
        p.evaluate("SubStudio.ready()")
        start = self.state()
        box = self.board.bounding_box()
        x = box["x"] + box["width"] * 0.5
        y = box["y"] + box["height"] * 0.5
        p.mouse.move(x, y)
        p.mouse.down(button="middle")
        p.mouse.move(x + 96, y - 40, steps=5)
        p.mouse.up(button="middle")
        p.mouse.wheel(0, -240)
        p.wait_for_function("z => SubStudio.state().zoom > z", arg=start["zoom"])
        p.mouse.move(2, 2)
        p.wait_for_timeout(320)
        after = self.state()
        self.assertNotEqual(after["rect"], start["rect"])
        self.assertEqual(after["revision"], start["revision"])
        self.assertTrue(self.board.evaluate("""async canvas => {
            const settled = canvas.toDataURL()
            await SubStudio.ready()
            return settled === canvas.toDataURL()
        }"""))

    def test_navigation_theme_and_shortcuts(self):
        p = self.page
        initial = self.state()
        self.assertEqual(initial["layers"]["mode"], "design")
        self.assertEqual(p.locator('[data-action="agent"],[data-action="console"]').count(), 0)
        p.locator('[data-action="modes"]').click()
        self.assertEqual(p.locator('#popup [data-menu="mode-agent"]').count(), 0)
        p.keyboard.press("Escape")

        def artwork():
            result = p.evaluate("SubStudio.ready()")
            self.assertEqual(result["missing"], [])
            return self.board.evaluate("canvas => canvas.toDataURL()")

        original = artwork()
        p.locator("#theme-toggle").click()
        p.locator('html[data-theme="dark"]').wait_for()
        self.assertTrue(original == artwork(), "切换界面主题改变了画布像素")
        self.assertEqual(self.board.evaluate("canvas => getComputedStyle(canvas).filter"), "none")

        toggle = p.locator("footer [data-pan-switch]")
        self.assertEqual(toggle.get_attribute("aria-pressed"), "true")
        self.board.focus()
        for key, axis, sign in (("w", 1, 1), ("d", 0, 1), ("s", 1, -1), ("a", 0, -1)):
            before = self.state()["rect"]
            p.keyboard.press(key)
            after = self.state()["rect"]
            self.assertGreater(sign * (after[axis] - before[axis]), 0)
            self.assertEqual(after[1 - axis], before[1 - axis])
        p.keyboard.down("w")
        p.keyboard.down("d")
        deadline = time.monotonic() + 5
        while True:
            held = self.state()
            if all((held["rect"][i] - after[i]) * held["zoom"] > 8 for i in (0, 1)):
                break
            if time.monotonic() > deadline:
                self.fail("同时按住 W 和 D 时视野没有持续向右上方移动。")
            p.wait_for_timeout(30)
        p.keyboard.up("d")
        p.keyboard.up("w")
        held = self.state()
        p.locator("#part-search").focus()
        p.keyboard.type("wasd")
        self.assertEqual(p.locator("#part-search").input_value(), "wasd")
        self.assertEqual(self.state()["rect"], held["rect"])

        self.board.focus()
        p.keyboard.press("F1")
        modal = p.locator("dialog[open]")
        self.assertNotIn("Agent", modal.inner_text())
        p.keyboard.press("d")
        self.assertEqual(self.state()["rect"], held["rect"])
        modal.locator("[data-pan-switch]").click()
        p.keyboard.press("Escape")
        p.reload(wait_until="domcontentloaded")
        p.locator("#loading.playing:not(.preparing)").wait_for(timeout=15000)
        self.assertEqual(p.locator("html").get_attribute("data-theme"), "dark")
        p.keyboard.press("Escape")
        self.wait_for_workspace(p)
        self.assertEqual(toggle.get_attribute("aria-pressed"), "false")
        p.keyboard.press("a")
        p.keyboard.press("Control+Enter")
        self.assertFalse(modal.count())
        self.assertEqual(self.state()["layers"]["mode"], "design")
        p.keyboard.press("w")
        self.assertEqual(self.state()["tool"], "WayPoint")
        toggle.click()
        self.board.focus()
        p.keyboard.press("?")
        modal.wait_for()
        self.assertEqual(modal.locator("[data-pan-switch]").get_attribute("aria-pressed"), "true")
        self.assertEqual(self.state()["revision"], initial["revision"])

    def test_temporary_notes_do_not_capture_gestures_or_export(self):
        p = self.page
        self.call("focus", ids=[274], mode="design")
        before = self.state()
        options = dict(mode="clean", ids=[274], width=480, height=320)
        png = self.call("snapshot", **options)["png"]
        self.call("annotate", items=[dict(id=274, pin="power_in", label="<水泵>", to=dict(id=328, pin="power"))])
        label = p.locator("#agent-notes span")
        self.assertIn("<水泵>", label.inner_text())
        path = p.locator("#agent-notes path.suggestion")
        for end, device, pin in ((0, 274, "power_in"), (1, 328, "power")):
            item = self.inspect(device)
            anchor = item.get("wireAnchors", {}).get(pin, item["wireAnchor"])
            point = path.evaluate("""(el, end) => {
                const p = el.getPointAtLength(end * el.getTotalLength())
                const bounds = el.ownerSVGElement.getBoundingClientRect()
                return [p.x + bounds.left, p.y + bounds.top]
            }""", end)
            self.assertLess(math.dist(point, self.screen(anchor)), 1)
        self.assertEqual(self.call("snapshot", **options)["png"], png)
        x, y = self.screen([1159, -344])
        p.mouse.move(x, y)
        p.mouse.down()
        p.mouse.move(x + 64, y)
        p.keyboard.press("Escape")
        p.mouse.up()
        self.assertTrue(label.is_visible())
        self.assertEqual(self.state()["revision"], before["revision"])
        p.locator('[data-left="layers"]').click()
        p.locator('[data-eye="@Item"]').click()
        label.wait_for(state="hidden")
        p.locator('[data-eye="@Item"]').click()
        label.wait_for()
        self.board.focus()
        p.keyboard.press("Escape")
        label.wait_for(state="hidden")
        self.assertFalse(self.call("history")["items"])

    def test_shared_review_hides_rejects_and_commits_exactly_once(self):
        p = self.page
        p.locator("#theme-toggle").click()
        self.board.focus()
        p.keyboard.press("Tab")
        self.call("focus", ids=[274], mode="design")
        p.wait_for_function("async () => (await SubStudio.call('selection')).state === 'ready'")
        token = self.call("selection")["selectionToken"]
        op = dict(op="set", id=274, component="Pump", attrs={"MaxFlow": 720})
        before = self.state()["revision"]
        button = p.locator("#agent-proposal")
        panel = p.locator("#agent-review")
        for action in ("reject", "apply"):
            review = self.call("propose", by="MCP", operations=[op], label="调整水泵", selectionToken=token)
            self.assertFalse(p.locator("footer").is_visible())
            button.click()
            panel.locator("summary").click()
            self.assertIn("600 → 720", panel.inner_text())
            self.assertIn("最大流量", panel.inner_text())
            panel.locator("[data-locate-change]").click()
            self.assertEqual(self.call("selection")["selectionToken"], token)
            p.keyboard.press("Escape")
            panel.wait_for(state="hidden")
            self.assertEqual(self.call("proposal_status", id=review["id"])["state"], "pending")
            self.assertEqual(self.state()["revision"], before)
            button.click()
            panel.locator(f"[data-decision={action}]").click()
            panel.wait_for(state="hidden")
            self.assertEqual(
                self.call("proposal_status", id=review["id"])["state"], "applied" if action == "apply" else "rejected"
            )
        self.wait_state(revision=before + 1)
        rows = self.call("history", details=True)["items"]
        self.assertEqual([(r["by"], r["approvedBy"]) for r in rows], [("MCP", "界面")])
        self.board.focus()
        p.keyboard.press("Control+z")
        self.wait_state(revision=before + 2)
        self.assertEqual(self.editor.studio.scene.elements[274].find("Pump").get("MaxFlow"), "600")

    def test_expand_agent_change_and_locate(self):
        p = self.page
        op = dict(op="set", id=274, component="Pump", attrs={"MaxFlow": 720})
        self.call("edit", by="MCP", operations=[op], dryRun=False)
        p.locator('[data-right="history"]').click()
        self.assertFalse(p.locator("#history-source").is_visible())
        self.call("edit", operations=[dict(op="move", id=240, dx=1, dy=0)], dryRun=False)
        p.locator("#history-source").select_option("界面")
        self.assertEqual(p.locator(".log-entry:visible").count(), 1)
        self.assertIn("手动编辑", p.locator(".log-entry:visible").inner_text())
        p.locator("#history-source").select_option("MCP")
        p.locator(".log-entry:visible summary").click()
        self.assertIn("600 → 720", p.locator(".change-details").inner_text())
        p.locator("[data-locate-change]").click()
        self.assertEqual(self.state()["selected"], [274])
        self.assertTrue(p.locator(".change-details").is_visible())

        self.call("new", name="另一艘艇", kind="Player", discard=True)
        self.add_entities(dict(op="add", identifier="junctionbox", x=20, y=880))
        p.locator('[data-right="history"]').click()
        self.assertTrue(p.locator(".log-entry").is_visible())
        self.assertFalse(p.locator("#history-source").is_visible())

    def test_share_selection_without_retargeting(self):
        p = self.page

        def choose(page, n):
            page.keyboard.press("Control+f")
            page.locator("#obj-search").fill(f"#{n}")
            page.locator("#obj-search").press("Enter")

        def reported(state, ids):
            p.wait_for_function("""async ([state, ids]) => {
                const r = await SubStudio.call('selection')
                return r.state === state && String(r.ids) === String(ids)
            }""", arg=[state, ids], polling=80)

        choose(p, 274)
        choose(p, 240)
        reported("ready", [240])
        with p.expect_response(lambda r: r.request.method == "POST" and r.request.post_data_json["action"] == "copy"):
            p.keyboard.press("Control+c")
            choose(p, 274)
        reported("ready", [274])
        p.locator('#left [data-select="274"]').click(button="right")
        p.locator('[data-menu="pin-selection"]').click()
        p.locator("#agent-pin").wait_for()
        pinned = self.call("selection", details=True)
        self.assertTrue(pinned["pinned"])
        self.assertTrue(pinned["items"][0]["connections"])
        choose(p, 240)
        other = self.window()
        choose(other, 274)
        self.assertEqual(self.call("selection")["selectionToken"], pinned["selectionToken"])
        self.board.focus()
        p.keyboard.press("Tab")
        p.locator("#agent-pin").click()
        p.keyboard.press("Tab")
        reported("ambiguous", [])
        other.close()
        reported("ready", [240])
        self.assertNotEqual(self.call("selection")["selectionToken"], pinned["selectionToken"])
        self.board.focus()
        p.keyboard.press("Control+a")
        p.wait_for_function("async () => (await SubStudio.call('selection')).count > 20", polling=100)
        report = self.call("selection", limit=2)
        self.assertEqual(report["ids"], self.state()["selected"])
        self.assertEqual(report["omitted"], report["count"] - 2)

    def test_human_and_agent_share_edits_not_view_modes(self):
        agent = self.window("?agent=1")
        entry = self.state(agent)
        self.assertEqual(entry["layers"]["mode"], "agent")
        self.assertEqual(
            agent.locator("#boot-stage, #boot-film, #boot-title, #dock-surface canvas").count(), 0
        )
        self.assertEqual(agent.evaluate("document.getAnimations().length"), 0)
        resources = agent.evaluate(
            "performance.getEntriesByType('resource').map(r => new URL(r.name).pathname)"
        )
        self.assertFalse(
            set(resources) & {"/motion.js", "/reel.js", "/dock.js", "/submersible.js", "/dugong-section.webp"}
        )
        self.assertFalse(any(path.startswith("/vendor/") for path in resources))
        report = agent.evaluate(
            "SubStudio.survey({room:'ballasttank',side:'right',system:'pumps',image:false})"
        )
        self.assertEqual([item["id"] for item in report["items"]], [274])
        chosen = next(l for l in entry["labels"] if l["id"] == 274)
        hit = agent.evaluate("point=>SubStudio.pick(...point)", chosen["click"])
        self.assertEqual(hit[0]["id"], 274)
        actual = agent.evaluate("point=>SubStudio.worldToScreen(...point)", chosen["world"])
        for a, b in zip(actual, chosen["screenPoint"]):
            self.assertAlmostEqual(a, b, delta=0.51)
        self.assertTrue(entry["viewport"]["x"] > 0)
        self.assertEqual(entry["session"], self.state()["session"])
        result = self.call(
            "edit",
            page=agent,
            dryRun=False,
            operations=[dict(op="add", kind="Structure", identifier="shella0deg", rect=[0, 800, 320, 96])],
        )
        wall = result["result"]["created"][0]
        self.wait_state(revision=result["revision"])
        self.call("focus", page=agent, ids=[wall], mode="agent")
        self.wait_state(selected=[wall])
        self.assertEqual(self.state()["layers"]["mode"], "design")
        labels = agent.evaluate("SubStudio.ready()")["labels"]
        self.assertIn(wall, [label["id"] for label in labels])

        initial = self.inspect(wall)
        attrs = initial["attrs"]
        x, y, w, h = initial["rect"]
        self.drag_handle([x + w, y - h / 2], [x + w + 48, y - h / 2])
        stretched = self.inspect(wall)
        self.assertEqual(stretched["rect"], [x, y, w + 48, h])
        self.assertEqual(stretched["attrs"]["Scale"], attrs["Scale"])

        depth = float(attrs["SpriteDepth"])
        sx, sy = map(float, attrs["TextureScale"].split(","))
        with self.edit():
            self.page.locator('[aria-label^="增加绘制深度 "]').click()
        self.assertAlmostEqual(float(self.inspect(wall)["attrs"]["SpriteDepth"]), depth + 0.1)
        self.page.get_by_text("其他属性", exact=True).click()
        with self.edit():
            self.page.locator('[aria-label^="增加贴图缩放 X "]').click(modifiers=["Alt"])
        self.wait_state(agent, revision=self.state()["revision"], selected=[wall])
        item = self.call("inspect", page=agent, id=wall)["items"][0]
        current_x, current_y = map(float, item["attrs"]["TextureScale"].split(","))
        self.assertAlmostEqual(current_x, sx + 0.01)
        self.assertEqual(current_y, sy)
        self.assertEqual(self.state(agent)["layers"]["mode"], "agent")

    def test_drag_scale_and_inventory(self):
        p = self.page

        def part(key):
            p.locator('[data-left="parts"]').click()
            p.locator("#part-search").fill(key)
            return p.locator(f'[data-prefab="{key}"]')

        with self.edit():
            part("junctionbox").drag_to(self.board)
        box = self.state()["selected"][0]
        before = self.inspect(box)
        self.assertEqual(before["identifier"], "junctionbox")
        p.locator('.inspected [data-action="focus"]').click()
        x, y, w, h = before["rect"]
        self.drag_handle([x + w, y - h], [x + 2 * w, y - 2 * h])
        scaled = self.inspect(box)
        self.assertEqual(scaled["rect"][:2], [x, y])
        self.assertAlmostEqual(scaled["rect"][2], 2 * w, delta=2)
        self.assertAlmostEqual(scaled["rect"][3], 2 * h, delta=2)
        self.assertAlmostEqual(
            float(scaled["attrs"]["Scale"]), 2 * float(before["attrs"]["Scale"]), delta=0.02
        )

        cabinets = self.call("find", q="mediumwindowedsteelcabinet", contained=False)
        cabinet = cabinets["items"][0]["id"]
        p.locator('[data-left="objects"]').click()
        p.locator("#obj-search").fill(f"#{cabinet}")
        p.locator(f'#left [data-select="{cabinet}"]').click()
        slots = self.inspect(cabinet)["containers"][0]["slots"]
        empty = [i for i, row in enumerate(slots) if not row]
        self.assertGreaterEqual(len(empty), 2)
        first, second = empty[:2]

        def slot(index):
            return p.locator(f'.slot[data-stow="{cabinet}"][data-index="0"][data-slot="{index}"]')

        with self.edit():
            part("wrench").drag_to(slot(first))
            self.assertEqual(p.locator("#stock-count").input_value(), "1")
            p.keyboard.press("Enter")
        wrench = self.inspect(cabinet)["containers"][0]["slots"][first][0]
        self.assertEqual(slot(first).locator("b").inner_text(), "×1")
        self.assertEqual(self.inspect(wrench)["identifier"], "wrench")
        self.assertEqual(self.inspect(wrench)["parent"], cabinet)
        with self.edit():
            slot(first).drag_to(slot(second))
        moved = self.inspect(cabinet)["containers"][0]["slots"]
        self.assertFalse(moved[first])
        self.assertEqual(moved[second], [wrench])
        with self.edit():
            slot(second).drag_to(self.board)
        self.assertEqual(self.inspect(cabinet)["containers"][0]["slots"], slots)
        self.assertIsNone(self.inspect(wrench).get("parent"))
        self.assertEqual(self.state()["selected"], [wrench])

    def test_stock_quantity_and_split_stack(self):
        p = self.page
        cabinet = self.call("find", q="mediumwindowedsteelcabinet", contained=False)["items"][0]["id"]
        self.call("focus", ids=[cabinet], mode="design")
        p.locator("#theme-toggle").click()
        slots = self.inspect(cabinet)["containers"][0]["slots"]
        a, b = [i for i, stack in enumerate(slots) if not stack][:2]
        first = p.locator(f'.slot[data-index="0"][data-slot="{a}"]')
        second = p.locator(f'.slot[data-index="0"][data-slot="{b}"]')
        p.locator("#part-search").fill("redpaint")
        part = p.locator('[data-prefab="redpaint"]')
        count = p.locator("#stock-count")
        start = self.state()["revision"]
        part.drag_to(first)
        self.assertEqual(count.get_attribute("max"), "8")
        for text in ("0", "9", "2.5"):
            count.fill(text)
            self.assertTrue(p.locator("#confirm").is_disabled())
            p.keyboard.press("Enter")
        self.assertEqual(self.state()["revision"], start)
        p.keyboard.press("Escape")
        p.locator("#modal").wait_for(state="hidden")
        part.drag_to(first)
        p.locator("#stock-plus").click()
        p.locator("#stock-plus").click()
        self.assertEqual(count.input_value(), "3")
        with self.edit():
            p.locator("#confirm").click()
        self.assertEqual(first.locator("b").inner_text(), "×3")
        first.click()
        p.locator("#stow-search").fill("redpaint")
        p.locator('[data-stow-id="redpaint"]').click()
        self.assertEqual(count.get_attribute("max"), "5")
        p.locator("#stock-max").click()
        self.assertEqual(count.input_value(), "5")
        self.assertTrue(p.locator("#stock-plus").is_disabled())
        with self.edit():
            p.locator("#confirm").click()
        ids = self.inspect(cabinet)["containers"][0]["slots"][a]
        self.assertEqual(len(set(ids)), 8)
        self.assertEqual(first.locator("b").inner_text(), "×8")
        part.drag_to(first)
        p.locator("#toast.error").wait_for()
        self.assertIn("已满", p.locator("#toast").inner_text())
        self.assertEqual(self.state()["revision"], start + 2)
        first.drag_to(second)
        self.assertEqual(count.get_attribute("max"), "8")
        count.fill("2")
        with self.edit():
            count.press("Enter")
        result = self.inspect(cabinet)["containers"][0]["slots"]
        self.assertEqual(result[a], ids[:-2])
        self.assertEqual(result[b], ids[-2:])
        self.assertEqual(second.locator("b").inner_text(), "×2")
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(self.inspect(cabinet)["containers"][0]["slots"][a], ids)
        with self.edit():
            p.keyboard.press("Control+z")
        self.assertEqual(first.locator("b").inner_text(), "×3")
