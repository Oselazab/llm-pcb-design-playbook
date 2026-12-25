"""CPU-only tests for router/check_clearance.py and router/smooth_routes.py."""
import json
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "router"))

import check_clearance  # noqa: E402
import fab_drc  # noqa: E402
import nudge_parts  # noqa: E402
import pin_swap  # noqa: E402
import smooth_routes  # noqa: E402


def _make_pro(path: Path):
    pro = {
        "net_settings": {
            "classes": [
                {"name": "Default", "clearance": 0.15, "track_width": 0.15},
                {"name": "HV", "clearance": 2.0, "track_width": 0.3},
            ],
            "netclass_patterns": [
                {"pattern": "HV_*", "netclass": "HV"},
            ],
        }
    }
    path.write_text(json.dumps(pro), encoding="utf-8")


class RouterClearanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pro = Path(self.tmp.name) / "board.kicad_pro"
        _make_pro(self.pro)
        self.plan = {"pro": str(self.pro), "base_clr": 0.15, "nets": []}

    def tearDown(self):
        self.tmp.cleanup()

    def test_catches_high_clearance_above_half_mm(self):
        geom = {
            "pads": [
                {"ref": "J1", "num": "1", "net": "HV_LINE", "side": "top", "drill": 0, "at": [10.0, 10.0],
                 "poly": [[9.5, 9.5], [10.5, 9.5], [10.5, 10.5], [9.5, 10.5]]},
            ],
            "tracks": [], "vias": [], "fills": [], "keepouts": [], "pad_clr_overrides": [],
        }
        # Track edge at y=11.7 vs pad edge at y=10.5 -> 1.2 mm gap, violating 2.0 mm HV clearance
        route_out = {
            "tracks": [
                {"net": "SIG1", "layer": "F.Cu", "a": [5.0, 11.8], "b": [15.0, 11.8], "w": 0.2},
                {"net": "SIG1", "layer": "F.Cu", "a": [4.0, 11.8], "b": [5.0, 11.8], "w": 0.2, "exit": True},
            ],
            "vias": [
                {"net": "SIG1", "at": [4.0, 11.8], "d": 0.45, "drill": 0.25, "exit": True},
            ],
            "failed": {},
        }
        viol, nets, _ = check_clearance.check_clearance(geom, self.plan, route_out)
        self.assertEqual(nets, ["SIG1"])
        self.assertGreater(viol[0][0], 0.7)

        # Gated output must also drop exit stubs/vias belonging to the failed net
        gated = check_clearance.gate_output(route_out, set(nets))
        self.assertEqual(gated["tracks"], [])
        self.assertEqual(gated["vias"], [])
        self.assertIn("SIG1", gated["failed"])

    def test_catches_pad_clr_override_but_not_fills_that_are_refilled(self):
        geom = {
            "pads": [
                {"ref": "FID1", "num": "1", "net": "SIG_A", "side": "top", "drill": 0, "at": [10.0, 10.0],
                 "poly": [[9.8, 9.8], [10.2, 9.8], [10.2, 10.2], [9.8, 10.2]]},
            ],
            "tracks": [],
            "vias": [],
            "fills": [
                {"net": "GND", "name": "GND_POUR", "layer": "F.Cu",
                 "polys": [[[[20.0, 20.0], [30.0, 20.0], [30.0, 30.0], [20.0, 30.0]]]]},
            ],
            "keepouts": [],
            "pad_clr_overrides": [{"ref": "FID1", "num": "1", "net": "SIG_A", "clr": 0.8}],
        }
        route_out = {
            "tracks": [
                # 0.4 mm from FID1 (violates 0.8 mm pad override)
                {"net": "SIG_B", "layer": "F.Cu", "a": [5.0, 10.7], "b": [15.0, 10.7], "w": 0.2},
                # Inside GND_POUR (allowed: the zone is refilled around it)
                {"net": "SIG_C", "layer": "F.Cu", "a": [22.0, 25.0], "b": [28.0, 25.0], "w": 0.2},
            ],
            "vias": [],
            "failed": {},
        }
        _, nets, _ = check_clearance.check_clearance(geom, self.plan, route_out)
        self.assertEqual(nets, ["SIG_B"])


class RouterSmoothingTests(unittest.TestCase):
    def test_smooth_keeps_a_branch_that_ends_beside_the_trunk_centreline(self):
        t = lambda a, b: {"net": "S", "layer": "F.Cu", "a": a, "b": b, "w": 0.5}
        pads = [{"ref": f"R{i}", "num": "1", "net": "S", "side": "top", "drill": 0, "at": [x, y],
                 "poly": [[x - .3, y - .3], [x + .3, y - .3], [x + .3, y + .3], [x - .3, y + .3]]} for i, (x, y) in enumerate(((2, 2), (12, 12), (7, 16)))]
        geom = {"pads": pads, "tracks": [], "vias": [], "fills": [], "keepouts": [], "pad_clr_overrides": []}
        plan = {**self.plan, "nets": [{"net": "S"}]}
        out = {"tracks": [t([2, 2], [2, 12]), t([2, 12], [12, 12]), t([7, 12.2], [7, 16])], "vias": [], "failed": {}}
        self.assertEqual(check_clearance.open_nets(geom, plan, out), {})
        smooth, _ = smooth_routes.smooth_routes(geom, plan, out)
        self.assertEqual(check_clearance.open_nets(geom, plan, smooth), {})

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pro = Path(self.tmp.name) / "board.kicad_pro"
        _make_pro(self.pro)
        self.plan = {"pro": str(self.pro), "base_clr": 0.15, "nets": []}

    def tearDown(self):
        self.tmp.cleanup()

    def test_smooth_collapses_staircase_and_respects_keepout(self):
        # 6-segment staircase from (10,10) to (13,13)
        stair = [
            {"net": "SIG1", "layer": "F.Cu", "a": [10.0, 10.0], "b": [11.0, 10.0], "w": 0.2},
            {"net": "SIG1", "layer": "F.Cu", "a": [11.0, 10.0], "b": [11.0, 11.0], "w": 0.2},
            {"net": "SIG1", "layer": "F.Cu", "a": [11.0, 11.0], "b": [12.0, 11.0], "w": 0.2},
            {"net": "SIG1", "layer": "F.Cu", "a": [12.0, 11.0], "b": [12.0, 12.0], "w": 0.2},
            {"net": "SIG1", "layer": "F.Cu", "a": [12.0, 12.0], "b": [13.0, 12.0], "w": 0.2},
            {"net": "SIG1", "layer": "F.Cu", "a": [13.0, 12.0], "b": [13.0, 13.0], "w": 0.2},
        ]
        # Second net with a 90-degree bend around a keepout that blocks a direct diagonal shortcut
        bent = [
            {"net": "SIG2", "layer": "F.Cu", "a": [20.0, 10.0], "b": [25.0, 10.0], "w": 0.2},
            {"net": "SIG2", "layer": "F.Cu", "a": [25.0, 10.0], "b": [25.0, 15.0], "w": 0.2},
        ]
        geom = {
            "pads": [
                {"ref": "U1", "num": "1", "net": "SIG1", "side": "top", "drill": 0, "at": [10.0, 10.0], "poly": []},
                {"ref": "U2", "num": "1", "net": "SIG1", "side": "top", "drill": 0, "at": [13.0, 13.0], "poly": []},
                {"ref": "U1", "num": "2", "net": "SIG2", "side": "top", "drill": 0, "at": [20.0, 10.0], "poly": []},
                {"ref": "U2", "num": "2", "net": "SIG2", "side": "top", "drill": 0, "at": [25.0, 15.0], "poly": []},
            ],
            "tracks": [],
            "vias": [],
            "fills": [],
            "keepouts": [
                {"name": "BLK", "layers": ["F.Cu"],
                 "outline": [[20.5, 11.0], [24.0, 11.0], [24.0, 14.5], [20.5, 14.5]]},
            ],
            "pad_clr_overrides": [],
        }
        route_out = {"tracks": stair + bent, "vias": [], "failed": {}}

        out_45, stats_45 = smooth_routes.smooth_routes(geom, self.plan, route_out, mode="45")
        sig1_45 = [t for t in out_45["tracks"] if t["net"] == "SIG1"]
        self.assertEqual(len(sig1_45), 1)  # 6-segment staircase collapsed to single 45-degree diagonal
        self.assertLess(stats_45["length_after_mm"], stats_45["length_before_mm"])
        viol_45, _, _ = check_clearance.check_clearance(geom, self.plan, out_45)
        self.assertEqual(viol_45, [])

        out_arc, stats_arc = smooth_routes.smooth_routes(geom, self.plan, route_out, mode="arc")
        self.assertGreater(stats_arc["corners_smoothed"], 0)
        viol_arc, _, _ = check_clearance.check_clearance(geom, self.plan, out_arc)
        self.assertEqual(viol_arc, [])


class FabDrcAndOptimizationTests(unittest.TestCase):
    def test_fab_drc_default_and_override(self):
        d = fab_drc.load_fab_drc()
        self.assertAlmostEqual(d["track_min_mm"], 0.3)
        self.assertAlmostEqual(d["track_default_mm"], 0.5)
        self.assertAlmostEqual(d["via_d_mm"], 1.4)
        self.assertAlmostEqual(d["via_drill_mm"], 0.6)
        self.assertAlmostEqual(d["base_clearance_mm"], 0.3)
        self.assertAlmostEqual(d["edge_keepout_mm"], 0.5)

        with tempfile.TemporaryDirectory() as t:
            custom = Path(t) / "custom_fab.json"
            custom.write_text(json.dumps({"track_min_mm": 0.15, "via_d_mm": 0.45}), encoding="utf-8")
            d2 = fab_drc.load_fab_drc(custom)
            self.assertAlmostEqual(d2["track_min_mm"], 0.15)
            self.assertAlmostEqual(d2["via_d_mm"], 0.45)
            self.assertAlmostEqual(d2["via_drill_mm"], 0.6)  # inherited from local fab default

    def test_nudge_parts_respects_placement_limit(self):
        geom = {
            "parts": [
                {"ref": "U1", "at": [20.0, 20.0], "side": "top", "rot": 0.0},
                {"ref": "C1", "at": [21.5, 20.0], "side": "top", "rot": 0.0},
            ],
            "pads": [
                {"ref": "U1", "num": "1", "net": "VCC", "side": "top", "drill": 0, "at": [20.0, 20.0], "poly": []},
                {"ref": "C1", "num": "1", "net": "VCC", "side": "top", "drill": 0, "at": [21.2, 20.0], "poly": []},
                {"ref": "C1", "num": "2", "net": "GND", "side": "top", "drill": 0, "at": [21.8, 20.0], "poly": []},
            ],
            "vias": [], "keepouts": [],
        }
        heatmap = {"hotspots": [{"bbox": [20.8, 19.2, 22.8, 21.2], "score": 5.0}]}
        rules = {"C1": {"ref": "C1", "owner_part": "U1", "owner_pins": "1", "max_mm": "2.0", "locked": "", "kind": "decoupling_hf"}}
        res = nudge_parts.nudge_parts(geom, heatmap, rules_by_ref=rules, clr_mm=0.2)
        self.assertEqual(len(res["moves"]), 1)
        mv = res["moves"][0]
        self.assertEqual(mv["ref"], "C1")
        self.assertLessEqual(mv["owner_dist_mm"], 2.0 + 1e-6)
        self.assertNotEqual(mv["to"], mv["from"])

    def test_pin_swap_uncrosses_bus(self):
        geom = {
            "pads": [
                {"ref": "U1", "num": "1", "net": "G0", "at": [10.0, 10.0]},
                {"ref": "U1", "num": "2", "net": "G1", "at": [10.0, 12.0]},
                {"ref": "U1", "num": "3", "net": "G2", "at": [10.0, 14.0]},
                {"ref": "U1", "num": "4", "net": "G3", "at": [10.0, 16.0]},
                {"ref": "J1", "num": "1", "net": "G3", "at": [30.0, 10.0]},
                {"ref": "J1", "num": "2", "net": "G2", "at": [30.0, 12.0]},
                {"ref": "J1", "num": "3", "net": "G1", "at": [30.0, 14.0]},
                {"ref": "J1", "num": "4", "net": "G0", "at": [30.0, 16.0]},
            ]
        }
        sw = {"groups": [{"ic": "U1", "pins": ["1", "2", "3", "4"]}]}
        res = pin_swap.optimize_swaps(geom, sw)
        self.assertGreater(res["crossings_before"], 0)
        self.assertEqual(res["crossings_after"], 0)
        self.assertLess(res["length_after_mm"], res["length_before_mm"])
        self.assertEqual(len(res["swaps"]), 4)

    def test_pathfinder_gpu_fast_compiles(self):
        py_compile.compile(str(ROOT / "router" / "pathfinder_gpu_fast.py"), doraise=True)


if __name__ == "__main__":
    unittest.main()
