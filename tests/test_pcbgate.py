"""Run from the repo root: python -m unittest discover -s tests"""
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from pcbgate import board, domains, footprints, gates, lint, placement, rules, sexp  # noqa: E402
from pcbgate.data import load_nets, read_csv, read_yaml  # noqa: E402

EX = ROOT / "examples" / "small_board"
SENSOR = EX / "board" / "sensor_node.kicad_pcb"
MAINS_PCB = ROOT / "tests" / "fixtures" / "mains_mini.kicad_pcb"
MAINS_DATA = ROOT / "tests" / "fixtures" / "mains_data"


class Sexp(unittest.TestCase):
    def test_parse_strings_and_escapes(self):
        t = sexp.parse('(a "b c" (d 1.5) "q\\"x")')
        self.assertEqual(t[0], "a")
        self.assertEqual(t[1], "b c")
        self.assertEqual(t[2], ["d", "1.5"])
        self.assertEqual(t[3], 'q"x')

    def test_unbalanced(self):
        with self.assertRaises(ValueError):
            sexp.parse("(a (b)")


class Board(unittest.TestCase):
    def test_rotation_matches_kicad(self):
        # A pad at +x on a footprint turned 90 degrees ends up above it (y is down in KiCad).
        x, y = board.rotate(1, 0, 90)
        self.assertAlmostEqual(x, 0)
        self.assertAlmostEqual(y, -1)

    def test_load(self):
        b = board.load(SENSOR)
        fps = b.by_ref()
        self.assertIn("U2", fps)
        self.assertTrue(fps["R2"].dnp)
        self.assertEqual(b.outline, (100, 100, 140, 130))
        c3 = fps["C3"]  # at (122, 113.6), rotated 90
        p1 = c3.pads_named(["1"])[0]
        self.assertAlmostEqual(p1.x, 122)
        self.assertAlmostEqual(p1.y, 114.1)


class CapValues(unittest.TestCase):
    def test_values(self):
        self.assertAlmostEqual(placement.cap_farads("100n"), 100e-9)
        self.assertAlmostEqual(placement.cap_farads("0.1uF"), 100e-9)
        self.assertAlmostEqual(placement.cap_farads("4u7"), 4.7e-6)
        self.assertAlmostEqual(placement.cap_farads("22 µF 25V"), 22e-6)
        self.assertAlmostEqual(placement.cap_farads("1F"), 1.0)
        self.assertIsNone(placement.cap_farads("4.7u5"))
        self.assertIsNone(placement.cap_farads("4k7"))


class Placement(unittest.TestCase):
    def setUp(self):
        self.b = board.load(SENSOR)
        self.nets = load_nets(EX, {})
        self.kinds = read_csv(EX / "placement_rule_kinds.csv")

    def test_generate_needs_overrides_for_shared_rails(self):
        rows = {r["ref"]: r for r in placement.generate(self.b, self.nets, self.kinds, [])}
        self.assertEqual(rows["C4"]["status"], "NEEDS_OVERRIDE")  # +3V3 reaches three ICs
        self.assertEqual(rows["C5"]["owner_part"], "Y1")         # load caps belong to the crystal
        self.assertEqual(rows["C5"]["kind"], "crystal_load")
        self.assertEqual(rows["D1"]["owner_part"], "J1")         # protection belongs to the connector
        self.assertEqual(rows["R2"]["status"], "DNP")

    def test_overrides_and_measure(self):
        rows = placement.generate(self.b, self.nets, self.kinds, read_csv(EX / "placement_overrides.csv"))
        self.assertFalse([r for r in rows if r["status"] == "NEEDS_OVERRIDE"])
        got = {r["ref"]: r for r in placement.measure(self.b, rows, set())}
        self.assertEqual(got["C3"]["status"], "OK")
        self.assertEqual(got["C4"]["status"], "PAST_LIMIT")
        self.assertEqual(got["C3"]["measured_mm"], "1.00")
        got = {r["ref"]: r for r in placement.measure(self.b, rows, {"C4"})}
        self.assertEqual(got["C4"]["status"], "ACCEPTED")

    def test_unresolved_override_fails_placement_gate(self):
        rows = placement.generate(self.b, self.nets, self.kinds, [])
        measured = {r["ref"]: r for r in placement.measure(self.b, rows, set())}
        self.assertEqual(measured["C4"]["status"], "NEEDS_OVERRIDE")
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "data"
            shutil.copytree(EX, d)
            (d / "placement_rules.csv").unlink(missing_ok=True)
            from pcbgate.data import write_csv
            write_csv(d / "placement_rules.csv", rows, placement.FIELDS)
            pcb = Path(t) / "board.kicad_pcb"
            shutil.copy(SENSOR, pcb)
            res = {g.name: g for g in gates.run(d, pcb=str(pcb), out_dir=t, cli="")}
            self.assertEqual(res["placement"].status, "FAIL")
            self.assertTrue(any("C4: NEEDS_OVERRIDE" in det for det in res["placement"].details))


class Footprints(unittest.TestCase):
    def test_verify_flag_and_pin_count(self):
        probs = footprints.check(board.load(SENSOR), read_csv(EX / "footprints.csv"))
        self.assertTrue(any("WSON" in p and "VERIFY" in p for p in probs))
        self.assertTrue(any("symbol has 6 pins" in p for p in probs))
        self.assertEqual(len(probs), 2)


class Lint(unittest.TestCase):
    def test_example_is_clean(self):
        self.assertEqual(lint.run(EX), [])

    def test_mains_fixture_is_clean(self):
        self.assertEqual(lint.run(MAINS_DATA), [])

    def test_templates_flag_unset_ext_spacing(self):
        probs = lint.run(ROOT / "templates")
        self.assertTrue(any("EXT_BARRIER" in p and "not set" in p for p in probs), probs)

    def test_narrow_barrier(self):
        with tempfile.TemporaryDirectory() as t:
            shutil.copytree(MAINS_DATA, t, dirs_exist_ok=True)
            f = Path(t) / "frame.yaml"
            f.write_text(f.read_text().replace("[12, 20]", "[12, 16]").replace("[20, 40]", "[16, 40]"))
            probs = lint.run(t)
            self.assertTrue(any("4.00 mm wide, needs >= 5.0" in p for p in probs), probs)


class MainsDomains(unittest.TestCase):
    def test_selv_part_in_mains_band(self):
        safety = read_yaml(MAINS_DATA / "safety_rules.yaml")
        probs = domains.check(board.load(MAINS_PCB), read_yaml(MAINS_DATA / "frame.yaml"), safety,
                              load_nets(MAINS_DATA, safety))
        self.assertEqual(len(probs), 1, probs)
        self.assertIn("R9", probs[0])
        self.assertIn("band MAINS", probs[0])

    def test_rules_file(self):
        text = rules.build(read_yaml(MAINS_DATA / "safety_rules.yaml"))
        self.assertIn("(constraint creepage (min 5.0mm))", text)
        self.assertIn("A.NetClass == 'MAINS' && B.NetClass == 'MAINS'", text)
        self.assertIn("# skipped MAINS-CHASSIS", text)
        self.assertEqual(rules.digest(text), rules.digest(text + "\n\n"))

    def test_build_fab_dru_uses_local_default(self):
        txt = rules.build_fab_dru()
        self.assertIn("track_width (min 0.3mm)", txt)
        self.assertIn("via_diameter (min 1.4mm)", txt)
        self.assertIn("via_drill (min 0.6mm)", txt)
        self.assertIn("edge_clearance (min 0.5mm)", txt)

    def test_nonzero_origin_and_unmapped_net(self):
        safety = read_yaml(MAINS_DATA / "safety_rules.yaml")
        frame = read_yaml(MAINS_DATA / "frame.yaml")
        frame["outline_mm"]["y0"] = 50.0
        for b in frame["bands"]:
            b["y"] = [b["y"][0] + 50.0, b["y"][1] + 50.0]
        brd = board.load(MAINS_PCB)
        brd.outline = (brd.outline[0], brd.outline[1] + 50.0, brd.outline[2], brd.outline[3] + 50.0)
        for fp in brd.footprints:
            for p in fp.pads:
                p.y += 50.0
        probs = domains.check(brd, frame, safety, load_nets(MAINS_DATA, safety))
        self.assertEqual(len(probs), 1, probs)
        self.assertIn("R9", probs[0])

        r9 = brd.by_ref()["R9"]
        for p in r9.pads:
            p.net = "UNMAPPED_NET_XYZ"
        from pcbgate.data import NetTable
        probs2 = domains.check(brd, frame, safety, NetTable([], {}))
        self.assertTrue(any("UNMAPPED_NET_XYZ" in p for p in probs2), probs2)


class Runner(unittest.TestCase):
    def test_mains_gates(self):
        with tempfile.TemporaryDirectory() as t:
            pcb = Path(t) / "mains_mini.kicad_pcb"
            shutil.copy(MAINS_PCB, pcb)
            res = {g.name: g for g in gates.run(MAINS_DATA, pcb=str(pcb), out_dir=t, cli="")}
            self.assertEqual(res["data"].status, "PASS")
            self.assertEqual(res["domains"].status, "FAIL")
            self.assertEqual(res["safety_rules"].status, "FAIL")  # no .kicad_dru yet
            pcb.with_suffix(".kicad_dru").write_text(rules.build(read_yaml(MAINS_DATA / "safety_rules.yaml")))
            res = {g.name: g for g in gates.run(MAINS_DATA, pcb=str(pcb), out_dir=t, cli="")}
            self.assertEqual(res["safety_rules"].status, "PASS")
            self.assertEqual(res["drc"].status, "SKIP")  # SKIP is never a pass
            self.assertTrue((Path(t) / "gates.md").exists())

    def test_drc_exception_fails_all_drc_gates(self):
        with tempfile.TemporaryDirectory() as t:
            pcb = Path(t) / "mains_mini.kicad_pcb"
            shutil.copy(MAINS_PCB, pcb)
            with patch("pcbgate.kicad.find_cli", return_value="kicad-cli"), \
                 patch("pcbgate.kicad.drc", side_effect=RuntimeError("boom")):
                res = {g.name: g for g in gates.run(MAINS_DATA, pcb=str(pcb), out_dir=t)}
                self.assertEqual(res["drc"].status, "FAIL")
                self.assertEqual(res["pin_pad_sync"].status, "FAIL")
                self.assertEqual(res["unrouted"].status, "FAIL")


if __name__ == "__main__":
    unittest.main()
