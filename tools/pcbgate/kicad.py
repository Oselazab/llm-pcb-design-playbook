"""Thin wrappers over kicad-cli (KiCad 8 or newer). Each returns parsed JSON or None if unavailable."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path


def find_cli(explicit: str | None = None) -> str | None:
    """None: look on PATH. An empty string: do not use kicad-cli."""
    if explicit is not None:
        return explicit or None
    return shutil.which("kicad-cli")


def _run(cmd: list[str], out: Path, timeout: int) -> dict:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if not out.exists():
        raise RuntimeError(f"{' '.join(cmd[:3])} wrote no report (exit {proc.returncode}): {proc.stderr.strip()[:400]}")
    return json.loads(out.read_text(encoding="utf-8"))


def erc(cli: str, sch: str, timeout: int = 600) -> dict:
    with tempfile.TemporaryDirectory() as t:
        out = Path(t) / "erc.json"
        return _run([cli, "sch", "erc", "--format", "json", "--severity-error", "-o", str(out), sch], out, timeout)


def drc(cli: str, pcb: str, timeout: int = 1800) -> dict:
    with tempfile.TemporaryDirectory() as t:
        out = Path(t) / "drc.json"
        return _run([cli, "pcb", "drc", "--format", "json", "--schematic-parity", "--severity-error",
                     "-o", str(out), pcb], out, timeout)


def erc_errors(report: dict) -> list:
    v = []
    for sheet in report.get("sheets", []):
        v += [x for x in sheet.get("violations", []) if x.get("severity", "error") == "error"]
    return v


def drc_split(report: dict) -> tuple[list, list, list]:
    """(violations, unconnected, schematic parity) at error severity."""
    err = lambda xs: [x for x in xs if x.get("severity", "error") == "error"]
    return (err(report.get("violations", [])), err(report.get("unconnected_items", [])),
            err(report.get("schematic_parity", [])))
