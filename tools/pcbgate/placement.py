"""Placement rules table: generate it from the board's nets, and measure it on a placed board."""
from __future__ import annotations

import re
from pathlib import Path

from .board import Board, pad_distance
from .data import NetTable, read_csv

FIELDS = ["ref", "value", "fitted", "block", "owner_part", "owner_pins", "nets", "kind",
          "max_mm", "measured_mm", "status", "locked", "rule_text"]

_UNIT = {"": 1.0, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3}


def cap_farads(value: str) -> float | None:
    """'100n', '0.1uF', '4u7', '22 µF 25V', '1F' -> farads. None if not a capacitance."""
    v = value.strip().replace(" ", "")
    m = re.match(r"^(\d+(?:\.\d+)?)([pnuµm])(\d*)F?", v, re.I)
    if not m:
        m = re.match(r"^(\d+(?:\.\d+)?)()(\d*)F(?![A-Za-z])", v, re.I)
    if not m:
        return None
    if "." in m.group(1) and m.group(3):
        return None
    num = float(m.group(1) + ("." + m.group(3) if m.group(3) else ""))
    unit = m.group(2)
    return num * _UNIT[unit.lower() if unit != "µ" else "µ"]


def _prefix(ref: str) -> str:
    m = re.match(r"^[A-Za-z_]+", ref)
    return (m.group(0) if m else "").upper()


def classify(fp, nets: NetTable, owner_ref: str) -> str:
    """Pick a rule kind for a 2-pad part. A starting guess; overrides settle the rest."""
    p = _prefix(fp.ref)
    roles = [nets.role(pd.net) for pd in fp.pads]
    owner_is_conn = _prefix(owner_ref).startswith("J")
    if p.startswith("C"):
        f = cap_farads(fp.value)
        if "ground" in roles and "supply" in roles:
            if f is None:
                return ""
            if f <= 0.1e-6 + 1e-12:
                return "decoupling_hf"
            if f <= 10e-6 + 1e-12:
                return "decoupling_mid"
            return "bulk"
        if _prefix(owner_ref).startswith("Y"):
            return "crystal_load"
        return "connector_filter" if owner_is_conn else "filter_c0g"
    if p.startswith("L") and "switch" in roles:
        return "switch_inductor"
    if p.startswith("D") and owner_is_conn:
        return "connector_protection"
    if p.startswith("R"):
        if "supply" in roles:
            return "pullup_strap"
        return "connector_filter" if owner_is_conn else "signal_chain"
    return "connector_filter" if owner_is_conn else "signal_chain"


def generate(board: Board, nets: NetTable, kinds: list[dict], overrides: list[dict],
             owner_prefixes=("U", "J", "Y", "Q", "IC", "MOD")) -> list[dict]:
    """Every-part table from the netlist. Rows without a single clear owner get status NEEDS_OVERRIDE."""
    limits = {k["kind"]: k["max_mm"] for k in kinds}
    owners = [f for f in board.footprints if _prefix(f.ref).startswith(owner_prefixes)]
    pins_on_net: dict[str, list] = {}
    for o in owners:
        for pd in o.pads:
            if pd.net:
                pins_on_net.setdefault(pd.net, []).append((o.ref, pd.number))
    ovr = {r["ref"]: r for r in overrides}
    rows = []
    for fp in sorted(board.footprints, key=lambda f: f.ref):
        if fp in owners:
            continue
        sig_nets = [pd.net for pd in fp.pads if pd.net and nets.role(pd.net) != "ground"]
        cands: dict[str, set] = {}
        for n in sig_nets:
            for ref, pin in pins_on_net.get(n, []):
                cands.setdefault(ref, set()).add(pin)
        row = {"ref": fp.ref, "value": fp.value, "fitted": "no" if fp.dnp else "yes", "block": "",
               "nets": " ".join(sorted({pd.net for pd in fp.pads if pd.net})), "measured_mm": "", "locked": ""}
        cands = _prefer(fp, cands)
        if fp.dnp:
            row.update(kind="dnp", max_mm="n/a", status="DNP", owner_part="", owner_pins="", rule_text="")
        elif len(cands) == 1:
            owner, pins = next(iter(cands.items()))
            kind = classify(fp, nets, owner)
            if not kind:
                row.update(owner_part=owner, owner_pins=" ".join(sorted(pins, key=_natural)), kind="",
                           max_mm="", status="NEEDS_OVERRIDE", rule_text="could not classify part value")
            else:
                row.update(owner_part=owner, owner_pins=" ".join(sorted(pins, key=_natural)), kind=kind,
                           max_mm=limits.get(kind, ""), status="", rule_text="")
        else:
            row.update(owner_part="", owner_pins="", kind="", max_mm="",
                       status="NEEDS_OVERRIDE",
                       rule_text=("owner candidates: " + ", ".join(sorted(cands))) if cands else "no owner pin on its nets")
        if fp.ref in ovr:
            for k, v in ovr[fp.ref].items():
                if k in FIELDS and k != "ref" and v != "":
                    row[k] = v
            if row["status"] == "NEEDS_OVERRIDE":
                row["status"] = ""
            if row["kind"] and not row.get("max_mm"):
                row["max_mm"] = limits.get(row["kind"], "")
        rows.append(row)
    return rows


def _prefer(fp, cands: dict) -> dict:
    """Owner rules the netlist can settle: load caps belong to the crystal, protection to the connector."""
    p = _prefix(fp.ref)
    ys = {k: v for k, v in cands.items() if _prefix(k).startswith("Y")}
    js = {k: v for k, v in cands.items() if _prefix(k).startswith("J")}
    if p.startswith("C") and len(ys) == 1:
        return ys
    if p.startswith(("D", "TVS")) and len(js) == 1:
        return js
    return cands


def _natural(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def measure(board: Board, rows: list[dict], accepted: set[str]) -> list[dict]:
    """Fill measured_mm and status on each row: OK, PAST_LIMIT, ACCEPTED, MANUAL, MISSING, DNP."""
    fps = board.by_ref()
    out = []
    for r in rows:
        r = dict(r)
        fp, owner = fps.get(r["ref"]), fps.get(r.get("owner_part", ""))
        if r.get("fitted", "yes").lower() == "no" or r.get("kind") == "dnp":
            r["status"] = "DNP"
        elif r.get("locked", "").lower() in ("yes", "true", "1") or r.get("kind") in ("locked", "frame"):
            r["status"] = "LOCKED"
        elif fp is None:
            r["status"] = "MISSING"
        elif r.get("status") == "NEEDS_OVERRIDE":
            r["status"] = "NEEDS_OVERRIDE"
        elif not _num(r.get("max_mm")):
            r["status"] = "MANUAL"
        else:
            pins = r.get("owner_pins", "").split()
            targets = owner.pads_named(pins) if owner else []
            if not targets:
                r["status"] = "MANUAL"
            else:
                tnets = {t.net for t in targets if t.net}
                mine = [a for a in fp.pads if a.net in tnets] or fp.pads  # measure from the pad on the owner's net
                dist = min(pad_distance(a, b) for a in mine for b in targets)
                r["measured_mm"] = f"{dist:.2f}"
                if dist <= float(r["max_mm"]) + 1e-9:
                    r["status"] = "OK"
                else:
                    r["status"] = "ACCEPTED" if r["ref"] in accepted else "PAST_LIMIT"
        out.append(r)
    return out


def _num(s) -> bool:
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def load_accepted(data_dir: Path) -> set[str]:
    p = Path(data_dir) / "placement_accepted.csv"
    return {r["ref"] for r in read_csv(p)} if p.exists() else set()
