"""smooth_routes.py: clearance-gated 2nd-pass trace smoother (45-degree octilinear or smooth curved bends).
usage: python smooth_routes.py geom_exits.json plan.json route_out.json route_smoothed.json [--mode auto|45|arc]

Takes the squiggly grid-router output (e.g. from pathfinder_gpu_fast.py or fastroute*) and:
  1. Collapses collinear segments and shortcuts grid staircases with exact Shapely clearance checks.
  2. Replaces sharp corners with smooth curved fillets (--mode arc/auto) or 45-degree chamfers (--mode 45).
Never modifies exit stubs or vias, never skips intermediate pads/vias, and never introduces a clearance violation.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from check_clearance import build_clearance_fn, load_static_items
from rcfg import CFG
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

BUCKET_MM = 2.0


def _qpt(pt) -> tuple[float, float]:
    return (round(float(pt[0]), 3), round(float(pt[1]), 3))


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _is_octilinear(a: tuple[float, float], b: tuple[float, float], tol: float = 0.01) -> bool:
    dx = abs(b[0] - a[0])
    dy = abs(b[1] - a[1])
    m = max(dx, dy)
    if m < 1e-6:
        return True
    return dx <= tol * m or dy <= tol * m or abs(dx - dy) <= tol * m


class ObstacleIndex:
    """Exact Shapely clearance checker combining static board items and dynamic routed items."""

    def __init__(self, geom: dict, plan: dict, route_out: dict):
        self.clr, self.max_clr = build_clearance_fn(geom, plan)
        self.all_layers = set(CFG["board"]["copper_layers"])
        self.static = load_static_items(geom)
        self.static_tree = STRtree([i[0] for i in self.static]) if self.static else None
        self.buckets: dict[tuple[int, int], list[dict]] = {}
        self.net_pins: dict[str, set[tuple[float, float]]] = {}

        for p in geom.get("pads", []):
            if p.get("net"):
                self.net_pins.setdefault(p["net"], set()).add(_qpt(p["at"]))
        for v in geom.get("vias", []):
            if v.get("net"):
                self.net_pins.setdefault(v["net"], set()).add(_qpt(v["at"]))
        for v in route_out.get("vias", []):
            if v.get("net"):
                self.net_pins.setdefault(v["net"], set()).add(_qpt(v["at"]))
            if not v.get("exit"):
                self.add_dynamic(Point(v["at"]).buffer(v["d"] / 2), v["net"], self.all_layers)

        for t in route_out.get("tracks", []):
            if not t.get("exit"):
                it = self.add_dynamic(LineString([t["a"], t["b"]]).buffer(t["w"] / 2), t["net"], {t["layer"]})
                t["_dyn"] = it

    def add_dynamic(self, geom, net: str, layers: set[str]) -> dict:
        it = {"g": geom, "net": net, "ls": layers, "alive": True}
        b = geom.bounds
        for cx in range(int(math.floor(b[0] / BUCKET_MM)) - 1, int(math.floor(b[2] / BUCKET_MM)) + 2):
            for cy in range(int(math.floor(b[1] / BUCKET_MM)) - 1, int(math.floor(b[3] / BUCKET_MM)) + 2):
                self.buckets.setdefault((cx, cy), []).append(it)
        return it

    def is_clear(self, pts: list[tuple[float, float]], width: float, net: str, layer: str) -> bool:
        if len(pts) < 2:
            return True
        clean = [pts[0]]
        for p in pts[1:]:
            if _dist(clean[-1], p) > 1e-6:
                clean.append(p)
        if len(clean) < 2:
            return True
        g = LineString(clean).buffer(width / 2)
        if g.is_empty:
            return True
        own_clr = self.clr(net)
        query_g = g.buffer(self.max_clr)

        if self.static_tree is not None:
            for idx in self.static_tree.query(query_g):
                g2, n2, ls2, _, _, ex2 = self.static[idx]
                if n2 == net or layer not in ls2:
                    continue
                need = max(own_clr, self.clr(n2), ex2) if n2 is not None else max(own_clr, ex2)
                if g.distance(g2) < need - 0.0005:
                    return False

        b = query_g.bounds
        seen = set()
        for cx in range(int(math.floor(b[0] / BUCKET_MM)), int(math.floor(b[2] / BUCKET_MM)) + 1):
            for cy in range(int(math.floor(b[1] / BUCKET_MM)), int(math.floor(b[3] / BUCKET_MM)) + 1):
                for it in self.buckets.get((cx, cy), ()):
                    iid = id(it)
                    if iid in seen or not it["alive"]:
                        continue
                    seen.add(iid)
                    if it["net"] == net or layer not in it["ls"]:
                        continue
                    need = max(own_clr, self.clr(it["net"]))
                    if g.distance(it["g"]) < need - 0.0005:
                        return False
        return True


def _extract_chains(segs: list[tuple[tuple[float, float], tuple[float, float]]], pinned: set[tuple[float, float]]):
    """Extract maximal simple chains from segments without crossing pinned pads/vias or junctions."""
    adj: dict[tuple[float, float], list[int]] = {}
    for idx, (a, b) in enumerate(segs):
        adj.setdefault(a, []).append(idx)
        adj.setdefault(b, []).append(idx)

    used = [False] * len(segs)
    chains: list[list[tuple[float, float]]] = []

    def is_terminal(node):
        return len(adj[node]) != 2 or node in pinned

    def walk(start_node, seg_idx):
        chain = [start_node]
        cur = start_node
        idx = seg_idx
        while True:
            used[idx] = True
            a, b = segs[idx]
            nxt = b if a == cur else a
            chain.append(nxt)
            if is_terminal(nxt) or nxt == start_node:
                break
            e0, e1 = adj[nxt]
            nxt_idx = e1 if e0 == idx else e0
            if used[nxt_idx]:
                break
            cur, idx = nxt, nxt_idx
        return chain

    for node in sorted(adj):
        if is_terminal(node):
            for idx in adj[node]:
                if not used[idx]:
                    chains.append(walk(node, idx))

    for idx in range(len(segs)):
        if not used[idx]:
            chains.append(walk(segs[idx][0], idx))
    return chains


def _pin_contacts(segs, vias, w: float):
    """Split segments where another path of the net ends on their copper, not on a node (a router path starts anywhere on
    the copper it joins), or where a via (point, diameter) sits on it. Returns (segments, contact nodes to keep in place)."""
    parent: dict[tuple[float, float], tuple[float, float]] = {}

    def find(p):
        parent.setdefault(p, p)
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p

    degree: dict[tuple[float, float], int] = {}
    for a, b in segs:
        parent[find(a)] = find(b)
        for p in (a, b):
            degree[p] = degree.get(p, 0) + 1
    ends = [(p, w) for p, n in degree.items() if n == 1] + [(_qpt(p), (w + d) / 2) for p, d in vias]
    out, contacts = [], set()
    for a, b in segs:
        n2 = _dist(a, b) ** 2
        cuts = {0.0: a, 1.0: b}
        for p, reach in ends:
            if find(p) == find(a):
                continue
            t = max(0.0, min(1.0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / n2))
            foot = _qpt((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            if _dist(p, foot) <= reach:
                contacts.add(cuts.setdefault(t, foot))
        nodes = [cuts[t] for t in sorted(cuts)]
        out += [(p, q) for p, q in zip(nodes, nodes[1:]) if p != q]
    return out, contacts


def _collapse_collinear(pts: list[tuple[float, float]], eps: float = 1e-4) -> list[tuple[float, float]]:
    if len(pts) <= 2:
        return list(pts)
    out = [pts[0]]
    for p in pts[1:-1]:
        ax, ay = out[-1]
        cx, cy = p
        if _dist((ax, ay), (cx, cy)) < 1e-6:
            continue
        out.append(p)
    if _dist(out[-1], pts[-1]) > 1e-6 or len(out) == 1:
        out.append(pts[-1])

    changed = True
    while changed and len(out) > 2:
        changed = False
        nxt = [out[0]]
        for i in range(1, len(out) - 1):
            x0, y0 = nxt[-1]
            x1, y1 = out[i]
            x2, y2 = out[i + 1]
            dx, dy = x2 - x0, y2 - y0
            seg_len = math.hypot(dx, dy)
            if seg_len < 1e-6:
                changed = True
                continue
            cross = abs((x1 - x0) * dy - (y1 - y0) * dx) / seg_len
            dot = (x1 - x0) * dx + (y1 - y0) * dy
            if cross <= eps and -1e-6 <= dot <= seg_len * seg_len + 1e-6:
                changed = True
                continue
            nxt.append(out[i])
        nxt.append(out[-1])
        out = nxt
    return out


def _dogleg_candidates(a: tuple[float, float], b: tuple[float, float]) -> list[list[tuple[float, float]]]:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    d = min(abs(dx), abs(dy))
    if d < 1e-4 or abs(abs(dx) - abs(dy)) < 1e-4:
        return []
    sx = math.copysign(d, dx)
    sy = math.copysign(d, dy)
    m1 = (round(a[0] + sx, 4), round(a[1] + sy, 4))
    m2 = (round(b[0] - sx, 4), round(b[1] - sy, 4))
    return [[a, m1, b], [a, m2, b]]


def _shortcut_chain(pts: list[tuple[float, float]], w: float, net: str, layer: str,
                    idx: ObstacleIndex, mode: str) -> list[tuple[float, float]]:
    pts = _collapse_collinear(pts)
    if len(pts) <= 2:
        return pts
    out = [pts[0]]
    i = 0
    while i < len(pts) - 1:
        best_j = i + 1
        best_mid: list[tuple[float, float]] = [pts[i + 1]]
        for j in range(len(pts) - 1, i + 1, -1):
            a, b = pts[i], pts[j]
            if (mode != "45" or _is_octilinear(a, b)) and idx.is_clear([a, b], w, net, layer):
                best_j = j
                best_mid = [b]
                break
            if j - i >= 3:
                found = False
                for cand in _dogleg_candidates(a, b):
                    if idx.is_clear(cand, w, net, layer):
                        best_j = j
                        best_mid = cand[1:]
                        found = True
                        break
                if found:
                    break
        out.extend(best_mid)
        i = best_j
    return _collapse_collinear(out)


def _bevel_chain(pts: list[tuple[float, float]], w: float, net: str, layer: str,
                 idx: ObstacleIndex, mode: str) -> tuple[list[tuple[float, float]], int]:
    if len(pts) <= 2:
        return pts, 0
    out = [pts[0]]
    smoothed = 0
    for k in range(1, len(pts) - 1):
        p0, p1, p2 = out[-1], pts[k], pts[k + 1]
        l1 = _dist(p0, p1)
        l2 = _dist(p1, p2)
        if l1 < 1e-4 or l2 < 1e-4:
            continue
        u1 = ((p0[0] - p1[0]) / l1, (p0[1] - p1[1]) / l1)
        u2 = ((p2[0] - p1[0]) / l2, (p2[1] - p1[1]) / l2)
        dot = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
        # Angle between segments; straight line has u1 = -u2 (dot = -1)
        if dot < -0.985:
            out.append(p1)
            continue

        accepted = None
        if mode in ("arc", "auto"):
            d = min(0.4 * l1, 0.4 * l2, 4.0 * w)
            if d >= 0.05:
                a = (p1[0] + u1[0] * d, p1[1] + u1[1] * d)
                b = (p1[0] + u2[0] * d, p1[1] + u2[1] * d)
                arc_pts = []
                for step in range(5):
                    t = step / 4.0
                    mt = 1.0 - t
                    qx = mt * mt * a[0] + 2 * mt * t * p1[0] + t * t * b[0]
                    qy = mt * mt * a[1] + 2 * mt * t * p1[1] + t * t * b[1]
                    arc_pts.append((round(qx, 4), round(qy, 4)))
                if idx.is_clear(arc_pts, w, net, layer):
                    accepted = arc_pts

        if accepted is None:
            d = min(0.35 * l1, 0.35 * l2, 3.0 * w)
            if d >= 0.03:
                a = (round(p1[0] + u1[0] * d, 4), round(p1[1] + u1[1] * d, 4))
                b = (round(p1[0] + u2[0] * d, 4), round(p1[1] + u2[1] * d, 4))
                if idx.is_clear([a, b], w, net, layer):
                    accepted = [a, b]

        if accepted is not None:
            out.extend(accepted)
            smoothed += 1
        else:
            out.append(p1)
    out.append(pts[-1])
    return _collapse_collinear(out), smoothed


def smooth_routes(geom: dict, plan: dict, route_out: dict, mode: str = "auto") -> tuple[dict, dict]:
    """Smooth routed tracks in route_out while preserving exact clearance and connectivity."""
    idx = ObstacleIndex(geom, plan, route_out)
    exit_tracks = [dict(t) for t in route_out.get("tracks", []) if t.get("exit")]
    groups: dict[tuple[str, str, float], list[dict]] = {}
    orig_len = 0.0
    orig_segs = 0

    for t in route_out.get("tracks", []):
        if t.get("exit"):
            continue
        orig_segs += 1
        orig_len += _dist(t["a"], t["b"])
        key = (t["net"], t["layer"], round(float(t["w"]), 4))
        groups.setdefault(key, []).append(t)

    new_tracks = list(exit_tracks)
    corners_smoothed = 0
    new_len = 0.0

    for (net, layer, w), grp in groups.items():
        segs = [(_qpt(t["a"]), _qpt(t["b"])) for t in grp if _dist(_qpt(t["a"]), _qpt(t["b"])) > 1e-6]
        segs, contacts = _pin_contacts(segs, [(v["at"], v["d"]) for v in route_out.get("vias", []) if v["net"] == net], w)
        pinned = idx.net_pins.get(net, set()) | contacts
        chains = _extract_chains(segs, pinned)

        for t in grp:
            if "_dyn" in t:
                t["_dyn"]["alive"] = False

        for chain in chains:
            pts = _shortcut_chain(chain, w, net, layer, idx, mode)
            pts, n_sm = _bevel_chain(pts, w, net, layer, idx, mode)
            corners_smoothed += n_sm
            for a, b in zip(pts, pts[1:]):
                if _dist(a, b) <= 1e-6:
                    continue
                pa = [round(a[0], 4), round(a[1], 4)]
                pb = [round(b[0], 4), round(b[1], 4)]
                new_tracks.append({"net": net, "layer": layer, "a": pa, "b": pb, "w": w})
                new_len += _dist(a, b)
                idx.add_dynamic(LineString([pa, pb]).buffer(w / 2), net, {layer})

    out = {
        "tracks": new_tracks,
        "vias": [dict(v) for v in route_out.get("vias", [])],
        "remove_tracks": list(route_out.get("remove_tracks", [])),
        "remove_vias": list(route_out.get("remove_vias", [])),
        "failed": dict(route_out.get("failed", {})),
    }
    new_segs = len(new_tracks) - len(exit_tracks)
    stats = {
        "mode": mode,
        "segments_before": orig_segs,
        "segments_after": new_segs,
        "length_before_mm": round(orig_len, 2),
        "length_after_mm": round(new_len, 2),
        "corners_smoothed": corners_smoothed,
    }
    return out, stats


def main(argv=None):
    ap = argparse.ArgumentParser(description="Clearance-gated 2nd-pass trace smoother")
    ap.add_argument("geom")
    ap.add_argument("plan")
    ap.add_argument("route_in")
    ap.add_argument("route_out")
    ap.add_argument("--mode", choices=["auto", "45", "arc"], default="auto")
    args = ap.parse_args(argv)

    geom = json.loads(Path(args.geom).read_text(encoding="utf-8"))
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    route_in = json.loads(Path(args.route_in).read_text(encoding="utf-8"))
    out, stats = smooth_routes(geom, plan, route_in, mode=args.mode)
    Path(args.route_out).write_text(json.dumps(out), encoding="utf-8")
    print("smooth_routes:", stats)


if __name__ == "__main__":
    main()
