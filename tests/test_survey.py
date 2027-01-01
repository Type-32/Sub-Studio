import os
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from blueprint import DEFAULT_GAME, decode
from scene import Scene
from studio import Conflict, Studio
from survey import Survey

GAME = Path(os.environ.get("BAROTRAUMA_DIR", DEFAULT_GAME))


@unittest.skipUnless((GAME / "Content/Submarines/Dugong.sub").is_file(), "需要本机游戏蓝图")
class SurveyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.studio = Studio(GAME, cls.home / "Projects", cls.home / "originals")
        cls.addClassCleanup(cls.studio.pool.shutdown)

    def boat(self, name):
        root = decode((GAME / f"Content/Submarines/{name}.sub").read_bytes())
        return Scene(root, self.studio.catalog)

    def test_targeted_pump_returns_evidence_for_both_tanks_and_terminals(self):
        sc = self.boat("Dugong")
        survey = Survey(sc)
        report = survey.read(dict(room="ballasttank", system="pumps", side="right"))
        self.assertEqual(report["total"], 1)
        self.assertEqual(
            {tuple(r["ids"]): r["selected"] for r in report["roomCandidates"]}, {(389,): True, (211,): False}
        )
        pump = report["items"][0]
        self.assertEqual((pump["id"], pump["room"], pump["center"]), (274, 389, [1159, -344]))
        self.assertEqual(
            next(c["attrs"]["MaxFlow"] for c in pump["settings"] if c["component"] == "Pump"), "600"
        )
        wires = {
            (i["kind"], i["pin"], i["wire"], i["peer"]["id"], i["peer"]["pin"]) for i in pump["connections"]
        }
        self.assertEqual(
            wires,
            {
                ("power", "power_in", 594, 328, "power"),
                ("signal", "set_targetlevel", 575, 154, "velocity_y_out"),
            },
        )
        route = next(r for r in pump["powerRoutes"] if r["source"]["id"] == 267)
        self.assertEqual(route["devices"], [267, 240, 252, 328, 274])
        self.assertEqual(route["wires"], [557, 558, 569, 594])
        self.assertEqual(sc.find(dict(q="#1"))["total"], 1)
        self.assertEqual(sc.find(dict(q="ballasttank pump"))["total"], 2)
        self.assertEqual(survey.read(dict(q="does-not-exist"))["total"], 0)

    def test_distributor_relay_and_shared_terminal(self):
        for vessel, n, source, devices, wires in [
            ("Herja", 62, 193, [193, 270, 232, 62], [652, 695, 763]),
            ("Wallaby", 57, 88, [88, 520, 353, 57], [533, 529, 547]),
            ("RemoraDrone", 54, 51, [51, 55, 6, 50, 54], [73, 76, 79, 78]),
        ]:
            with self.subTest(vessel=vessel):
                scene = self.boat(vessel)
                s = Survey(scene).read(dict(ids=[n]))
                route = next(p for p in s["items"][0]["powerRoutes"] if p["source"]["id"] == source)
                self.assertEqual(route["devices"], devices)
                self.assertEqual(route["wires"], wires)
                if vessel == "Herja":
                    self.assertEqual(route["distributors"][0]["pin"], "power_out_2")
                if vessel == "Wallaby":
                    self.assertEqual(route["relays"][0]["id"], 520)
                for a, b, w in zip(devices, devices[1:], wires):
                    self.assertEqual({a, b}, {e["id"] for e in scene.endpoints[w] if e["power"]})

    def test_turrets_only_use_directly_connected_batteries(self):
        sc = self.boat("Dugong")
        routes = Survey(sc).read(dict(ids=[6]))["items"][0]["powerRoutes"]
        self.assertEqual({r["source"]["id"] for r in routes}, {152, 153})
        self.assertTrue(all(len(r["wires"]) == 1 for r in routes))

    def test_weapon_survey_preserves_turret_angles_and_pivot(self):
        sc = self.boat("Barsuk")
        rows = Survey(sc).read(dict(system="weapons", details=False, limit=100))["items"]
        by_id = {row["id"]: row for row in rows}
        for n in (4, 11, 14, 42):
            turret = by_id[n]["turret"]
            raw = sc.elements[n].find("Turret").get("RotationLimits")
            low, high = map(float, raw.split(","))
            self.assertEqual(turret["limits"], [low, high])
            self.assertAlmostEqual(turret["span"], high - low)
            self.assertAlmostEqual(turret["center"], (low + high) / 2)
            self.assertEqual(turret["pivot"], sc.inspect(n)["turret"]["pivot"])
        self.assertNotEqual(by_id[4]["center"], by_id[4]["turret"]["pivot"])
        self.assertLess(by_id[11]["turret"]["limits"][0], 0)
        self.assertEqual(by_id[42]["turret"]["span"], 0)

    def test_access_uses_gap_sides_and_weapons_include_loaders(self):
        sc = self.boat("Dugong")
        survey = Survey(sc)
        doors = survey.read(dict(room=90, system="access"))
        by_id = {r["id"]: r for r in doors["items"]}
        for n in (74, 111, 112):
            self.assertIn(90, by_id[n]["sides"])
        loaders = survey.read(dict(room=89, system="weapons"))
        self.assertTrue({143, 144, 151}.issubset({r["id"] for r in loaders["items"]}))

    def test_split_rooms_and_circuit_box(self):
        sc = self.boat("Azimuth")
        s = Survey(sc)
        room = sc.get(652)["name"]
        navigation = s.read(dict(room=room, side="right", system="navigation"))
        self.assertEqual({e["id"] for e in navigation["rooms"]}, {652, 655})
        self.assertIn(446, {e["id"] for e in navigation["items"]})
        inside = s.read(dict(room=652, system="logic", contained=True))
        self.assertEqual(inside["total"], 14)
        self.assertEqual(s.read(dict(room=652, kind="Wire", contained=True))["total"], 9)
        row = s.read(dict(q="silent_running_toggle"))["items"][0]
        self.assertEqual(row["id"], 707)
        box = row["circuit"]
        self.assertEqual(box["labels"]["signal_in1"], "silent_running_toggle")
        self.assertEqual(len(box["components"]), 14)
        self.assertIn(
            dict(local="0", wire=850, prefab="bluewire", **{"from": [847, "state_out"], "to": [849, "signal_in"]}),
            box["wires"],
        )
        self.assertEqual(sc.inspect(707)["circuit"], box)
        self.assertTrue(all(0 not in [w["from"][0], w["to"][0]] for w in box["wires"]))

    def test_contents_are_found_at_their_actual_host_and_nested_inventory(self):
        sc = self.boat("Herja")
        results = Survey(sc).read(dict(rect=sc.get(535)["rect"], contained=True))
        cell = next(i for i in results["items"] if i["id"] == 536)
        self.assertEqual(cell["hostRect"], sc.get(535)["rect"])
        self.assertEqual(cell["inside"][0]["id"], 535)
        self.assertIn(536, [e["id"] for e in sc.find(dict(rect=cell["hostRect"], contained=True))["items"]])
        sc = self.boat("R-29")
        target = Survey(sc).read(dict(ids=[519]))["items"][0]
        self.assertEqual([i["id"] for i in target["inside"]], [523, 1290])

    def test_logic_values_hidden_and_layer_info(self):
        sc = self.boat("R-29")
        devices = Survey(sc).read(dict(ids=[22, 57, 1171], system="logic"))["items"]
        self.assertEqual([i["id"] for i in devices], [22, 57, 1171])
        self.assertEqual([e["settings"][0]["attrs"]["Output"] for e in devices[:2]], ["0", "1"])
        self.assertEqual(devices[2]["settings"][0]["attrs"]["Frequency"], "0.2")
        sc = Scene(
            decode((GAME / "Content/Tutorials/CampaignStartOutpost.sub").read_bytes()), self.studio.catalog
        )
        row = Survey(sc).read(dict(ids=[5]))["items"][0]
        self.assertTrue(row["layerHiddenByDefault"])

    def test_impact_matches_collateral_removal_repair_and_dismissals(self):
        s = self.studio
        s._open(deepcopy(self.boat("Dugong").root), None, "import")

        def change(*ops, commit=False):
            return s.dispatch(dict(action="edit", session=s.session, revision=s.revision,
                                   operations=list(ops), dryRun=not commit, impact=True))["result"]["impact"]

        before = s.revision
        remove = dict(op="remove", ids=[328])
        trial = change(remove)
        self.assertEqual([x["id"] for x in trial["direct"]["items"]], [328])
        self.assertEqual({x["id"] for x in trial["collateral"]["items"] if x["kind"] == "Wire"},
                         {569, 593, 594, 595, 601})
        self.assertEqual(trial["diagnostics"]["new"]["count"], 3)
        self.assertEqual(s.revision, before)
        self.assertEqual(change(remove, commit=True), trial)
        s.dispatch(dict(action="undo", session=s.session, revision=s.revision))
        self.assertIn(594, s.scene.entities)
        change(dict(op="remove", id=594), commit=True)
        repair = {"op": "connect", "from": [328, "power"], "to": [274, "power_in"]}
        report = change(repair)["diagnostics"]
        self.assertEqual([i["ids"] for i in report["resolved"]["items"]], [[274]])
        index = next(i for i, issue in enumerate(s.scene.issues) if issue["ids"] == [274])
        s.dispatch(dict(action="mark_issue", session=s.session, revision=s.revision, index=index, unimportant=True))
        dismissed = change(repair)["diagnostics"]
        self.assertEqual(dismissed["resolved"]["count"], 0)
        self.assertEqual(dismissed["dismissedGone"]["count"], 1)
        unchanged = change(dict(op="set", id=274, component="Pump", attrs={"MaxFlow": 600}))
        self.assertTrue(unchanged["noChange"])
        self.assertEqual(unchanged["diagnostics"]["remaining"]["count"], len(s.scene.issues))
        self.assertEqual(unchanged["diagnostics"]["dismissed"]["count"], 1)
        revision = s.revision
        with self.assertRaisesRegex(ValueError, "第 2 步"):
            change(repair, {**repair, "to": [274, "set_targetlevel"]}, commit=True)
        self.assertEqual(s.revision, revision)

    def test_edit_diff_preview_noop_atomic_and_stale(self):
        s = self.studio
        s._open(deepcopy(self.boat("Dugong").root), None, "import")
        v = dict(revision=s.revision, session=s.session)
        op = dict(op="set", id=274, component="Pump", attrs={"MaxFlow": 720})
        args = dict(action="edit", operations=[op], **v)
        preview = s.dispatch(args)
        delta = [dict(id=274, path="Pump[0].MaxFlow", before="600", after="720")]
        self.assertEqual(preview["result"]["changes"], delta)
        self.assertFalse(preview["result"]["committed"])
        with self.assertRaises(ValueError):
            s.dispatch({**args, "dryRun": False, "operations": [op, dict(op="remove", id=65535)]})
        self.assertEqual(s.revision, v["revision"])
        self.assertEqual(s.scene.elements[274].find("Pump").get("MaxFlow"), "600")
        done = s.dispatch(dict(args, dryRun=False))
        self.assertEqual(done["result"]["changes"], delta)
        self.assertNotIn("overrideChanges", done["result"])
        with self.assertRaises(Conflict):
            s.dispatch(dict(args, dryRun=False))
        again = s.dispatch(dict(args, revision=s.revision, dryRun=False))
        self.assertTrue(again["result"]["noChange"])
        self.assertFalse(again["result"]["committed"])
        self.assertEqual(again["revision"], done["revision"])
        self.assertEqual(len(s.undo_list), 1)
        self.assertEqual(s.dispatch(dict(action="scene", main=True))["scope"], -1)

    def test_edited_scene_matches_full_load_after_wire_and_component_changes(self):
        s = self.studio
        s._open(self.boat("Dugong").root, None, "import")
        for op in (
            dict(op="move", ids=[274], dx=16, dy=0),
            dict(op="set", id=274, component="Pump", attrs={"MaxFlow": 720}),
            dict(op="remove", ids=[274]),
        ):
            s.dispatch(dict(action="edit", revision=s.revision, session=s.session, operations=[op], dryRun=False))
            fresh = Scene(s.root, s.catalog, marks=s.marks)
            self.assertEqual(s.scene.data(), fresh.data())
            self.assertEqual(s.scene.checks, fresh.checks)
            self.assertEqual(s.scene.inspect(328, depth=2), fresh.inspect(328, depth=2))

    def test_local_motion_delta_matches_rebuilt_scene_and_wire_geometry(self):
        s = self.studio
        s._open(self.boat("Dugong").root, None, "import")
        for op in (
            dict(op="move", id=240, dx=32, dy=0),
            dict(op="transform", ids=[240], rotation=15, scale=1.1),
            dict(op="move", id=6, dx=4000, dy=0),
            dict(op="move", id=274, dx=4000, dy=0),
        ):
            before = s.scene.data()
            reply = s.dispatch(dict(action="edit", revision=s.revision, session=s.session,
                                    operations=[op], dryRun=False, sceneDelta=True))
            full = Scene(s.root, s.catalog, marks=s.marks)
            self.assertEqual(s.scene.data(), full.data())
            self.assertEqual(s.scene.checks, full.checks)
            self.assertEqual(s.scene.endpoints, full.endpoints)
            rows = before["entities"].copy()
            for index, row in reply["entityUpdates"].items():
                rows[index] = row
            self.assertEqual(rows, full.data()["entities"])
            self.assertEqual(reply["monitorBounds"], full.data()["monitorBounds"])

    def test_wire_history_does_not_share_mutable_endpoints(self):
        s = self.studio
        root = self.boat("Dugong").root
        for link in root.findall(".//ConnectionPanel/*/link[@w='594']"):
            link.attrib.pop("i", None)
        s._open(root, None, "import")

        def call(action, **args):
            return s.dispatch(dict(action=action, session=s.session, revision=s.revision, **args))

        before = deepcopy(s.scene.data())
        ops = [
            {"op": "rewire", "id": 594, "from": [328, "power"], "to": [323, "power"]},
            dict(op="move", ids=[274], dx=16, dy=0),
        ]
        call("scene", operations=ops)
        self.assertEqual(s.scene.data(), before)
        call("edit", operations=ops, dryRun=False)
        after = deepcopy(s.scene.data())
        self.assertEqual({end["id"] for end in s.scene.get(594)["endpoints"]}, {323, 274})
        call("undo")
        self.assertEqual(s.scene.data(), before)
        call("redo")
        self.assertEqual(s.scene.data(), after)

    def test_preview_reports_implicit_changes_and_cascade(self):
        s = self.studio
        s._open(deepcopy(self.boat("Dugong").root), None, "import")
        args = dict(action="edit", revision=s.revision, session=s.session)
        moved = s.dispatch(dict(args, operations=[dict(op="move", ids=[274], dx=16, dy=0)]))["result"]
        self.assertEqual(set(moved["changed"]), {274, 575, 594})
        self.assertTrue(any(row["path"].endswith(".nodes") for row in moved["changes"]))
        removed = s.dispatch(dict(args, operations=[dict(op="remove", ids=[274])]))["result"]
        self.assertEqual({r["id"] for r in removed["removed"]}, {274, 575, 594})
        self.assertEqual({r["id"] for r in removed["changes"]}, {328, 154})
        self.assertFalse(s.undo_list)
