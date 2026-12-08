"""Writes the small test boards used by the tests and the worked example.

They are minimal .kicad_pcb files: enough for pcbgate's parser (footprints,
pads, nets, outline). They are not complete KiCad projects.
Run: python tests/make_fixtures.py
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (ref, value, lib_id, x, y, rot, layer, attrs, [(pad, dx, dy, net)], extra_props)
SENSOR = [
    ("J1", "USB_C_Power", "Connector_USB:USB_C_Receptacle_GCT_USB4125", 5, 15, 90, "F.Cu", "smd",
     [("A4", -1.5, 0, "VBUS"), ("A1", 1.5, 0, "GND"), ("A6", -0.5, 0, "USB_DP"), ("A7", 0.5, 0, "USB_DN")], {}),
    ("D1", "ESD", "Package_TO_SOT_SMD:SOT-23", 9, 15, 0, "F.Cu", "smd",
     [("1", -0.95, 1.1, "USB_DP"), ("2", 0.95, 1.1, "USB_DN"), ("3", 0, -1.1, "GND")], {}),
    ("U1", "LDO_3V3", "Package_TO_SOT_SMD:SOT-23-5", 14, 8, 0, "F.Cu", "smd",
     [("1", -0.95, 1.3, "VBUS"), ("2", 0, 1.3, "GND"), ("3", 0.95, 1.3, "VBUS"), ("5", -0.95, -1.3, "+3V3")], {}),
    ("C1", "10u", "Capacitor_SMD:C_0805_2012Metric", 12, 11, 0, "F.Cu", "smd",
     [("1", -0.95, 0, "VBUS"), ("2", 0.95, 0, "GND")], {}),
    ("C2", "1u", "Capacitor_SMD:C_0603_1608Metric", 12.5, 4.5, 0, "F.Cu", "smd",
     [("1", -0.8, 0, "+3V3"), ("2", 0.8, 0, "GND")], {}),
    ("U2", "MCU", "Package_DFN_QFN:QFN-20-1EP_4x4mm_P0.5mm_EP2.5x2.5mm", 25, 15, 0, "F.Cu", "smd",
     [("1", -2, -1, "+3V3"), ("5", -2, 1, "GND"), ("8", -0.5, 2, "XIN"), ("9", 0.5, 2, "XOUT"),
      ("11", 2, 1, "+3V3"), ("15", 2, -1, "SDA"), ("16", 1, -2, "USB_DP"), ("17", 0, -2, "USB_DN")], {}),
    ("C3", "100n", "Capacitor_SMD:C_0402_1005Metric", 22, 13.6, 90, "F.Cu", "smd",
     [("1", -0.5, 0, "+3V3"), ("2", 0.5, 0, "GND")], {}),
    # C4 serves U2 pin 11 but sits too far away: the placement gate must catch it.
    ("C4", "100n", "Capacitor_SMD:C_0402_1005Metric", 32, 18, 0, "F.Cu", "smd",
     [("1", -0.5, 0, "+3V3"), ("2", 0.5, 0, "GND")], {}),
    ("Y1", "16MHz", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm", 25, 22, 0, "F.Cu", "smd",
     [("1", -1.1, 0.8, "XIN"), ("3", 1.1, -0.8, "XOUT"), ("2", 1.1, 0.8, "GND"), ("4", -1.1, -0.8, "GND")], {}),
    ("C5", "12p", "Capacitor_SMD:C_0402_1005Metric", 23, 23.5, 90, "F.Cu", "smd",
     [("1", -0.5, 0, "XIN"), ("2", 0.5, 0, "GND")], {}),
    ("C6", "12p", "Capacitor_SMD:C_0402_1005Metric", 27, 21.7, 90, "F.Cu", "smd",
     [("1", -0.5, 0, "XOUT"), ("2", 0.5, 0, "GND")], {}),
    ("R1", "4k7", "Resistor_SMD:R_0402_1005Metric", 28, 11, 0, "F.Cu", "smd",
     [("1", -0.5, 0, "+3V3"), ("2", 0.5, 0, "SDA")], {}),
    ("U3", "TEMP_SENSOR", "Package_SON:WSON-6_1.5x1.5mm_P0.5mm", 35, 8, 0, "F.Cu", "smd",
     [("1", -0.6, -0.5, "SDA"), ("2", -0.6, 0.5, "GND"), ("5", 0.6, 0, "+3V3")], {}),
    ("C7", "100n", "Capacitor_SMD:C_0402_1005Metric", 36.5, 9.5, 0, "F.Cu", "smd",
     [("1", -0.5, 0, "+3V3"), ("2", 0.5, 0, "GND")], {}),
    ("R2", "DNP", "Resistor_SMD:R_0402_1005Metric", 30, 25, 0, "F.Cu", "smd dnp",
     [("1", -0.5, 0, "SDA"), ("2", 0.5, 0, "GND")], {}),
]

MAINS = [
    ("J1", "AC_IN", "TerminalBlock:TB_2P", 10, 5, 0, "F.Cu", "through_hole",
     [("1", -2.5, 0, "AC_L"), ("2", 2.5, 0, "AC_N")], {}),
    ("PS1", "ACDC", "Converter_ACDC:Module_4P", 20, 14, 0, "F.Cu", "through_hole",
     [("1", -5, -6, "AC_L"), ("2", 5, -6, "AC_N"), ("3", -5, 6, "+5V"), ("4", 5, 6, "GND")], {}),
    ("C1", "10u", "Capacitor_SMD:C_0805_2012Metric", 20, 26, 0, "F.Cu", "smd",
     [("1", -0.95, 0, "+5V"), ("2", 0.95, 0, "GND")], {}),
    # R9 is a SELV part placed in the mains band: the domain gate must catch it.
    ("R9", "10k", "Resistor_SMD:R_0402_1005Metric", 30, 6, 0, "F.Cu", "smd",
     [("1", -0.5, 0, "+5V"), ("2", 0.5, 0, "GND")], {}),
]


def fmt(x):
    return f"{x:g}"


def board(parts, w, h, ox=100, oy=100):
    nets = sorted({n for p in parts for (_, _, _, n) in p[8]})
    code = {n: i + 1 for i, n in enumerate(nets)}
    out = ['(kicad_pcb (version 20240108) (generator "pcbgate_fixture")',
           '  (general (thickness 1.6))',
           '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))',
           '  (net 0 "")']
    out += [f'  (net {code[n]} "{n}")' for n in nets]
    for ref, val, lib, x, y, rot, layer, attrs, pads, props in parts:
        out.append(f'  (footprint "{lib}" (layer "{layer}") (at {fmt(ox + x)} {fmt(oy + y)}{" " + fmt(rot) if rot else ""})')
        out.append(f'    (property "Reference" "{ref}" (at 0 -2 0) (layer "F.SilkS"))')
        out.append(f'    (property "Value" "{val}" (at 0 2 0) (layer "F.Fab"))')
        for k, v in props.items():
            out.append(f'    (property "{k}" "{v}" (at 0 0 0) (layer "F.Fab"))')
        out.append(f'    (attr {attrs})')
        for num, dx, dy, net in pads:
            kind = "thru_hole circle" if attrs.startswith("through") else "smd rect"
            out.append(f'    (pad "{num}" {kind} (at {fmt(dx)} {fmt(dy)}{" " + fmt(rot) if rot else ""}) (size 0.6 0.6) '
                       f'(layers "F.Cu") (net {code[net]} "{net}"))')
        out.append('  )')
    out.append(f'  (gr_rect (start {ox} {oy}) (end {ox + w} {oy + h}) (layer "Edge.Cuts") (stroke (width 0.1) (type default)))')
    out.append(')')
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    (ROOT / "examples/small_board/board").mkdir(parents=True, exist_ok=True)
    (ROOT / "examples/small_board/board/sensor_node.kicad_pcb").write_text(board(SENSOR, 40, 30))
    (ROOT / "tests/fixtures").mkdir(parents=True, exist_ok=True)
    (ROOT / "tests/fixtures/mains_mini.kicad_pcb").write_text(board(MAINS, 40, 40))
    print("fixtures written")
