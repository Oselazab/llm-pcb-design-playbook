"""fab_drc.py: load fabrication design rules (user-supplied or local fab default).

Resolution order:
  1. Explicit path argument (if not None, "", or "default")
  2. Environment variable ROUTER_FAB_DRC (if not empty or "default")
  3. Built-in local fab default: templates/fab_drc_default.json

Supports both EasyEDA Pro design-rule JSON exports (Spacing/Physics/Other Spacing)
and simple flat JSON overrides (e.g. {"track_min_mm": 0.15, "via_d_mm": 0.45}).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_FAB_DRC = Path(__file__).resolve().parents[1] / "templates" / "fab_drc_default.json"


def _r4(val, fallback: float = 0.0) -> float:
    try:
        return round(float(val), 4)
    except (TypeError, ValueError):
        return fallback


def _pick_default_rule(group: dict) -> dict:
    if not group:
        return {}
    for v in group.values():
        if isinstance(v, dict) and v.get("isSetDefault"):
            return v
    for v in group.values():
        if isinstance(v, dict):
            return v
    return {}


def _matrix_lookup(rule: dict) -> dict[tuple[str, str], float]:
    rows = rule.get("row") or []
    cols = rule.get("column") or []
    content = ((rule.get("tables") or {}).get("1") or {}).get("content") or []
    out: dict[tuple[str, str], float] = {}
    for ri, rname in enumerate(rows):
        if ri >= len(content):
            break
        row_vals = content[ri]
        for ci, cname in enumerate(cols):
            if ci >= len(row_vals):
                break
            val = _r4(row_vals[ci])
            out[(rname, cname)] = val
            out[(cname, rname)] = val
    return out


def _parse_easyeda_drc(data: dict, source: str) -> dict:
    sp_rule = _pick_default_rule((data.get("Spacing") or {}).get("Safe Spacing") or {})
    mat = _matrix_lookup(sp_rule)

    trk_rule = _pick_default_rule((data.get("Physics") or {}).get("Track") or {})
    trk_form = (((trk_rule.get("form") or {}).get("data") or {}).get("1") or {})
    track_min = _r4(trk_form.get("minValue"), 0.2)
    track_def = _r4(trk_form.get("defaultValue"), track_min)

    via_form = (((data.get("Physics") or {}).get("Via Size") or {}).get("viaSize") or {}).get("form") or {}
    via_d = _r4(via_form.get("viaOuterdiameterDefault") or via_form.get("viaOuterdiameterMin"), 0.45)
    via_drill = _r4(via_form.get("viaInnerdiameterDefault") or via_form.get("viaInnerdiameterMin"), 0.25)

    other = (((data.get("Spacing") or {}).get("Other Spacing") or {}).get("otherClearance") or {}).get("form") or {}
    hole_to_hole = _r4(other.get("hole2Hole"), 0.3)

    t2t = mat.get(("Track", "Track"), 0.2)
    t2outline = mat.get(("Track", "Board Outline"), 0.3)

    return {
        "source": source,
        "track_min_mm": track_min,
        "track_default_mm": track_def,
        "via_d_mm": via_d,
        "via_drill_mm": via_drill,
        "base_clearance_mm": t2t,
        "edge_keepout_mm": t2outline,
        "hole_to_hole_mm": hole_to_hole,
        "spacing": {
            "track_to_track": t2t,
            "track_to_smd": mat.get(("Track", "SMD Pad"), t2t),
            "track_to_th": mat.get(("Track", "TH Pad"), t2t),
            "track_to_via": mat.get(("Track", "Via"), t2t),
            "via_to_via": mat.get(("Via", "Via"), t2t),
            "via_to_smd": mat.get(("Via", "SMD Pad"), t2t),
            "via_to_th": mat.get(("Via", "TH Pad"), t2t),
            "track_to_zone": mat.get(("Track", "Copper/Plane Zone"), t2t),
            "track_to_outline": t2outline,
        },
    }


def load_fab_drc(path: str | Path | None = None) -> dict:
    """Load and normalize a fab DRC profile, falling back to templates/fab_drc_default.json."""
    chosen = path if path not in (None, "", "default") else os.environ.get("ROUTER_FAB_DRC")
    if chosen in (None, "", "default"):
        p = DEFAULT_FAB_DRC
    else:
        p = Path(chosen)
        if not p.is_absolute() and not p.exists():
            rel = Path(__file__).resolve().parent / p
            if rel.exists():
                p = rel
    if not p.exists():
        raise FileNotFoundError(f"fab DRC file not found: {p}")

    data = json.loads(p.read_text(encoding="utf-8"))
    if "Spacing" in data and "Physics" in data:
        return _parse_easyeda_drc(data, str(p))

    base = _parse_easyeda_drc(json.loads(DEFAULT_FAB_DRC.read_text(encoding="utf-8")), str(DEFAULT_FAB_DRC))
    merged = dict(base)
    for k in ("track_min_mm", "track_default_mm", "via_d_mm", "via_drill_mm",
              "base_clearance_mm", "edge_keepout_mm", "hole_to_hole_mm"):
        if k in data and data[k] is not None:
            merged[k] = _r4(data[k], merged[k])
    if isinstance(data.get("spacing"), dict):
        sp = dict(base["spacing"])
        for sk, sv in data["spacing"].items():
            if sv is not None:
                sp[sk] = _r4(sv, sp.get(sk, merged["base_clearance_mm"]))
        merged["spacing"] = sp
    merged["source"] = str(p)
    return merged
