"""nudge_parts.py: heatmap-driven automatic component nudger (CPU + Shapely).
usage: python nudge_parts.py geom.json heatmap.json moves.json [--placement-rules placement_rules.csv]

Reads congestion hotspots from PathFinder's _heatmap.json, identifies movable 2-pad passives inside
those hotspots, and searches a local 0.25 mm grid for collision-free sites that:
  1. Move the part out of the congestion hotspot (maximize clearance from hotspot centers), and
  2. Strictly obey placement_rules.csv max_mm limits to the part's owner_part / owner_pins.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path

from rcfg import CFG
from shapely.affinity import translate
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

PASSIVE_RE = re.compile(r"^(R|C|L|FB|D)\d+", re.I)


def _poly(pts):
    p = Polygon(pts)
    return p if p.is_valid else p.buffer(0)


def _pad_geom(p):
    if len(p.get("poly", [])) > 2:
        return _poly(p["poly"])
    return Point(p["at"]).buffer(0.35)


def _load_rules(path: str | Path | None) -> dict[str, dict]:
    if not path or not Path(path).exists():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {r["ref"]: r for r in csv.DictReader(f) if r.get("ref")}


def nudge_parts(
    geom: dict,
    heatmap: dict,
    rules_by_ref: dict[str, dict] | None = None,
    grid_step: float = 0.25,
    search_radius: float = 3.0,
    clr_mm: float | None = None,
) -> dict:
    """Compute collision-free, placement-rule-safe nudges for passives inside congestion hotspots."""
    rules_by_ref = rules_by_ref or {}
    clr = float(clr_mm if clr_mm is not None else CFG["clearance"]["base_mm"])
    edge_clr = float(CFG["board"]["edge_keepout_mm"])
    fix_re = re.compile(CFG["nets"]["fixed_regex"])
    gnd_nets = set(CFG["nets"].get("ground_nets", ["GND"]))

    hotspots = [box(*h["bbox"]) for h in heatmap.get("hotspots", []) if len(h.get("bbox", [])) == 4]
    if not hotspots:
        return {"moves": [], "hotspots_checked": 0}

    parts = {p["ref"]: p for p in geom.get("parts", [])}
    pads_by_ref: dict[str, list[dict]] = {}
    for p in geom.get("pads", []):
        pads_by_ref.setdefault(p["ref"], []).append(p)

    # Board boundary from bbox or pads
    bx0, by0, bx1, by1 = CFG["board"]["bbox"]
    board_ok = box(bx0, by0, bx1, by1).buffer(-edge_clr)

    # Keepouts (excluding domain markers)
    area_prefix = CFG["domains"]["area_prefix"]
    keepouts = [
        _poly(k["outline"])
        for k in geom.get("keepouts", [])
        if not (k.get("name") or "").startswith(area_prefix) and len(k.get("outline", [])) > 2
    ]

    # Identify candidate 2-pad passives touching any hotspot
    candidates = []
    for ref, part in sorted(parts.items()):
        if not PASSIVE_RE.match(ref):
            continue
        ps = pads_by_ref.get(ref, [])
        if len(ps) != 2:
            continue
        rule = rules_by_ref.get(ref, {})
        if rule.get("locked", "").lower() in ("yes", "true", "1") or rule.get("kind") in ("locked", "frame", "dnp"):
            continue
        if any(p.get("net") and p["net"] not in gnd_nets and fix_re.search(p["net"]) for p in ps):
            continue
        p_geom = unary_union([_pad_geom(p) for p in ps]).envelope.buffer(0.15)
        hit = [h for h in hotspots if p_geom.intersects(h)]
        if hit:
            candidates.append((ref, part, ps, p_geom, hit[0]))

    moves = []
    moved_geoms: list[tuple[str, Polygon]] = []

    for ref, part, ps, orig_geom, hotspot in candidates:
        side = part.get("side", "top")
        # Build static obstacle tree for this part's side (excluding self, including already-moved parts)
        obs = list(keepouts)
        for oref, ops in pads_by_ref.items():
            if oref == ref:
                continue
            for op in ops:
                if op.get("side") in (side, "both"):
                    obs.append(_pad_geom(op))
        for mref, mg in moved_geoms:
            if mref != ref and parts.get(mref, {}).get("side", "top") == side:
                obs.append(mg)
        for v in geom.get("vias", []):
            obs.append(Point(v["at"]).buffer(v["d"] / 2))
        tree = STRtree(obs) if obs else None

        # Placement rule constraint: distance to owner_part / owner_pins
        rule = rules_by_ref.get(ref, {})
        owner_pads = []
        max_mm = None
        if rule.get("owner_part") and rule.get("max_mm"):
            try:
                max_mm = float(rule["max_mm"])
                wanted = set((rule.get("owner_pins") or "").split())
                owner_pads = [
                    op for op in pads_by_ref.get(rule["owner_part"], [])
                    if not wanted or str(op["num"]) in wanted
                ]
            except ValueError:
                max_mm = None

        hx, hy = hotspot.centroid.x, hotspot.centroid.y
        cx, cy = part["at"][0], part["at"][1]
        best = None
        steps = int(round(search_radius / grid_step))

        for ix in range(-steps, steps + 1):
            for iy in range(-steps, steps + 1):
                if ix == 0 and iy == 0:
                    continue
                dx, dy = ix * grid_step, iy * grid_step
                if math.hypot(dx, dy) > search_radius + 1e-6:
                    continue
                cand_geom = translate(orig_geom, xoff=dx, yoff=dy)
                if not board_ok.contains(cand_geom):
                    continue
                if tree is not None:
                    blocked = False
                    for idx in tree.query(cand_geom.buffer(clr)):
                        if cand_geom.distance(obs[idx]) < clr - 1e-4:
                            blocked = True
                            break
                    if blocked:
                        continue

                # Check placement rule max_mm
                owner_dist = None
                if owner_pads and max_mm is not None:
                    new_pads = [(p["at"][0] + dx, p["at"][1] + dy) for p in ps]
                    owner_dist = min(
                        math.hypot(nx - op["at"][0], ny - op["at"][1])
                        for nx, ny in new_pads
                        for op in owner_pads
                    )
                    if owner_dist > max_mm + 1e-6:
                        continue

                # Score: maximize distance away from hotspot center, tie-break by smaller move
                hot_dist = math.hypot((cx + dx) - hx, (cy + dy) - hy)
                move_dist = math.hypot(dx, dy)
                score = hot_dist - 0.15 * move_dist
                if best is None or score > best[0]:
                    best = (score, dx, dy, owner_dist, cand_geom)

        if best is not None:
            _, dx, dy, owner_dist, cand_geom = best
            moved_geoms.append((ref, cand_geom))
            moves.append({
                "ref": ref,
                "side": side,
                "from": [round(cx, 4), round(cy, 4)],
                "to": [round(cx + dx, 4), round(cy + dy, 4)],
                "delta": [round(dx, 4), round(dy, 4)],
                "rot": part.get("rot", 0.0),
                "owner_dist_mm": round(owner_dist, 3) if owner_dist is not None else None,
                "max_mm": max_mm,
                "reason": f"nudged out of hotspot ({round(hx, 2)}, {round(hy, 2)})",
            })

    return {"moves": moves, "hotspots_checked": len(hotspots)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Heatmap-driven automatic component nudger")
    ap.add_argument("geom")
    ap.add_argument("heatmap")
    ap.add_argument("moves_out")
    ap.add_argument("--placement-rules", default=None)
    ap.add_argument("--grid", type=float, default=0.25)
    ap.add_argument("--radius", type=float, default=3.0)
    args = ap.parse_args(argv)

    geom = json.loads(Path(args.geom).read_text(encoding="utf-8"))
    heatmap = json.loads(Path(args.heatmap).read_text(encoding="utf-8"))
    rules = _load_rules(args.placement_rules)
    res = nudge_parts(geom, heatmap, rules_by_ref=rules, grid_step=args.grid, search_radius=args.radius)
    Path(args.moves_out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"nudge_parts: {len(res['moves'])} moves from {res['hotspots_checked']} hotspots")


if __name__ == "__main__":
    main()
