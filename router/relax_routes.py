"""relax_routes.py: pull the zigzags out of routed copper without moving any via, pad or junction.

usage: python relax_routes.py geom.json board.kicad_pro ops.json [exclude.json]
For every net and layer, each chain of same-width segments (joints of exactly two segments, no pad, no via) is re-routed
between its two ends by an octilinear A* that pays finish.bend_cost_mm for every 45-degree bend. The new chain is kept
only when it has fewer bends, a lower length + bend cost, and passes the exact clearance check.
Skipped: nets matching finish.skip_regex (pairs, mains, anything tuned by hand), closed loops, duplicate segments, and the
[net, layer] pairs in exclude.json (written by polish_loop.py for spots where KiCad's DRC objected)."""
import collections
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Point

import geomlib
from geomlib import FIN, KEEPOUT, Geo
from grid_astar import corners, search

STEP = 0.025


def q(p):
    return round(p[0], 4), round(p[1], 4)


def bends(pts) -> int:
    n = 0
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        t = math.atan2(b[1] - a[1], b[0] - a[0]) - math.atan2(c[1] - b[1], c[0] - b[0])
        n += abs((t + math.pi) % (2 * math.pi) - math.pi) > 1e-3
    return n


def length(pts) -> float:
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def chains(segs, anchored):
    """segs: [(a, b, w)]. Yields (points, width, segment indices) for each maximal run between branch or anchor points."""
    at = collections.defaultdict(list)
    for i, (a, b, _) in enumerate(segs):
        at[a].append(i)
        at[b].append(i)
    used = set()

    def through(p, w):
        return len(at[p]) == 2 and all(segs[i][2] == w for i in at[p]) and not anchored(p)

    for i0, (a, b, w) in enumerate(segs):
        if i0 in used:
            continue
        used.add(i0)
        pts, idx = [a, b], [i0]
        for tail in (True, False):
            while True:
                end = pts[-1] if tail else pts[0]
                nxt = [i for i in at[end] if i not in used] if through(end, w) else []
                if not nxt:
                    break
                used.add(nxt[0])
                idx.append(nxt[0])
                s = segs[nxt[0]]
                other = s[1] if s[0] == end else s[0]
                pts.insert(len(pts) if tail else 0, other)
        if len(idx) > 1:
            yield pts, w, idx


def shortest(geo: Geo, pts, net, w, layer, bend, window=0.6):
    """Best path between the chain's ends inside its bounding box + window, or None."""
    a, b = pts[0], pts[-1]
    if any(abs(d / STEP - round(d / STEP)) > 0.04 for d in (b[0] - a[0], b[1] - a[1])):
        return None                                        # ends not on a common grid: leave the chain alone
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0 = a[0] - STEP * math.ceil((a[0] - min(xs) + window) / STEP)
    y0 = a[1] - STEP * math.ceil((a[1] - min(ys) + window) / STEP)
    nx, ny = int((max(xs) + window - x0) / STEP) + 2, int((max(ys) + window - y0) / STEP) + 2
    if nx * ny > 700_000:
        return None
    blocked = []
    for o in geo.near(shapely.box(x0, y0, x0 + nx * STEP, y0 + ny * STEP), geo._max_clr + w):
        if (o.net == net and o.net is not KEEPOUT) or o.kind == "viakeepout":
            continue
        if layer in o.layers:
            blocked.append(o.geom.buffer(geo.need(net, o) + 0.002 + w / 2, quad_segs=8))
        if o.hole is not None:
            blocked.append(o.hole.buffer(geo.hole_clearance(o) + 0.002 + w / 2, quad_segs=8))
    free = np.ones((1, ny, nx), np.uint8)
    if blocked:
        X, Y = np.meshgrid(x0 + STEP * np.arange(nx), y0 + STEP * np.arange(ny))
        free[0][shapely.intersects_xy(shapely.union_all(blocked), X, Y)] = 0
    node = lambda p: (0, round((p[1] - y0) / STEP), round((p[0] - x0) / STEP))
    s, t = node(a), node(b)
    free[s] = free[t] = 1
    tgt = np.zeros_like(free)
    tgt[t] = 1
    path = search(free, np.zeros((ny, nx), np.uint8), [s], tgt, bend / STEP, 1e6)
    if not path or len(path) < 2:
        return None
    out = [(round(x0 + STEP * c, 4), round(y0 + STEP * r, 4)) for r, c in corners([n[1:] for n in path])]
    return [a, *out[1:-1], b]


def relax(geo: Geo, exclude=()):
    bend = float(FIN.get("bend_cost_mm", 0.4))
    skip = re.compile(FIN.get("skip_regex") or r"$^")
    exclude = {tuple(x) for x in exclude}
    anchors = collections.defaultdict(list)                # copper a joint must stay on: pads and vias
    for i in geo.items:
        if i.kind in ("pad", "via"):
            anchors[i.net].append(i)
    tracks = collections.defaultdict(list)
    for t in geo.g["tracks"]:
        if t.get("arc"):
            continue
        for a, b in zip(t["pts"], t["pts"][1:]):
            tracks[t["net"], t["layer"]].append((q(a), q(b), t["w"]))
    rm, add, stats = [], [], collections.Counter()
    for (net, layer), segs in sorted(tracks.items()):
        if skip.search(net) or (net, layer) in exclude or layer not in geomlib.LAYERS:
            continue
        copies = collections.Counter(tuple(sorted(s[:2])) for s in segs)
        anchored = lambda p: any(layer in i.layers and i.geom.distance(Point(p)) < 1e-3 for i in anchors[net])
        for pts, w, idx in chains(segs, anchored):
            if len(set(pts)) != len(pts) or any(copies[tuple(sorted(segs[i][:2]))] > 1 for i in idx):
                continue
            new = shortest(geo, pts, net, w, layer, bend)
            if new is None or bends(new) >= bends(pts) or \
                    length(new) + bend * bends(new) >= length(pts) + bend * bends(pts) - 1e-6 or \
                    not all(geo.segment_ok(net, layer, w, a, b) for a, b in zip(new, new[1:])):
                continue
            rm += [dict(net=net, layer=layer, pts=[list(segs[i][0]), list(segs[i][1])]) for i in idx]
            add += [dict(net=net, layer=layer, w=w, a=list(a), b=list(b)) for a, b in zip(new, new[1:])]
            old = {tuple(sorted(segs[i][:2])) for i in idx}
            shape = [geo.track_item(net, layer, w, s).geom for s in old]
            geo.remove(lambda i: i.kind == "track" and i.net == net and layer in i.layers and any(i.geom.equals(g) for g in shape))
            geo.add(*(geo.track_item(net, layer, w, s) for s in zip(new, new[1:])))
            stats["chains"] += 1
            stats["bends_before"] += bends(pts)
            stats["bends_after"] += bends(new)
            stats["mm_saved"] += length(pts) - length(new)
    stats["mm_saved"] = round(stats["mm_saved"], 2)
    return rm, add, dict(stats)


def main() -> None:
    geo = geomlib.load(sys.argv[1], sys.argv[2])
    ex = json.loads(Path(sys.argv[4]).read_text(encoding="utf-8")) if len(sys.argv) > 4 else []
    rm, add, stats = relax(geo, ex)
    geomlib.write_ops(sys.argv[3], remove_tracks=rm, tracks=add)
    print("relax", stats, "remove", len(rm), "add", len(add))


if __name__ == "__main__":
    main()
