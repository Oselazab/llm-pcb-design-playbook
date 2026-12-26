"""check_clearance.py: exact (shapely) clearance check of a router output against the board geometry.
usage: python check_clearance.py geom_exits.json plan.json route_out.json [gated_out.json]
Every new track/via is checked against all copper of other nets: pads, existing tracks/vias, keepouts, pad_clr_overrides,
and the other new items. Zone fills do not count, because they are refilled at write-back. Then the pads of every planned
net must be joined by the copper that is left; nets that are not go to "failed" as open.
Clearance is max(own, other, pad_override) from the plan's .kicad_pro classes, the plan's per-net clr, and
pad_clr_overrides. Exit items that are already in the geometry file are skipped as duplicates during checking,
but dropped together with the rest of their net if that net fails the gate."""
from __future__ import annotations

import fnmatch
import json
import sys
from pathlib import Path

from connect_check import islands
from rcfg import CFG  # board-specific constants: config.yaml
from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree


def _poly(pts):
    p = Polygon(pts)
    return p if p.is_valid else p.buffer(0)


def build_clearance_fn(geom: dict, plan: dict):
    """Return (clr_fn, max_clr_mm) using .kicad_pro classes, plan per-net clr, and pad overrides."""
    pro = json.loads(Path(plan["pro"]).read_text(encoding="utf-8"))["net_settings"]
    cls_map = {c["name"]: c for c in pro["classes"]}
    base = float(plan.get("base_clr", CFG["clearance"]["base_mm"]))
    spec = {s["net"]: float(s.get("clr", base)) for s in plan.get("nets", [])}
    cache: dict[str, float] = {}

    def clr(n: str) -> float:
        if not n:
            return base
        if n not in cache:
            cname = "Default"
            for pat in (pro.get("netclass_patterns") or []):
                if fnmatch.fnmatchcase(n, pat["pattern"]):
                    cname = pat["netclass"]
                    break
            cache[n] = max(base, float(cls_map.get(cname, {}).get("clearance", base)), spec.get(n, 0.0))
        return cache[n]

    max_clr = max(
        [base, 0.5]
        + [float(c.get("clearance", base)) for c in cls_map.values()]
        + list(spec.values())
        + [float(o.get("clr", 0.0)) for o in geom.get("pad_clr_overrides", [])]
        + [float(p.get("clr", 0.0)) for p in geom.get("pads", [])]
    )
    return clr, max_clr


def load_static_items(geom: dict) -> list[tuple]:
    """Build static obstacle tuples: (geom, net, layers, is_new, label, extra_clr)."""
    all_layers = set(CFG["board"]["copper_layers"])
    area_prefix = CFG["domains"]["area_prefix"]
    pad_ovr = {(o["ref"], str(o["num"])): float(o["clr"]) for o in geom.get("pad_clr_overrides", [])}
    items = []

    for p in geom.get("pads", []):
        g = _poly(p["poly"]) if len(p.get("poly", [])) > 2 else Point(p["at"]).buffer(0.3)
        ls = all_layers if p.get("drill") else ({"F.Cu"} if p.get("side") == "top" else {"B.Cu"})
        extra = max(float(p.get("clr", 0.0)), pad_ovr.get((p.get("ref", ""), str(p.get("num", ""))), 0.0))
        items.append((g, p.get("net") or "", ls, False, f"pad {p.get('ref', '')}.{p.get('num', '')}", extra))

    for t in geom.get("tracks", []):
        items.append((LineString(t["pts"]).buffer(t["w"] / 2), t.get("net") or "", {t["layer"]}, False, "track", 0.0))

    for v in geom.get("vias", []):
        items.append((Point(v["at"]).buffer(v["d"] / 2), v.get("net") or "", all_layers, False, "via", 0.0))

    # Zone fills are left out: the write-back refills every zone around the new copper. A plane cut in pieces is caught
    # afterwards by the DRC gate and plane_gate.py.
    for k in geom.get("keepouts", []):
        if (k.get("name") or "").startswith(area_prefix):
            continue
        if len(k.get("outline", [])) > 2:
            items.append((_poly(k["outline"]), None, set(k.get("layers") or []) & all_layers or all_layers,
                          False, ("via keepout " if k.get("vias_only") else "keepout ") + str(k.get("name")), 0.0))
    return items


def check_clearance(geom: dict, plan: dict, route_out: dict) -> tuple[list[tuple], list[str], int]:
    """Run exact shapely clearance checks on new tracks and vias. A violation is (shortfall, net, other net, item, other item,
    [x, y], the new track or via itself)."""
    clr, max_clr = build_clearance_fn(geom, plan)
    all_layers = set(CFG["board"]["copper_layers"])
    items = load_static_items(geom)
    n_old = len(items)

    for t in route_out.get("tracks", []):
        if t.get("exit"):
            continue
        items.append((LineString([t["a"], t["b"]]).buffer(t["w"] / 2), t["net"], {t["layer"]}, True, "new track", 0.0, t))
    for v in route_out.get("vias", []):
        if v.get("exit"):
            continue
        items.append((Point(v["at"]).buffer(v["d"] / 2), v["net"], all_layers, True, "new via", 0.0, v))

    tree = STRtree([i[0] for i in items])
    viol = []
    seen = set()
    for a in range(n_old, len(items)):
        g, n, ls, _, lab, ex1, src = items[a]
        for b in tree.query(g.buffer(max_clr)):
            if b == a or (b, a) in seen:
                continue
            g2, n2, ls2, _, lab2, ex2 = items[b][:6]
            if n2 == n or not (ls & ls2) or (lab2.startswith("via keepout ") and lab != "new via"):
                continue
            need = max(clr(n), clr(n2), ex1, ex2) if n2 is not None else max(clr(n), ex1, ex2)
            d = g.distance(g2)
            if d < need - 0.0005:                         # KiCad's own DRC tolerance
                seen.add((a, b))
                viol.append((round(need - d, 3), n, n2, lab, lab2, [round(c, 2) for c in g.centroid.coords[0]], src))
    viol.sort(key=lambda v: v[0], reverse=True)
    nets = sorted({v[1] for v in viol})
    return viol, nets, len(items) - n_old


def gate_output(route_out: dict, bad_nets: set[str]) -> dict:
    """Return a copy of route_out with all tracks/vias (including exit stubs) of bad_nets removed."""
    gated = dict(route_out)
    gated["tracks"] = [t for t in route_out.get("tracks", []) if t["net"] not in bad_nets]
    gated["vias"] = [v for v in route_out.get("vias", []) if v["net"] not in bad_nets]
    gated["failed"] = dict(route_out.get("failed", {}))
    gated["failed"].update({n: "dropped (exact clearance)" for n in bad_nets})
    return gated


def open_nets(geom: dict, plan: dict, route_out: dict) -> dict[str, int]:
    """Planned nets whose pads the final copper does not join, with their island count. "Routed" is only true without them."""
    new = dict(geom, tracks=geom["tracks"] + [dict(net=t["net"], layer=t["layer"], pts=[t["a"], t["b"]], w=t["w"]) for t in route_out["tracks"]],
               vias=geom["vias"] + route_out["vias"])
    nets = {n["net"] for n in plan["nets"]}
    return {n: len(c) for n, c in islands(new, nets).items()}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    geom = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    plan = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    out = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
    viol, nets, n_new = check_clearance(geom, plan, out)
    print("new items", n_new, "violations", len(viol), "worst shortfall mm", viol[0][0] if viol else 0, "nets involved", len(nets))
    for v in viol[:25]:
        print(" ", v[:6])
    Path(argv[2][:-5] + "_drc.json").write_text(json.dumps(dict(violations=viol, nets=nets), indent=1), encoding="utf-8")
    if len(argv) > 3:
        bad = {v[1] for v in viol}
        gated = gate_output(out, bad)
        still_open = open_nets(geom, plan, gated)
        for n, k in still_open.items():
            gated["failed"].setdefault(n, f"open ({k} islands)")
        Path(argv[3]).write_text(json.dumps(gated), encoding="utf-8")
        print("gated output", argv[3], "dropped nets", sorted(bad))
        print("connected", len(plan["nets"]) - len(still_open), "of", len(plan["nets"]), "planned nets; open", sorted(still_open))


if __name__ == "__main__":
    main()
