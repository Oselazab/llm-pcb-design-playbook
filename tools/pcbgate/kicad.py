"""Thin wrappers over kicad-cli (KiCad 10; 8 and 9 are untested). Each returns parsed JSON or None if unavailable."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

PARITY_CHECKS = ("net_conflict", "missing_footprint", "extra_footprint")   # switched off in the project = the gate is blind


def find_cli(explicit: str | None = None) -> str | None:
    """None: look on PATH. An empty string: do not use kicad-cli."""
    if explicit is not None:
        return explicit or None
    return shutil.which("kicad-cli")


def _run(cmd: list[str], out: Path, timeout: int) -> dict:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if not out.exists():
        raise RuntimeError(f"{' '.join(cmd[:3])} wrote no report (exit {proc.returncode}): {proc.stderr.strip()[:400]}")
    report = json.loads(out.read_text(encoding="utf-8"))
    report["cli_output"] = f"{proc.stdout}\n{proc.stderr}"
    return report


def erc(cli: str, sch: str, timeout: int = 600) -> dict:
    with tempfile.TemporaryDirectory() as t:
        out = Path(t) / "erc.json"
        return _run([cli, "sch", "erc", "--format", "json", "--severity-error", "-o", str(out), sch], out, timeout)


def drc(cli: str, pcb: str, timeout: int = 1800) -> dict:
    with tempfile.TemporaryDirectory() as t:
        out = Path(t) / "drc.json"
        return _run([cli, "pcb", "drc", "--format", "json", "--schematic-parity", "--severity-error", "--severity-warning",
                     "-o", str(out), pcb], out, timeout)


def erc_errors(report: dict) -> list:
    v = []
    for sheet in report.get("sheets", []):
        v += [x for x in sheet.get("violations", []) if x.get("severity", "error") == "error"]
    return v


def drc_split(report: dict) -> tuple[list, list, list]:
    """(violations, unconnected, schematic parity). Violations and unconnected items count at error severity. Parity items
    count at any severity, because KiCad's own default for a missing part or a net conflict is only a warning."""
    err = lambda xs: [x for x in xs if x.get("severity", "error") == "error"]
    return (err(report.get("violations", [])), err(report.get("unconnected_items", [])),
            list(report.get("schematic_parity", [])))


def parity_blind(report: dict) -> list[str]:
    """Reasons why an empty parity list proves nothing: KiCad could not read the schematic, or the checks are off."""
    out = []
    if "failed to fetch schematic netlist" in report.get("cli_output", "").lower():
        out.append("KiCad could not compare: <board name>.kicad_sch must lie next to the board and be fully annotated")
    off = {c.get("key") for c in report.get("ignored_checks", [])} & set(PARITY_CHECKS)
    if off:
        out.append(f"set to Ignore in the project's DRC severities: {sorted(off)}")
    return out
