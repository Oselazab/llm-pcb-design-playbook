"""The gate runner. Each gate gives PASS, FAIL or SKIP and a short detail list.

The LLM reads the report this writes, not the board. A SKIP is not a pass:
the run as a whole passes only when every gate that applies passes.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import board as boardmod, domains, footprints, kicad, lint, placement, rules
from .data import load_nets, read_csv, read_yaml, write_csv


@dataclass
class Gate:
    name: str
    condition: str
    status: str = "SKIP"
    value: str = ""
    details: list = field(default_factory=list)


def run(data_dir, pcb=None, sch=None, cli=None, out_dir=None, only=None) -> list[Gate]:
    d = Path(data_dir)
    out = Path(out_dir or d / "reports")
    out.mkdir(parents=True, exist_ok=True)
    gates: list[Gate] = []

    def add(g: Gate):
        if only is None or g.name in only:
            gates.append(g)
        return g

    g = add(Gate("data", "data files consistent: 0 problems"))
    probs = lint.run(d)
    g.status, g.value, g.details = ("PASS" if not probs else "FAIL"), str(len(probs)), probs
    if probs:
        for g2 in ("erc", "pin_pad_sync", "footprints", "domains", "placement", "drc", "unrouted", "safety_rules"):
            add(Gate(g2, "", "SKIP", "", ["data gate failed; fix it first"]))
        return _finish(gates, out)

    req = read_yaml(d / "requirements.yaml")
    frame = read_yaml(d / "frame.yaml")
    safety = read_yaml(d / "safety_rules.yaml") if (d / "safety_rules.yaml").exists() else {}
    mains = bool((req.get("safety") or {}).get("mains_on_board"))
    nets = load_nets(d, safety)
    cli = kicad.find_cli(cli)
    brd = boardmod.load(pcb) if pcb else None

    g = add(Gate("erc", "ERC errors = 0"))
    if sch and cli:
        try:
            errs = kicad.erc_errors(kicad.erc(cli, sch))
            g.status, g.value = ("PASS" if not errs else "FAIL"), str(len(errs))
            g.details = [e.get("description", "") for e in errs[:50]]
        except Exception as e:  # noqa: BLE001
            g.status, g.details = "FAIL", [f"kicad-cli erc failed: {e}"]
    else:
        g.details = ["needs --sch and kicad-cli"]

    viol = unconn = parity = None
    blind: list[str] = []
    if pcb and cli:
        try:
            report = kicad.drc(cli, pcb)
            viol, unconn, parity = kicad.drc_split(report)
            blind = kicad.parity_blind(report)
        except Exception as e:  # noqa: BLE001
            err = [{"description": f"kicad-cli drc failed: {e}"}]
            viol, unconn, parity = err, err, err
    for name, cond, items in (("pin_pad_sync", "schematic/board mismatches = 0", parity),
                              ("drc", "DRC errors (excluding unrouted) = 0", viol),
                              ("unrouted", "unrouted connections = 0", unconn)):
        g = add(Gate(name, cond))
        if items is None:
            g.details = ["needs --pcb and kicad-cli"]
        elif name == "pin_pad_sync" and blind and not items:
            no_sch = not sch and not Path(pcb).with_suffix(".kicad_sch").exists()
            g.status, g.details = "SKIP" if no_sch else "FAIL", blind
        else:
            g.status, g.value = ("PASS" if not items else "FAIL"), str(len(items))
            g.details = [i.get("description", str(i.get("type", ""))) for i in items[:50]]

    g = add(Gate("footprints", "footprints not VERIFIED = 0 (blocks fab export)"))
    if brd and (d / "footprints.csv").exists():
        probs = footprints.check(brd, read_csv(d / "footprints.csv"))
        g.status, g.value, g.details = ("PASS" if not probs else "FAIL"), str(len(probs)), probs
    else:
        g.details = ["needs --pcb and footprints.csv"]

    g = add(Gate("domains", "parts outside their domain band = 0"))
    if not mains and not frame.get("bands"):
        g.status, g.details = "PASS", ["no domain bands on this board"]
    elif brd:
        probs = domains.check(brd, frame, safety, nets)
        g.status, g.value, g.details = ("PASS" if not probs else "FAIL"), str(len(probs)), probs
    else:
        g.details = ["needs --pcb"]

    g = add(Gate("placement", "fitted parts past their limit, not on the accepted list = 0"))
    if brd and (d / "placement_rules.csv").exists():
        rows = placement.measure(brd, read_csv(d / "placement_rules.csv"), placement.load_accepted(d))
        write_csv(out / "placement_check.csv", rows, placement.FIELDS)
        bad = [r for r in rows if r["status"] in ("PAST_LIMIT", "MISSING", "NEEDS_OVERRIDE")]
        manual = [r for r in rows if r["status"] == "MANUAL"]
        g.status, g.value = ("PASS" if not bad else "FAIL"), str(len(bad))
        g.details = [f"{r['ref']}: {r['status']} {r.get('measured_mm', '')} mm > {r.get('max_mm')} mm to "
                     f"{r.get('owner_part')} pin {r.get('owner_pins')}" for r in bad]
        if manual:
            g.details.append(f"{len(manual)} rows need a manual check (see placement_check.csv, status MANUAL)")
    else:
        g.details = ["needs --pcb and placement_rules.csv"]

    g = add(Gate("safety_rules", "board's .kicad_dru matches safety_rules.yaml"))
    if not mains:
        g.status, g.details = "PASS", ["no mains section"]
    elif pcb:
        dru = Path(pcb).with_suffix(".kicad_dru")
        want = rules.build_for(d)
        if not dru.exists():
            g.status, g.details = "FAIL", [f"{dru.name} missing; run: pcbgate rules"]
        elif rules.digest(dru.read_text(encoding="utf-8")) != rules.digest(want):
            g.status, g.details = "FAIL", [f"{dru.name} differs from safety_rules.yaml (overwritten?); run: pcbgate rules"]
        else:
            g.status = "PASS"
            g.details = ["creepage and clearance themselves are judged by the drc gate"]
    else:
        g.details = ["needs --pcb"]
    return _finish(gates, out)


def _finish(gates, out: Path):
    lines = ["# Gate report", "", "| Gate | Pass condition | Status | Value |", "| --- | --- | --- | --- |"]
    for g in gates:
        lines.append(f"| {g.name} | {g.condition} | {g.status} | {g.value} |")
    for g in gates:
        if g.details:
            lines += ["", f"## {g.name}", ""] + [f"- {x}" for x in g.details[:50]]
            if len(g.details) > 50:
                lines.append(f"- ... {len(g.details) - 50} more")
    (out / "gates.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "gates.json").write_text(json.dumps([asdict(g) for g in gates], indent=2), encoding="utf-8")
    return gates
