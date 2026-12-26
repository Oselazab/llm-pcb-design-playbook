"""Freerouting and the playbook router as one step: the Specctra files, the gate between the two, and who keeps what."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "router"), str(ROOT / "tests")]

import combine  # noqa: E402
import freeroute  # noqa: E402
import specctra  # noqa: E402
from test_kicad_fixes import Files, board, pad  # noqa: E402

DSN = '''(pcb b.dsn
  (parser
    (string_quote ")
    (space_in_quoted_tokens on)
  )
  (resolution um 10)
  (structure
    (layer top_cu
      (type signal)
    )
    (layer B.Cu
      (type signal)
    )
    (via "Via[0-1]_600:300_um")
    (rule
      (width 200)
    )
  )
  (library
    (padstack "Via[0-1]_600:300_um"
      (shape (circle top_cu 600))
      (shape (circle B.Cu 600))
      (attach off)
    )
  )
  (network
    (net "Net-(R1-Pad 1)"
      (pins R1-1 R2-1)
    )
    (class kicad_default "" GND "Net-(R1-Pad 1)" /A
      (circuit
        (use_via "Via[0-1]_600:300_um")
      )
      (rule
        (width 200)
        (clearance 200)
      )
    )
    (class PWR VCC
      (circuit
        (use_via "Via[0-1]_600:300_um")
      )
      (rule
        (width 500)
        (clearance 300)
      )
    )
  )
  (wiring
  )
)
'''
SES = '''(session b
  (base_design b.dsn)
  (routes
    (resolution um 10)
    (parser
      (host_cad "KiCad's Pcbnew")
    )
    (network_out
      (net "Net-(R1-Pad 1)"
        (wire
          (path top_cu 2500
            100000 -200000
            150000 -200000
            150000 -250000
          )
        )
        (via "Via[0-1]_600:300_um" 150000 -250000
        )
      )
      (net GND
        (wire (path B.Cu 2000 0 0 10000 0))
      )
    )
  )
)
'''


class Specctra(unittest.TestCase):
    def test_only_the_planned_nets_are_routed(self):
        keepout = dict(layers=["F.Cu"], outline=[[1, 2], [3, 2], [3, 4]])
        text, ignore = specctra.prepare_dsn(DSN, {"Net-(R1-Pad 1)": (0.25, 0.15), "VCC": (0.4, 0.3)}, [keepout], {"F.Cu": "top_cu"}, (0.8, 0.4))
        network = specctra._find(specctra.parse(text), "network")[0]
        classes = {c[1]: c for c in specctra._find(network, "class")}
        members = {n: name for name, c in classes.items() for n in c[2:] if isinstance(n, str)}
        self.assertEqual({n for n, c in members.items() if c in ignore}, {"GND", "/A"})
        rule = lambda net: {k: float(v) for k, v in specctra._find(classes[members[net]], "rule")[0][1:]}
        self.assertEqual(rule("Net-(R1-Pad 1)"), dict(width=250, clearance=150))
        self.assertEqual(rule("VCC"), dict(width=400, clearance=300))
        self.assertEqual(rule("GND"), dict(width=200, clearance=200))       # an ignored net keeps its clearance
        self.assertTrue(all(specctra._find(c, "circuit") for c in classes.values()))
        vias = lambda net: specctra._find(specctra._find(classes[members[net]], "circuit")[0], "use_via")[0][1]
        self.assertEqual({vias("VCC"), vias("GND")}, {"Via[0-1]_800:400_um"})
        stacks = specctra._find(specctra._find(specctra.parse(text), "library")[0], "padstack")
        self.assertEqual({s[1]: len(specctra._find(s, "shape")) for s in stacks}, {"Via[0-1]_800:400_um": 2, "Via[0-1]_600:300_um": 2})
        structure = specctra._find(specctra.parse(text), "structure")[0]
        self.assertEqual(specctra._find(structure, "via"), [["via", "Via[0-1]_800:400_um"]])     # Freerouting takes any via of this list
        self.assertEqual(specctra._find(structure, "keepout")[0][2][:5], ["polygon", "top_cu", "0", "1000.0", "-2000.0"])
        self.assertEqual(freeroute.dsn_layers(text), ["top_cu", "B.Cu"])

    def test_session_becomes_router_output(self):
        got = specctra.read_ses(SES, {"Net-(R1-Pad 1)"}, {"top_cu": "F.Cu"})
        self.assertEqual(got["tracks"], [dict(net="Net-(R1-Pad 1)", layer="F.Cu", a=[10, 20], b=[15, 20], w=0.25),
                                         dict(net="Net-(R1-Pad 1)", layer="F.Cu", a=[15, 20], b=[15, 25], w=0.25)])
        self.assertEqual(got["vias"], [dict(net="Net-(R1-Pad 1)", at=[15, 25], d=0.6, drill=0.3)])


class FreeroutingProgram(unittest.TestCase):
    """A stand-in for java records how it was called. Nothing of the board may leave the machine."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        (self.d / "f.jar").write_text("", encoding="utf-8")
        old = {k: os.environ.get(k) for k in ("JAVA", "FREEROUTING_JAR")}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.update({k: v}) for k, v in old.items()])
        os.environ["FREEROUTING_JAR"] = str(self.d / "f.jar")

    def java(self, version, body=""):
        f = self.d / "java"
        f.write_text(f'#!/bin/sh\nif [ "$1" = -version ]; then echo \'openjdk version "{version}"\' >&2; exit 0; fi\necho "$@" > {self.d}/args\n{body}\n', encoding="utf-8")
        f.chmod(0o755)
        os.environ["JAVA"] = str(f)

    @unittest.skipIf(os.name == "nt", "the stand-in is a shell script")
    def test_call_is_local_and_silent(self):
        self.java("25.0.5", f"echo x > {self.d}/b.ses")
        freeroute.run(self.d / "b.dsn", self.d / "b.ses", ["keep_0", "keep_1"], [True, False], 7, 1.5)
        args = (self.d / "args").read_text(encoding="utf-8").split()
        self.assertIn("-da", args)                                           # no usage statistics
        self.assertNotIn("-drc", args)                                       # with it, version 2.5 checks and does not route
        for want in ("--gui.enabled=false", "--router.layers.routable=true,false", "--router.autorouter.ignore_net_classes=keep_0,keep_1",
                     "--router.job_timeout=00:01:30", "--router.autorouter.max_passes=7"):
            self.assertIn(want, args)

    @unittest.skipIf(os.name == "nt", "the stand-in is a shell script")
    def test_an_old_result_or_an_old_java_never_counts(self):
        self.java("25")
        (self.d / "b.ses").write_text("old", encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "no result"):
            freeroute.run(self.d / "b.dsn", self.d / "b.ses", [], [True], 1, 1)
        self.java("21.0.1")
        with self.assertRaisesRegex(SystemExit, "Java 25"):
            freeroute.find()
        os.environ["FREEROUTING_JAR"] = ""
        with self.assertRaisesRegex(SystemExit, "FREEROUTING_JAR"):
            freeroute.find()


def track(net, a, b, layer="F.Cu", w=0.2):
    return dict(net=net, layer=layer, a=a, b=b, w=w)


class Combined(Files):
    def setUp(self):
        super().setUp()
        self.plan = dict(nets=[dict(net=n, w=0.2, clr=0.2) for n in ("SIG", "WG_B")], base_clr=0.1, pro=str(self.d / "b.kicad_pro"), dru=str(self.d / "b.kicad_dru"))
        self.sig, self.wg = track("SIG", [4, 8], [16, 8]), track("WG_B", [4, 13], [5.3, 13])

    def test_gate_takes_the_illegal_piece_and_leaves_the_rest_of_the_net(self):
        g = dict(board(), tracks=[dict(net="X", layer="F.Cu", pts=[[10, 7], [10, 9]], w=0.2)])
        halves = [track("SIG", [4, 8], [8, 8]), track("SIG", [8, 8], [12, 8]), track("SIG", [12, 8], [16, 8])]
        legal, still = combine.gate(g, self.plan, dict(tracks=halves + [self.wg], vias=[]))
        self.assertEqual(legal["tracks"], [halves[0], halves[2], self.wg])
        self.assertEqual(still, {"SIG": 2})

    def test_a_via_keepout_does_not_stop_tracks(self):
        area = dict(name="NO_VIAS", layers=["F.Cu", "B.Cu"], rule="False", vias_only=True, outline=[[9, 7], [11, 7], [11, 9], [9, 9]])
        g, via = dict(board(), keepouts=[area]), dict(net="SIG", at=[10, 8], d=0.6, drill=0.3)
        legal, still = combine.gate(g, self.plan, dict(tracks=[self.sig, self.wg], vias=[via]))
        self.assertEqual((legal["tracks"], legal["vias"], still), ([self.sig, self.wg], [], {}))

    def test_engines_take_turns_and_only_progress_is_kept(self):
        calls = []

        def engine(name, adds):
            def go(copper, still, tag):
                calls.append((name, list(still), len(copper["tracks"])))
                return dict(tracks=copper["tracks"] + adds if adds is not None else [], vias=[])
            return go

        run = lambda f, p: combine.run(board(), self.plan, dict(f=engine("f", f), p=engine("p", p)), ["f", "p"], 2, log=lambda *_: None)
        best, still, history = run([self.sig], [self.wg])
        self.assertEqual(still, {})
        self.assertEqual(calls, [("f", ["SIG", "WG_B"], 0), ("p", ["WG_B"], 1)])       # the second gets only what the first left open
        self.assertEqual([h["kept"] for h in history], [True, True])
        calls.clear()
        best, still, history = run([self.sig], None)                                   # p throws everything away: never kept
        self.assertEqual((best["tracks"], still), ([self.sig], {"WG_B": 2}))
        self.assertEqual([(h["round"], h["kept"]) for h in history], [(1, True), (1, False), (2, False), (2, False)])     # no progress: stop

    def test_merge_follows_the_rip_up(self):
        via = dict(net="SIG", at=[4, 8], d=0.6, drill=0.3)
        repair = dict(remove_tracks=[dict(net="SIG", layer="F.Cu", pts=[[16, 8], [4, 8]], w=0.2)], remove_vias=[via], tracks=[track("SIG", [1, 1], [2, 2])], vias=[])
        self.assertEqual(combine.merge(dict(tracks=[self.sig, self.wg], vias=[via]), repair), dict(tracks=[self.wg, track("SIG", [1, 1], [2, 2])], vias=[]))

    def test_drc_errors_point_at_new_copper_only(self):
        item = lambda text, x, y: dict(description=text, pos=dict(x=x, y=y))
        old, new = item("Track [OLD] on F.Cu, length 1 mm", 4, 8), item("Track [SIG] on F.Cu, length 12 mm", 4, 8)
        v = lambda severity, *items: dict(severity=severity, type="clearance", items=list(items))
        copper = dict(tracks=[self.sig, self.wg], vias=[])
        self.assertEqual(combine.blamed(dict(violations=[v("error", old, new)]), copper), ([self.sig], ["clearance"]))
        self.assertEqual(combine.blamed(dict(violations=[v("error", old, old), v("warning", new, old)]), copper), ([], []))

    def test_loose_ends_go_and_joined_copper_stays(self):
        stub = [track("SIG", [4, 8], [7, 8]), track("SIG", [7, 8], [7, 9])]
        copper = dict(tracks=stub + [self.wg], vias=[dict(net="SIG", at=[7, 9], d=0.6, drill=0.3)])
        self.assertEqual(combine.prune(board(), copper, ["SIG", "WG_B"]), dict(tracks=[self.wg], vias=[]))

    def test_nets_outside_the_plan_are_fixed(self):
        rx = re.compile(combine.fixed_regex("^GND$", board(), self.plan))
        self.assertEqual([bool(rx.search(n)) for n in ("GND", "WG_A", "SIG", "WG_B")], [True, True, False, False])

    @unittest.skipUnless(importlib.util.find_spec("numba"), "needs numba")
    def test_rip_up_router_repairs_and_joins_pours(self):
        """SIG lies across the only layer WG_A may use: it has to move. Then the two halves of a cut pour are joined."""
        plan = dict(self.plan, nets=self.plan["nets"] + [dict(net="WG_A", w=0.2, clr=0.4)], res=0.1, layers=["F.Cu", "B.Cu"], partial=True)
        geom = combine.with_copper(board(), dict(tracks=[self.sig, self.wg, track("SIG", [4, 8], [4, 8.05], "B.Cu")], vias=[]))
        self.write("geom.json", geom)
        self.write("plan.json", plan)
        self.run_script("fastroute3L.py", "geom.json", "plan.json", "out.json", layers=("F.Cu", "B.Cu"))
        merged = combine.merge(dict(tracks=[self.sig, self.wg], vias=[]), self.read("out.json"))
        self.assertEqual(combine.gate(board(), plan, merged)[1], {})
        square = lambda x0, x1: [[[x0, 1], [x1, 1], [x1, 16], [x0, 16]]]
        pour = dict(board(), pads=[pad("C1", "GND", 3, 3), pad("C2", "GND", 17, 3)], fills=[dict(net="GND", layer="F.Cu", polys=[square(1, 9), square(11, 19)])])
        self.write("geom.json", pour)
        self.write("plan.json", dict(plan, nets=[dict(net="GND", w=0.2, clr=0.2)], pours=["GND"]))
        self.run_script("fastroute3L.py", "geom.json", "plan.json", "out.json", layers=("F.Cu", "B.Cu"))
        out = self.read("out.json")
        self.assertFalse(out["failed"])
        length = sum(abs(t["a"][0] - t["b"][0]) + abs(t["a"][1] - t["b"][1]) for t in out["tracks"])
        self.assertTrue(1.5 < length < 5, length)                                      # from pour to pour, not from pad to pad


@unittest.skipUnless(os.environ.get("KICAD_PYTHON") and os.environ.get("KICAD_CLI") and os.environ.get("FREEROUTING_JAR") and importlib.util.find_spec("numba"),
                     "needs KICAD_PYTHON, KICAD_CLI, FREEROUTING_JAR and numba")
class RealPrograms(Files):
    def test_route_with_both(self):
        """KiCad, Freerouting and the rip-up router on the small test board, down to the gates of stages.py."""
        src = self.d / "ops.kicad_pcb"
        subprocess.run([os.environ["KICAD_PYTHON"], str(ROOT / "tests" / "make_ops_board.py"), str(src)], check=True, capture_output=True)
        shutil.copyfile(self.d / "b.kicad_pro", src.with_suffix(".kicad_pro"))
        shutil.copyfile(self.d / "b.kicad_dru", src.with_suffix(".kicad_dru"))
        cfg = (ROOT / "router" / "config.yaml").read_text(encoding="utf-8")
        for key, value in (("bbox", [0, 0, 40, 30]), ("route_layers", ["F.Cu", "B.Cu"]), ("edge_keepout_mm", 0.5), ("d", 0.6), ("drill", 0.3), ("base_mm", 0.1)):
            line = next(l for l in cfg.splitlines() if l.startswith(f"  {key}:"))
            cfg = cfg.replace(line, f"  {key}: {json.dumps(value)}", 1)
        (self.d / "config.yaml").write_text(cfg, encoding="utf-8")
        subprocess.run([sys.executable, str(ROOT / "router" / "stages.py"), "route", str(src), str(self.d / "work"), "--engine", "both", "--minutes", "1"],
                       env={**os.environ, "ROUTER_CONFIG": str(self.d / "config.yaml")}, capture_output=True, text=True)
        result = json.loads((self.d / "work" / "combine.json").read_text(encoding="utf-8"))
        self.assertGreater(result["planned"], 0)
        self.assertEqual(result["open"], {})
        self.assertTrue((self.d / "work" / "routed.kicad_pcb").is_file())


if __name__ == "__main__":
    unittest.main()
