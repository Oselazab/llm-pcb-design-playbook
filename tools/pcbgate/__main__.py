"""Command line: python -m pcbgate <command> ...

  lint      DATA_DIR                          check the data files agree
  table     DATA_DIR --pcb B [-o CSV]         generate placement_rules.csv from the board's nets
  measure   DATA_DIR --pcb B                  measure placement_rules.csv on a placed board
  rules     DATA_DIR --pcb B                  write B's .kicad_dru from safety_rules.yaml + routing_order.yaml
  gates     DATA_DIR [--pcb B] [--sch S]      run every gate, write reports/gates.md and gates.json
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import board, gates, lint, placement, rules
from .data import load_nets, read_csv, read_yaml, write_csv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pcbgate", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["lint", "table", "measure", "rules", "gates"])
    ap.add_argument("data_dir")
    ap.add_argument("--pcb")
    ap.add_argument("--sch")
    ap.add_argument("--kicad-cli")
    ap.add_argument("-o", "--out")
    ap.add_argument("--only", nargs="*", help="run only these gates")
    a = ap.parse_args(argv)
    d = Path(a.data_dir)

    if a.command == "lint":
        probs = lint.run(d)
        print("\n".join(probs) if probs else "data OK")
        return 1 if probs else 0

    if a.command in ("table", "measure", "rules") and not a.pcb:
        ap.error(f"{a.command} needs --pcb")

    if a.command == "table":
        safety = read_yaml(d / "safety_rules.yaml") if (d / "safety_rules.yaml").exists() else {}
        ovr_p = d / "placement_overrides.csv"
        rows = placement.generate(board.load(a.pcb), load_nets(d, safety), read_csv(d / "placement_rule_kinds.csv"),
                                  read_csv(ovr_p) if ovr_p.exists() else [])
        out = a.out or d / "placement_rules.csv"
        write_csv(out, rows, placement.FIELDS)
        need = sum(r["status"] == "NEEDS_OVERRIDE" for r in rows)
        print(f"wrote {len(rows)} rows to {out}; {need} need an override in placement_overrides.csv")
        return 0

    if a.command == "measure":
        rows = placement.measure(board.load(a.pcb), read_csv(d / "placement_rules.csv"), placement.load_accepted(d))
        out = a.out or d / "reports" / "placement_check.csv"
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        write_csv(out, rows, placement.FIELDS)
        counts = {}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        print(f"wrote {out}: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        return 1 if counts.get("PAST_LIMIT") or counts.get("MISSING") else 0

    if a.command == "rules":
        text = rules.build_for(d)
        out = Path(a.out) if a.out else Path(a.pcb).with_suffix(".kicad_dru")
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
        return 0

    res = gates.run(d, a.pcb, a.sch, a.kicad_cli, a.out, set(a.only) if a.only else None)
    w = max(len(g.name) for g in res)
    for g in res:
        print(f"{g.name:<{w}}  {g.status:<4}  {g.value}")
    print(f"report: {Path(a.out or d / 'reports') / 'gates.md'}")
    return 0 if all(g.status == "PASS" for g in res) else 1


if __name__ == "__main__":
    sys.exit(main())
