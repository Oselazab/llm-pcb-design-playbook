"""Data lint: the project data files agree with each other before any board exists."""
from __future__ import annotations

from pathlib import Path

from .data import csv_header, read_csv, read_yaml

REQUIRED = ["requirements.yaml", "frame.yaml", "placement_rule_kinds.csv"]
SCHEMA_HEADERS = {
    "placement_rules.csv": ["ref", "value", "fitted", "block", "owner_part", "owner_pins", "nets", "kind",
                            "max_mm", "measured_mm", "status", "locked", "rule_text"],
    "footprints.csv": ["footprint", "pad_count", "symbol_pin_count", "source_doc", "source_page",
                       "body_outline", "height_mm", "status", "notes"],
    "nets.csv": ["net", "domain", "role", "notes"],
    "pinmap_verified.csv": ["ref", "mpn", "package", "pin_count", "datasheet", "page", "table",
                            "verified_by", "date", "status", "notes"],
}


def spacing_for(safety: dict, a: str, b: str) -> dict | None:
    sp = safety.get("spacing_mm") or {}
    return sp.get(f"{a}-{b}") or sp.get(f"{b}-{a}")


def run(data_dir: str | Path) -> list[str]:
    """Return a list of problems; empty means the data is consistent."""
    d = Path(data_dir)
    problems = []
    for name in REQUIRED:
        if not (d / name).exists():
            problems.append(f"missing {name}")
    for name, want in SCHEMA_HEADERS.items():
        p = d / name
        if p.exists():
            got = csv_header(p)
            if got != want:
                problems.append(f"{name}: header {got} does not match schema {want}")
    if problems:
        return problems

    req = read_yaml(d / "requirements.yaml")
    frame = read_yaml(d / "frame.yaml")
    mains = bool((req.get("safety") or {}).get("mains_on_board"))
    safety = read_yaml(d / "safety_rules.yaml") if (d / "safety_rules.yaml").exists() else {}
    if mains and not safety:
        problems.append("requirements say mains_on_board but safety_rules.yaml is missing")

    o = frame.get("outline_mm") or {}
    x0, y0, w, h = (float(o.get(k, 0)) for k in ("x0", "y0", "w", "h"))
    if w <= 0 or h <= 0:
        problems.append("frame.yaml: outline_mm w and h must be > 0")
    env = (req.get("envelope") or {}).get("board_max_mm") or [0, 0]
    if env and all(env) and (w > env[0] or h > env[1]):
        problems.append(f"frame outline {w}x{h} mm exceeds requirements envelope {env[0]}x{env[1]} mm")
    req_layers = (req.get("envelope") or {}).get("layers")
    frame_layers = (frame.get("stackup") or {}).get("layers")
    if req_layers and frame_layers and int(req_layers) != int(frame_layers):
        problems.append(f"layer count differs: requirements {req_layers}, frame {frame_layers}")

    # Bands: contiguous, inside the outline, barrier width from safety spacing.
    bands = frame.get("bands") or []
    domains = {dd["name"] for dd in (safety.get("domains") or [])}
    prev_end = y0
    for i, b in enumerate(bands):
        lo, hi = (float(v) for v in b["y"])
        if abs(lo - prev_end) > 1e-6:
            problems.append(f"band {b['domain']}: starts at {lo}, previous band ends at {prev_end}")
        if hi <= lo:
            problems.append(f"band {b['domain']}: empty or reversed range {b['y']}")
        prev_end = hi
        if b.get("keepout"):
            if 0 < i < len(bands) - 1:
                left, right = bands[i - 1]["domain"], bands[i + 1]["domain"]
                sp = spacing_for(safety, left, right)
                if sp is None:
                    problems.append(f"barrier {b['domain']}: no spacing_mm entry for {left}-{right}")
                else:
                    need = max(float(sp.get("creepage") or 0), float(sp.get("clearance") or 0))
                    if need <= 0:
                        problems.append(f"barrier {b['domain']}: spacing {left}-{right} is not set (0 mm)")
                    elif hi - lo + 1e-6 < need:
                        problems.append(f"barrier {b['domain']}: {hi - lo:.2f} mm wide, needs >= {need} mm ({left}-{right})")
            else:
                problems.append(f"barrier {b['domain']} is at the edge of the band list")
        elif domains and b["domain"] not in domains:
            problems.append(f"band {b['domain']}: not a domain in safety_rules.yaml")
    if bands and abs(prev_end - (y0 + h)) > 1e-6:
        problems.append(f"bands end at {prev_end}, outline ends at {y0 + h}")

    for hole in frame.get("holes") or []:
        hx, hy = (float(v) for v in hole["at"])
        r = float(hole.get("d", 0)) / 2
        if not (x0 + r <= hx <= x0 + w - r and y0 + r <= hy <= y0 + h - r):
            problems.append(f"hole {hole.get('ref')}: at {hole['at']} (d {hole.get('d')}) is not inside the outline")

    if (d / "nets.csv").exists() and domains:
        for r in read_csv(d / "nets.csv"):
            if r.get("domain") and r["domain"] not in domains:
                problems.append(f"nets.csv: net {r['net']} has unknown domain {r['domain']}")

    kinds = {r["kind"] for r in read_csv(d / "placement_rule_kinds.csv")}
    if (d / "placement_rules.csv").exists():
        for r in read_csv(d / "placement_rules.csv"):
            if r["kind"] and r["kind"] not in kinds:
                problems.append(f"placement_rules.csv: {r['ref']} has unknown kind {r['kind']}")
    return problems
