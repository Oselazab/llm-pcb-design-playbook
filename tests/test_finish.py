"""Tests for the finishing passes, the DRC and plane gates, the layer converter and the fab package checks."""
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "router"), str(ROOT / "tools")]

import convert_layers  # noqa: E402
import drc_gate  # noqa: E402
import fab_release  # noqa: E402
import gap_close  # noqa: E402
import geomlib  # noqa: E402
import plane_gate  # noqa: E402
import relax_routes  # noqa: E402
import rename_refs  # noqa: E402
import reroute_net  # noqa: E402
import route_audit  # noqa: E402
import stages  # noqa: E402
import stitch_ground  # noqa: E402
import stitch_planes  # noqa: E402
import via_off_pad  # noqa: E402

PRO = {"net_settings": {"classes": [{"name": "Default", "clearance": 0.15, "track_width": 0.15},
                                    {"name": "HV", "clearance": 2.0, "track_width": 0.3}],
                        "netclass_patterns": [{"pattern": "HV_*", "netclass": "HV"}]}}


def sq(x, y, h=0.3):
    return [[x - h, y - h], [x + h, y - h], [x + h, y + h], [x - h, y + h]]


def pad(ref, num, net, x, y, side="top", drill=0, h=0.3):
    return dict(ref=ref, num=num, net=net, side=side, drill=drill, at=[x, y], poly=sq(x, y, h))


def track(net, a, b, w=0.15, layer="F.Cu"):
    return dict(net=net, layer=layer, pts=[list(a), list(b)], w=w, arc=False)


def chain(net, *pts, **kw):
    return [track(net, a, b, **kw) for a, b in zip(pts, pts[1:])]


def geom(**kw):
    return {**dict(pads=[], tracks=[], vias=[], fills=[], keepouts=[], parts=[], pad_clr_overrides=[]), **kw}


def plane(net="GND", layer="In1.Cu", x0=0, y0=0, x1=100, y1=100):
    ring = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    return dict(net=net, name=net, layer=layer, layers=[layer], prio=0, polys=[[ring]], outline=ring)


def open_pair(net, a, b, da="Track [{}] on F.Cu", db="Track [{}] on F.Cu"):
    return dict(items=[dict(description=d.format(net), uuid=u, pos=dict(x=p[0], y=p[1])) for d, u, p in ((da, "a", a), (db, "b", b))])


def report(unconnected=(), violations=()):
    return dict(violations=list(violations), unconnected_items=list(unconnected))


class GeometryTests(unittest.TestCase):
    def test_clearance_is_the_larger_class_and_same_net_is_free(self):
        g = geomlib.Geo(geom(pads=[pad("J1", "1", "HV_LINE", 10, 10)]), PRO)
        self.assertFalse(g.segment_ok("SIG", "F.Cu", 0.2, (5, 12.3), (15, 12.3)))
        self.assertTrue(g.segment_ok("SIG", "F.Cu", 0.2, (5, 12.5), (15, 12.5)))
        self.assertTrue(g.segment_ok("SIG", "B.Cu", 0.2, (5, 10), (15, 10)))
        self.assertTrue(g.segment_ok("HV_LINE", "F.Cu", 0.2, (5, 10), (15, 10)))

    def test_no_via_area_blocks_vias_and_leaves_tracks_alone(self):
        k = dict(name="NO_VIAS", layers=["F.Cu", "B.Cu"], rule="False", outline=sq(10, 10, 3))
        g = geomlib.Geo(geom(keepouts=[k]), PRO)
        self.assertTrue(g.segment_ok("SIG", "F.Cu", 0.2, (5, 10), (15, 10)))
        self.assertFalse(g.via_ok("SIG", (10, 10), 0.45, 0.25))

    def test_hole_to_hole_applies_inside_one_net(self):
        g = geomlib.Geo(geom(vias=[dict(net="GND", at=[10, 10], d=0.45, drill=0.25)]), PRO)
        self.assertFalse(g.via_ok("GND", (10.4, 10), 0.45, 0.25))
        self.assertTrue(g.via_ok("GND", (10.6, 10), 0.45, 0.25))

    def test_preset_with_missing_numbers_is_refused(self):
        with mock.patch.dict(geomlib.FIN, {"via_in_pad": {"preset": "my_fab", "refs": []}}):
            with self.assertRaises(SystemExit):
                geomlib.via_in_pad()

    def test_unknown_op_is_refused(self):
        with self.assertRaises(ValueError):
            geomlib.write_ops(os.devnull, track=[])


class ClosingTests(unittest.TestCase):
    def test_gap_closed_straight_or_around_an_obstacle(self):
        base = dict(tracks=[track("SIG", (5, 10), (10, 10)), track("SIG", (12, 10), (15, 10))])
        rep = report([open_pair("SIG", (10, 10), (12, 10))])
        tracks, vias, left = gap_close.close(geomlib.Geo(geom(**base), PRO), rep)
        self.assertEqual((len(tracks), vias, left), (1, [], []))
        wall = track("OTHER", (11, 0), (11, 20))
        tracks, vias, left = gap_close.close(geomlib.Geo(geom(tracks=base["tracks"] + [wall]), PRO), rep)
        self.assertEqual((tracks, vias, len(left)), ([], [], 1))      # one via cannot pass a wall: reported, not forced

    def test_gap_between_layers_gets_one_via(self):
        g = geom(tracks=[track("SIG", (5, 10), (10, 10)), track("SIG", (12, 10), (15, 10), layer="B.Cu")])
        geo = geomlib.Geo(g, PRO)
        tracks, vias, left = gap_close.close(geo, report([open_pair("SIG", (10, 10), (12, 10), db="Track [{}] on B.Cu")]))
        self.assertEqual((len(vias), left), (1, []))
        self.assertEqual({t["layer"] for t in tracks}, {"F.Cu", "B.Cu"})

    def test_stitch_stays_inside_the_plane_and_reports_no_site(self):
        g = geom(pads=[pad("C1", "1", "GND", 10, 10)], fills=[plane(x0=0, x1=9.4)])
        u = [open_pair("GND", (10, 10), (50, 50), da="Pad 1 [{}] of C1 on F.Cu", db="Zone [{}] on In1.Cu")]
        tracks, vias, failed = stitch_planes.stitch(geomlib.Geo(g, PRO), report(u))
        self.assertEqual((len(tracks), len(vias), failed), (1, 1, []))
        self.assertLess(vias[0]["at"][0], 9.31)
        g["fills"] = [plane(x0=60)]
        self.assertEqual(len(stitch_planes.stitch(geomlib.Geo(g, PRO), report(u))[2]), 1)

    def test_via_moves_off_its_pad_with_a_stub(self):
        g = geom(pads=[pad("R1", "1", "SIG", 10, 10), pad("R1", "2", "OTHER", 11, 10)],
                 vias=[dict(net="SIG", at=[10, 10], d=0.45, drill=0.25)], tracks=[track("SIG", (10, 10), (5, 10), layer="B.Cu")])
        geo = geomlib.Geo(g, PRO)
        moves, tracks, stuck = via_off_pad.plan(geo)
        self.assertEqual((len(moves), stuck), (1, []))
        self.assertEqual({t["layer"] for t in tracks}, {"F.Cu", "B.Cu"})
        self.assertGreaterEqual(geomlib.Point(moves[0]["new"]).buffer(0.225).distance(geomlib.poly(sq(10, 10))), 0.0499)


class GroundStitchTests(unittest.TestCase):
    CFG = dict(nets=["GND"], d=0.6, drill=0.3, grid_mm=2.5, pitch_mm=4.0, clearance_mm=0.45, avoid=[])

    def run_on(self, cfg=None, **kw):
        fills = [plane(x1=30, y1=30), plane(layer="B.Cu", x1=30, y1=30)]
        return [v["at"] for v in stitch_ground.stitch(geomlib.Geo(geom(**{"fills": fills, **kw}), PRO), {**self.CFG, **(cfg or {})})]

    def test_vias_keep_pitch_and_clearance_on_every_layer(self):
        wall = track("SIG", (0, 15), (30, 15), layer="In2.Cu")
        at = self.run_on(tracks=[wall], vias=[dict(net="GND", at=[5, 5], d=0.6, drill=0.3)])
        self.assertTrue(at)
        self.assertTrue(all(abs(y - 15) >= 0.3 + 0.45 + 0.075 for _, y in at))
        self.assertTrue(all((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 >= 16 for i, a in enumerate(at + [[5, 5]]) for b in (at + [[5, 5]])[:i]))

    def test_parts_and_avoid_boxes_stay_free(self):
        at = self.run_on(dict(avoid=[[0, 0, 30, 9]]), pads=[pad("U1", "1", "GND", 12, 12), pad("U1", "2", "GND", 24, 24)])
        self.assertTrue(at)
        self.assertTrue(all(y >= 9.3 for _, y in at))
        self.assertNotIn([17.5, 17.5], at)

    def test_one_layer_is_not_stitched_and_an_unpoured_net_is_refused(self):
        self.assertEqual(self.run_on(fills=[plane()]), [])
        with self.assertRaises(SystemExit):
            self.run_on(dict(nets=["GNDX"]))


class RenameTests(unittest.TestCase):
    PCB = '''(kicad_pcb
\t(footprint "R"
\t\t(at 20 5)
\t\t(property "Reference" "R_A")
\t\t(attr smd)
\t\t(pad "1" smd rect (net "Net-(R_A-Pad1)")) (pad "2" smd rect (net "unconnected-(R1-Pad2)"))
\t)
\t(footprint "R"
\t\t(at 10 5)
\t\t(property "Reference" "R1")
\t\t(attr smd dnp)
\t)
\t(footprint "TP"
\t\t(at 1 1)
\t\t(property "Reference" "TP9")
\t)
)
'''.replace("R_A", "R_A2")
    SCH = '(kicad_sch (symbol (property "Reference" "R_A2") (instances (reference "R_A2"))) (symbol (property "Reference" "R1"))' \
          ' (symbol (property "Reference" "TP9")) (symbol (property "Reference" "#PWR01")))'
    DRU = "(rule a (condition \"A.memberOfFootprint('R1') || A.Reference == 'R_A2' || A.NetName == 'unconnected-(R1-Pad2)'\"))"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)

    def run_on(self, mapping, dru=None):
        files = []
        for name, text in (("b.kicad_pcb", self.PCB), ("b.kicad_sch", self.SCH), ("b.kicad_dru", dru or self.DRU)):
            files.append(self.d / name)
            files[-1].write_text(text, encoding="utf-8")
        rename_refs.apply(mapping, self.d / "out", files)
        return [(self.d / "out" / f.name).read_text(encoding="utf-8") for f in files]

    def test_plan_puts_fitted_parts_first_and_keeps_named_ones(self):
        parts = rename_refs.footprints(self.PCB)
        self.assertEqual(rename_refs.plan(parts), {"TP9": "TP1", "R_A2": "R1", "R1": "R2"})
        self.assertEqual(rename_refs.plan(parts, ["R1"])["R_A2"], "R2")

    def test_swap_reaches_every_file_and_every_automatic_net(self):
        pcb, sch, dru = self.run_on({"R_A2": "R1", "R1": "R2"})
        self.assertIn('"Net-(R1-Pad1)"', pcb)
        self.assertIn('"unconnected-(R2-Pad2)"', pcb)
        self.assertEqual((sch.count('"R1"'), sch.count('"R2"'), sch.count('"#PWR01"')), (2, 1, 1))
        self.assertEqual(dru, "(rule a (condition \"A.memberOfFootprint('R2') || A.Reference == 'R1' || A.NetName == 'unconnected-(R2-Pad2)'\"))")

    def test_duplicates_missing_parts_and_wildcard_rules_stop_everything(self):
        for mapping, dru in (({"R_A2": "R1"}, None), ({"R77": "R78"}, None), ({"R1": "R5"}, "(condition \"A.memberOfFootprint('R*')\")")):
            with self.assertRaises(SystemExit):
                self.run_on(mapping, dru)
        self.assertFalse((self.d / "out").exists())


class PolishTests(unittest.TestCase):
    ZIGZAG = [(10, 10), (11, 10), (11.5, 10.5), (12, 10), (13, 10), (13.5, 9.5), (14, 10), (16, 10)]

    def test_zigzag_becomes_straight(self):
        g = geom(pads=[pad("A", "1", "SIG", 10, 10), pad("B", "1", "SIG", 16, 10)], tracks=chain("SIG", *self.ZIGZAG))
        rm, add, stats = relax_routes.relax(geomlib.Geo(g, PRO))
        self.assertEqual((len(rm), len(add), stats["bends_after"]), (7, 1, 0))

    def test_exclusion_and_skip_regex_are_honoured(self):
        g = geom(tracks=chain("SIG", *self.ZIGZAG))
        self.assertEqual(relax_routes.relax(geomlib.Geo(g, PRO), [["SIG", "F.Cu"]])[0], [])
        with mock.patch.dict(geomlib.FIN, {"skip_regex": "^SIG$"}):
            self.assertEqual(relax_routes.relax(geomlib.Geo(g, PRO))[0], [])

    def test_relax_keeps_clear_of_other_copper(self):
        g = geom(tracks=chain("SIG", (10, 10), (11, 10), (12, 11), (14, 11), (15, 10), (16, 10)), pads=[pad("X", "1", "OTHER", 13, 10, h=0.5)])
        geo = geomlib.Geo(g, PRO)
        _, add, _ = relax_routes.relax(geo)
        fixed = geomlib.Geo(geom(pads=g["pads"]), PRO)
        self.assertTrue(all(fixed.segment_ok("SIG", "F.Cu", t["w"], t["a"], t["b"]) for t in add))

    def test_reroute_drops_a_detour_and_its_vias(self):
        g = geom(pads=[pad("A", "1", "SIG", 10, 10), pad("B", "1", "SIG", 16, 10)],
                 tracks=[track("SIG", (10, 10), (10, 13)), track("SIG", (10, 13), (16, 13), layer="B.Cu"), track("SIG", (16, 13), (16, 10))],
                 vias=[dict(net="SIG", at=[10, 13], d=0.45, drill=0.25), dict(net="SIG", at=[16, 13], d=0.45, drill=0.25)])
        ops, log = reroute_net.reroute(geomlib.Geo(g, PRO), lambda n: n == "SIG")
        self.assertEqual(log[0]["result"], "replaced")
        self.assertEqual((len(ops["remove_vias"]), len(ops["vias"]), len(ops["tracks"])), (2, 0, 1))

    def test_reroute_changes_layer_only_through_a_wall(self):
        g = geom(pads=[pad("A", "1", "SIG", 10, 10), pad("B", "1", "SIG", 16, 10)],
                 tracks=chain("SIG", (10, 10), (10, 30), (16, 30), (16, 10)) + [track("OTHER", (13, 1), (13, 20))])
        ops, _ = reroute_net.reroute(geomlib.Geo(g, PRO), lambda n: n == "SIG")
        self.assertEqual(len(ops["vias"]), 2)
        fixed = geomlib.Geo(geom(pads=g["pads"], tracks=[g["tracks"][-1]]), PRO)
        self.assertTrue(all(fixed.segment_ok("SIG", t["layer"], t["w"], t["a"], t["b"]) for t in ops["tracks"]))

    def test_audit_counts_each_fault_once(self):
        g = geom(pads=[pad("R1", "1", "SIG", 40, 40)],
                 tracks=chain("SIG", (10, 10), (12, 10), (10.5, 11.5)) + [track("ODD", (20, 20), (23, 21))] + [track("CROSS", (45, 60), (55, 60))],
                 vias=[dict(net="SIG", at=[40, 40], d=0.5, drill=0.3)], fills=[plane(x1=49), plane("PWR", x0=51)])
        c = route_audit.audit(geomlib.Geo(g, PRO))["counts"]
        self.assertEqual((c["acute"], c["non_octilinear"], c["split_crossing"], c["via_on_pad"], c["via_nonstandard"]), (1, 1, 1, 1, 1))


class GateTests(unittest.TestCase):
    ERR = dict(type="clearance", severity="error", items=[dict(description="Track [SIG] on F.Cu", uuid="x", pos=dict(x=11, y=10.1))])

    def test_compare_flags_only_what_got_worse(self):
        a, b = drc_gate.counts(report(violations=[self.ERR])), drc_gate.counts(report([open_pair("SIG", (0, 0), (1, 1))]))
        self.assertEqual(drc_gate.worse(a, b), [("error:unconnected", 0, 1)])
        self.assertEqual(drc_gate.worse(a, a), [])

    def test_culprits_names_the_edit_next_to_the_error(self):
        ops = dict(tracks=[dict(net="SIG", layer="F.Cu", a=[10, 10], b=[12, 10]), dict(net="FAR", layer="F.Cu", a=[50, 50], b=[52, 50])], remove_tracks=[])
        self.assertEqual(drc_gate.culprits(report(violations=[self.ERR]), ops), {("SIG", "F.Cu")})

    def test_run_refuses_a_board_without_its_rules(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "b.kicad_pcb").write_text("")
            with self.assertRaises(SystemExit):
                drc_gate.run(Path(d) / "b.kicad_pcb", Path(d) / "r.json")

    def test_plane_gate_sees_a_new_island(self):
        rows = plane_gate.compare(geom(fills=[plane()]), report(), report([open_pair("GND", (0, 0), (9, 9), "Zone [{}] on In1.Cu", "Zone [{}] on In1.Cu")]))
        self.assertTrue(rows[0]["worse"])

    def test_kept_copper_stays_an_obstacle_and_is_not_exit_planned(self):
        g = geom(tracks=[track("KEEP", (0, 0), (1, 0)), track("GO", (0, 2), (1, 2))])
        bare, full, exits = stages.split(g, dict(nets=[dict(net="KEEP"), dict(net="GO")], keep_copper=["KEEP"]))
        self.assertEqual([t["net"] for t in bare["tracks"]], ["KEEP"])
        self.assertEqual([t["net"] for t in full["strip_tracks"]], ["GO"])
        self.assertEqual((len(full["nets"]), [n["net"] for n in exits["nets"]]), (2, ["GO"]))


class ConvertTests(unittest.TestCase):
    BOARD = '''(kicad_pcb
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(4 "In1.Cu" signal)
\t\t(6 "In2.Cu" signal)
\t\t(2 "B.Cu" signal)
\t)
\t(setup
\t\t(stackup
\t\t\t(layer "F.Mask"
\t\t\t\t(type "Top Solder Mask")
\t\t\t)
\t\t\t(layer "F.Cu"
\t\t\t\t(type "copper")
\t\t\t)
\t\t\t(layer "B.Mask"
\t\t\t\t(type "Bottom Solder Mask")
\t\t\t)
\t\t)
\t)
\t(segment (layer "In2.Cu") (net 1))
\t(zone (layers "F.Cu" "B.Cu" "In1.Cu" "In2.Cu") (keepout (tracks not_allowed)))
\t(zone (layers "F.Cu" "In2.Cu"))
)
'''

    def test_copper_moves_and_barriers_grow_to_every_layer(self):
        spec = json.loads((ROOT / "templates" / "convert_4_to_6.json").read_text(encoding="utf-8"))
        out, info = convert_layers.convert(self.BOARD, spec)
        self.assertEqual((info["moved"], info["all_layer_items"]), (1, 1))
        self.assertIn('(segment (layer "In4.Cu") (net 1))', out)
        self.assertIn('(layers "F.Cu" "B.Cu" "In1.Cu" "In2.Cu" "In3.Cu" "In4.Cu")', out)
        self.assertIn('(zone (layers "F.Cu" "In4.Cu"))', out)
        self.assertIn('\t\t(10 "In4.Cu" signal)\n\t\t(2 "B.Cu" signal)', out)
        self.assertEqual(out.count("("), out.count(")"))

    def test_spec_that_loses_a_layer_is_refused(self):
        spec = dict(rename={}, copper=["F.Cu", "In1.Cu", "B.Cu"], copper_ids={}, stackup=[])
        with self.assertRaises(SystemExit):
            convert_layers.convert(self.BOARD, spec)


class FabTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)

    def _check(self, bom, cpl):
        (self.d / "b.csv").write_text("Designator,Comment,Footprint,MPN\n" + bom, encoding="utf-8")
        (self.d / "c.csv").write_text("Designator,Mid X,Mid Y\n" + "".join(f"{r},0,0\n" for r in cpl), encoding="utf-8")
        return fab_release.check(self.d / "b.csv", self.d / "c.csv")

    def test_matching_package_passes(self):
        self.assertEqual(self._check('"C1,C2",100n,0402,X1\nU1,mcu,QFN,X2\n', ["C1", "C2", "U1"]), [])

    def test_ranges_missing_parts_and_empty_numbers_are_found(self):
        found = "\n".join(self._check("C1-C3,100n,0402,X1\nU1,mcu,QFN,\n", ["C1", "U1", "U1"]))
        for text in ("C1-C3 is not one plain reference", "C1 is in the CPL but not in the BOM", "U1 is listed 2 times", "has no part number"):
            self.assertIn(text, found)

    def test_diff_ignores_dates_and_reports_real_changes(self):
        for n, date, body in (("old", "1", "X1Y1D01*"), ("new", "2", "X1Y1D01*")):
            (self.d / n).mkdir()
            (self.d / n / f"{n}-F_Cu.gtl").write_text(f"%TF.CreationDate,{date}*%\n{body}\n", encoding="utf-8")
        self.assertEqual(fab_release.diff(self.d / "old", self.d / "new"), [])
        (self.d / "new" / "new-F_Cu.gtl").write_text("X2Y1D01*\n", encoding="utf-8")
        self.assertEqual(len(fab_release.diff(self.d / "old", self.d / "new")), 1)


def kicad_python():
    for p in (os.environ.get("KICAD_PYTHON"), sys.executable, "/usr/bin/python3", shutil.which("python3")):
        if p and Path(p).exists() and not subprocess.run([p, "-c", "import pcbnew"], capture_output=True).returncode:
            return p
    return None


KPY = kicad_python()


@unittest.skipUnless(KPY, "needs KiCad's python (set KICAD_PYTHON)")
class BoardOpsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        r = subprocess.run([KPY, str(ROOT / "tests" / "make_ops_board.py"), str(cls.d / "in.kicad_pcb")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ops(self, cmd, *args, src="in.kicad_pcb", data=None):
        if data is not None:
            (self.d / "data.json").write_text(json.dumps(data), encoding="utf-8")
        r = subprocess.run([KPY, str(ROOT / "router" / "board_ops.py"), cmd, str(self.d / src), str(self.d / "out.kicad_pcb"),
                            *(str(self.d / "data.json") if a is None else a for a in args)], capture_output=True, text=True)
        line = next((l for l in r.stdout.splitlines() if l.startswith(cmd + " {")), "")
        return r.returncode, json.loads(line[len(cmd):]) if line else r.stderr

    def test_apply_replaces_copper_and_moves_a_via(self):
        t = dict(net="SIG", layer="F.Cu")
        code, r = self.ops("apply", None, data=dict(remove_tracks=[dict(t, pts=[[24, 8], [9, 8]])], tracks=[dict(t, w=0.15, a=[9, 8], b=[24, 8])],
                                                    move_vias=[dict(net="GND", old=[11, 21], new=[11, 21.5])]))
        self.assertEqual((code, r), (0, dict(removed=1, moved=1, tracks=1, vias=0)))

    def test_apply_fails_when_a_removal_matches_nothing(self):
        code, err = self.ops("apply", None, data=dict(remove_tracks=[dict(net="SIG", layer="F.Cu", pts=[[1, 1], [2, 2]])]))
        self.assertNotEqual(code, 0)
        self.assertIn("matched nothing", err)

    def test_export_uses_standard_layer_names_and_sees_copper_text(self):
        r = subprocess.run([KPY, str(ROOT / "router" / "export_geom_pcbnew.py"), str(self.d / "in.kicad_pcb"), str(self.d / "geom.json")], capture_output=True, text=True)
        if "has no attribute 'ERROR_INSIDE'" in r.stderr or "has no attribute 'ERROR_OUTSIDE'" in r.stderr:
            self.skipTest("the exporter needs KiCad 8 or later")
        self.assertEqual(r.returncode, 0, r.stderr)
        g = json.loads((self.d / "geom.json").read_text(encoding="utf-8"))
        self.assertEqual({t["layer"] for t in g["tracks"]}, {"F.Cu", "B.Cu"})
        self.assertEqual(g["layer_names"]["back"], "B.Cu")
        texts = [k for k in g["keepouts"] if k["name"] == "COPPER_GRAPHIC"]
        self.assertTrue(texts and all(k["layers"] == ["F.Cu"] and math.dist(k["outline"][0], (30, 26)) < 4 for k in texts))
        areas = {k["name"]: k.get("vias_only", False) for k in g["keepouts"] if (k["name"] or "").startswith("NO_")}
        self.assertEqual(areas, {"NO_TRACKS": False, "NO_VIAS": True})               # an area without pours does not stop a track
        edge = [k["outline"] for k in g["keepouts"] if k["name"] == "BOARD_EDGE"]
        self.assertEqual(len(edge), 4)
        self.assertTrue(all(min(x, y, 40 - x, 30 - y) < 1 for ring in edge for x, y in ring))

    def test_input_board_is_never_overwritten(self):
        r = subprocess.run([KPY, str(ROOT / "router" / "board_ops.py"), "refill", *[str(self.d / "in.kicad_pcb")] * 2], capture_output=True)
        self.assertNotEqual(r.returncode, 0)

    def test_pin_swap_needs_a_free_pin(self):
        s = dict(ref="U1", net="SIG", old_pad="1")
        self.assertEqual(self.ops("pin-swap", None, data=[dict(s, new_pad="3")])[0], 0)
        self.assertNotEqual(self.ops("pin-swap", None, data=[dict(s, new_pad="2")])[0], 0)

    def test_small_edits(self):
        self.assertEqual(self.ops("clear-box", "SIG", "15", "7", "16", "9")[1], dict(removed=1))
        self.assertEqual(self.ops("move-part", "R1", "30", "10", "90", "B")[1], dict(moved="R1", copper_removed=1))
        self.assertEqual(self.ops("merge-vias")[1], dict(merged=1))
        self.assertEqual(self.ops("chamfer-acute")[1], dict(chamfered=1))
        self.assertEqual(self.ops("widen", "CAP=0.6")[1], dict(widened=3))
        silk = report(violations=[dict(type="silk_overlap", severity="warning", items=[dict(description="Reference field of R1", uuid="x")])])
        self.assertEqual(self.ops("place-refs", None, data=silk)[1], dict(moved=1, no_room=[]))

    def test_apply_moves_checks_where_the_pads_land(self):
        pads = [dict(num="1", net="CAP", at=[15, 24], via=[15, 23]), dict(num="2", net="GND", at=[15, 26], via=None)]
        plan = dict(cfg=dict(via_d=0.6, via_dr=0.3), moves=[dict(ref="C1", at=[15, 25], rot_add=90, pads=pads)])
        self.assertEqual(self.ops("apply-moves", None, data=plan)[1], dict(moved=1, copper_removed=2, vias=1))
        pads[0]["at"] = [16, 24]
        self.assertNotEqual(self.ops("apply-moves", None, data=plan)[0], 0)


class ScriptTests(unittest.TestCase):
    def test_kicad_and_gpu_scripts_compile(self):
        for n in ("board_ops", "apply_pcbnew", "exit_plan", "pathfinder_gpu_fast", "stages"):
            compile((ROOT / "router" / f"{n}.py").read_text(encoding="utf-8"), n, "exec")
        self.assertIsNotNone(importlib.util.find_spec("grid_astar"))


if __name__ == "__main__":
    unittest.main()
