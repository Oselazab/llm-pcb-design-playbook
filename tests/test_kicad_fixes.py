"""Regressions found by running v1.3 on real KiCad boards: tracks must reach their pads in every router, and "routed" must
mean connected."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "router"), str(ROOT / "tools")]

import check_clearance  # noqa: E402
import connect_check  # noqa: E402
import gap_close  # noqa: E402
import geomlib  # noqa: E402
from pcbgate import kicad  # noqa: E402

PRO = {
    "board": {"design_settings": {"rules": {"min_track_width": 0.2}}},
    "net_settings": {"classes": [{"name": "Default", "clearance": 0.2, "track_width": 0.25}, {"name": "WIDE_GAP", "clearance": 0.4, "track_width": 0.25}],
                     "netclass_patterns": [{"pattern": "WG_*", "netclass": "WIDE_GAP"}]},
}


def pad(ref, net, x, y, drill=0.0, s=0.5):
    return dict(ref=ref, num="1", net=net, side="both" if drill else "top", drill=drill, at=[x, y],
                poly=[[x - s, y - s], [x + s, y - s], [x + s, y + s], [x - s, y + s]])


def board():
    """SIG and WG_A cross, so one of them needs a second layer; the two pads of WG_B are closer than their halos are wide."""
    pads = [pad("R1", "SIG", 4, 8), pad("R2", "SIG", 16, 8), pad("J1", "WG_A", 10, 4, 0.4), pad("J2", "WG_A", 10, 12, 0.4),
            pad("C1", "WG_B", 4, 13), pad("C2", "WG_B", 5.3, 13)]
    return dict(pads=pads, tracks=[], vias=[], fills=[], keepouts=[], parts=[], pad_clr_overrides=[])


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.write("b.kicad_pro", PRO)
        self.write("geom.json", board())
        (self.d / "b.kicad_dru").write_text("(version 1)\n", encoding="utf-8")

    def write(self, name, data):
        (self.d / name).write_text(json.dumps(data), encoding="utf-8")

    def read(self, name):
        return json.loads((self.d / name).read_text(encoding="utf-8"))

    def run_script(self, script, *args, cupy=False, layers=("F.Cu", "In2.Cu", "B.Cu"), width=None):
        cfg = (ROOT / "router" / "config.yaml").read_text(encoding="utf-8")
        for key, value in (("bbox", [0, 0, 20, 17]), ("route_layers", list(layers)), ("edge_keepout_mm", 0.3), ("d", 0.6),
                           ("drill", 0.3), ("base_mm", 0.1), ("default_width_mm", width)):
            line = next(l for l in cfg.splitlines() if l.startswith(f"  {key}:"))
            cfg = cfg.replace(line, f"  {key}: {json.dumps(value)}", 1)
        (self.d / "config.yaml").write_text(cfg, encoding="utf-8")
        run = [sys.executable, *([str(ROOT / "tests" / "cupy_cpu.py")] if cupy else []), str(ROOT / "router" / script), *args]
        r = subprocess.run(run, cwd=self.d, env={**os.environ, "ROUTER_CONFIG": str(self.d / "config.yaml")}, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return r.stdout


class RoutersReachThePads(Files):
    def check(self, script, **kw):
        nets = [dict(net=n, w=0.1, clr=c) for n, c in (("WG_B", 0.4), ("SIG", 0.2), ("WG_A", 0.4))]
        plan = dict(nets=nets, res=0.1, base_clr=0.1, layers=list(kw.get("layers", ("F.Cu", "In2.Cu", "B.Cu"))), pro="b.kicad_pro", dru="b.kicad_dru", margin_mm=4)
        self.write("plan.json", plan)
        self.run_script(script, "geom.json", "plan.json", "out.json", **kw)
        geom, out = self.read("geom.json"), self.read("out.json")
        self.assertFalse(out["failed"])
        self.assertEqual({t["net"] for t in out["tracks"]}, {"SIG", "WG_A", "WG_B"})
        self.assertEqual(check_clearance.open_nets(geom, plan, out), {})
        self.assertEqual(check_clearance.check_clearance(geom, {**plan, "pro": str(self.d / "b.kicad_pro")}, out)[0], [])

    @unittest.skipUnless(importlib.util.find_spec("numba"), "needs numba")
    def test_cpu_routers(self):
        for script, layers in (("fastroute3L.py", ("F.Cu", "In2.Cu", "B.Cu")), ("fastroute4.py", ("F.Cu", "B.Cu"))):
            with self.subTest(script):
                self.check(script, layers=layers)

    @unittest.skipUnless(shutil.which("g++"), "needs g++ to run the GPU kernels on the CPU")
    def test_gpu_routers_on_the_cpu(self):
        for script in ("pathfinder_gpu_fast.py", "pathfinder_gpu.py", "fastroute_gpu.py", "fastroute_gpu2.py"):
            with self.subTest(script):
                self.check(script, cupy=True)


class RoutedMeansConnected(Files):
    def test_gate_reports_a_track_that_stops_short(self):
        out = dict(tracks=[dict(net="SIG", layer="F.Cu", a=[4.65, 8], b=[15.35, 8], w=0.1)], vias=[], failed={})
        self.write("plan.json", dict(nets=[dict(net="SIG", w=0.1, clr=0.2)], pro="b.kicad_pro"))
        self.write("out.json", out)
        self.run_script("check_clearance.py", "geom.json", "plan.json", "out.json", "gated.json")
        self.assertEqual(self.read("gated.json")["failed"], {"SIG": "open (2 islands)"})
        out["tracks"][0].update(a=[4.4, 8], b=[15.6, 8])
        self.write("out.json", out)
        self.run_script("check_clearance.py", "geom.json", "plan.json", "out.json", "gated.json")
        self.assertEqual(self.read("gated.json")["failed"], {})

    def test_islands_joined_by_a_pour_and_not_by_its_hole(self):
        g = dict(board(), pads=[pad("C1", "GND", 5, 5), pad("C2", "GND", 15, 5)])
        outline = [[0, 0], [20, 0], [20, 10], [0, 10]]
        fill = lambda *rings: [dict(net="GND", layer="F.Cu", polys=[list(rings)])]
        self.assertEqual(connect_check.islands(g), {"GND": [["C1.1"], ["C2.1"]]})
        self.assertEqual(connect_check.islands(dict(g, fills=fill(outline))), {})
        self.assertEqual(len(connect_check.islands(dict(g, fills=fill(outline, [[12, 2], [18, 2], [18, 8], [12, 8]])))["GND"]), 2)

    def test_strip_plan_takes_the_class_width(self):
        args = ("strip_plan.py", "geom.json", "b.kicad_pro", "b.kicad_dru", "clean.json", "plan.json")
        for setting, want in ((None, 0.25), (0.22, 0.22), (0.1, 0.2)):      # 0.1 is below the board's minimum of 0.2
            self.run_script(*args, width=setting)
            self.assertEqual({n["w"] for n in self.read("plan.json")["nets"] if n["net"] == "SIG"}, {want})


class KicadReports(unittest.TestCase):
    def test_parity_warnings_count_and_other_warnings_do_not(self):
        warn = dict(severity="warning", description="x")
        r = dict(violations=[warn], unconnected_items=[], schematic_parity=[warn])
        self.assertEqual([len(x) for x in kicad.drc_split(r)], [0, 0, 1])

    def test_parity_that_did_not_run_is_noticed(self):
        self.assertEqual(kicad.parity_blind(dict(cli_output="Found 0 schematic parity issues", ignored_checks=[dict(key="silk_overlap")])), [])
        self.assertTrue(kicad.parity_blind(dict(cli_output="Failed to fetch schematic netlist for parity tests.")))
        self.assertTrue(kicad.parity_blind(dict(ignored_checks=[dict(key="net_conflict")])))

    def test_renamed_layers_in_drc_reports(self):
        g = dict(layer_names={"top layer": "F.Cu", "back": "B.Cu"})
        for text, want in (("Track [N] on top layer, length 1 mm", "Track [N] on F.Cu, length 1 mm"), ("Pad 1 [N] of U1 on back", "Pad 1 [N] of U1 on B.Cu")):
            self.assertEqual(geomlib.std_layers(text, g), want)
        self.assertEqual(gap_close.end_layers(geomlib.std_layers("Track [N] on back, length 1 mm", g)), {"B.Cu"})


if __name__ == "__main__":
    unittest.main()
