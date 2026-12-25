"""reroute_net.py: rip one net at a time and route it again whole, for nets that are legal but ugly.

usage: python reroute_net.py geom.json board.kicad_pro ops.json NETS [skip.json]
NETS is a comma list, or @regex. Everything else stays fixed. A new route is kept only when
length + bend_cost_mm * bends + via_cost_mm * vias drops by more than finish.min_gain_mm and it passes the exact check.
Route layers are board.route_layers. Pads of the finish.via_in_pad refs may carry the preset's small via.
Do not use on differential pairs, matched groups or mains: put their pattern in finish.skip_regex."""
import collections
import json
import math
import re
import sys
import time
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Point

import geomlib
from geomlib import CFG, FIN, KEEPOUT, SIGNAL_LAYERS, Geo, poly
from grid_astar import corners, search

GRID = float(FIN.get("grid_mm", 0.05))
WINDOW = float(FIN.get("window_mm", 4.0))
BEND, VIA = float(FIN.get("bend_cost_mm", 0.4)), float(FIN.get("via_cost_mm", 2.0))
SLACK = 0.003                    # raster rounding allowance on top of the exact clearance


def score(tracks, vias) -> tuple[float, float, int, int]:
    """(cost, length, bends, vias) of a net given as [(layer, w, a, b)] and [(x, y, d, drill)]."""
    at_via = {(round(v[0], 3), round(v[1], 3)) for v in vias}
    arms, length, bends = collections.defaultdict(list), 0.0, 0
    for l, _, a, b in tracks:
        if a == b:
            continue
        length += math.dist(a, b)
        for p, o in ((a, b), (b, a)):
            arms[l, round(p[0], 3), round(p[1], 3)].append(math.atan2(o[1] - p[1], o[0] - p[0]))
    for k, v in arms.items():
        if len(v) == 2 and k[1:] not in at_via:
            bends += abs(abs((v[0] - v[1] + math.pi) % (2 * math.pi) - math.pi) - math.pi) > 0.02
    return length + BEND * bends + VIA * len(vias), length, bends, len(vias)


class Router:
    def __init__(self, geo: Geo):
        self.geo, self.vip = geo, geomlib.via_in_pad()
        self.pads = collections.defaultdict(list)
        for p in geo.g["pads"]:
            self.pads[p["net"]].append(p)
        self.tracks, self.vias = collections.defaultdict(list), collections.defaultdict(list)
        self.arcs = {t["net"] for t in geo.g["tracks"] if t.get("arc")}
        for t in geo.g["tracks"]:
            for a, b in zip(t["pts"], t["pts"][1:]):
                self.tracks[t["net"]].append((t["layer"], t["w"], tuple(a), tuple(b)))
        for v in geo.g["vias"]:
            self.vias[v["net"]].append((v["at"][0], v["at"][1], v["d"], v["drill"]))

    def route(self, net):
        """Best whole-net route found, as (score, tracks, vias), or a string that says why there is none."""
        geo, pads = self.geo, self.pads[net]
        w = collections.Counter(round(t[1], 3) for t in self.tracks[net]).most_common(1)[0][0]
        d, drill = float(CFG["via"]["d"]), float(CFG["via"]["drill"])
        X0, Y0, X1, Y1 = CFG["board"]["bbox"]
        edge = float(CFG["board"]["edge_keepout_mm"])
        xs = [p["at"][0] for p in pads] + [q[0] for t in self.tracks[net] for q in t[2:]]
        ys = [p["at"][1] for p in pads] + [q[1] for t in self.tracks[net] for q in t[2:]]
        x0, y0 = max(X0 + edge + w / 2, min(xs) - WINDOW), max(Y0 + edge + w / 2, min(ys) - WINDOW)
        x0, y0 = X0 + GRID * round((x0 - X0) / GRID), Y0 + GRID * round((y0 - Y0) / GRID)
        nx = int((min(X1 - edge - w / 2, max(xs) + WINDOW) - x0) / GRID) + 1
        ny = int((min(Y1 - edge - w / 2, max(ys) + WINDOW) - y0) / GRID) + 1
        if nx * ny > 2_600_000:
            return "window too large"
        gx, gy = x0 + GRID * np.arange(nx), y0 + GRID * np.arange(ny)
        free = np.ones((len(SIGNAL_LAYERS), ny, nx), np.uint8)
        viaok, small = np.ones((ny, nx), np.uint8), np.ones((ny, nx), np.uint8)

        def stamp(arr, g, r):
            g = g.buffer(r, quad_segs=8)
            a, b, c, e = g.bounds
            i0, i1 = max(0, int((a - x0) / GRID)), min(nx, int((c - x0) / GRID) + 2)
            j0, j1 = max(0, int((b - y0) / GRID)), min(ny, int((e - y0) / GRID) + 2)
            if i0 < i1 and j0 < j1:
                X, Y = np.meshgrid(gx[i0:i1], gy[j0:j1])
                arr[j0:j1, i0:i1][shapely.intersects_xy(g, X, Y)] = 0

        vip = self.vip or dict(d=d, drill=drill, hole_clr=geo.hole_clr, hole_to_hole=geo.hole_gap, refs=[])
        own_pads = []
        for o in geo.near(shapely.box(x0, y0, gx[-1], gy[-1]), geo._max_clr + d):
            if o.net == net and o.net is not KEEPOUT:
                if o.kind == "pad":
                    own_pads.append(o)
                continue                                              # the net's own old copper is ripped up
            c = geo.need(net, o) + SLACK
            if o.kind != "viakeepout":
                for i, l in enumerate(SIGNAL_LAYERS):
                    if l in o.layers:
                        stamp(free[i], o.geom, c + w / 2)
            stamp(viaok, o.geom, max(c + d / 2, geo.hole_clr + SLACK + drill / 2))
            stamp(small, o.geom, max(c + vip["d"] / 2, vip["hole_clr"] + SLACK + vip["drill"] / 2))
            if o.hole is not None:
                for i in range(len(SIGNAL_LAYERS)):
                    stamp(free[i], o.hole, geo.hole_clearance(o) + SLACK + w / 2)
                stamp(viaok, o.hole, geo.hole_gap + SLACK + drill / 2)
                stamp(small, o.hole, vip["hole_to_hole"] + SLACK + vip["drill"] / 2)
        for o in own_pads:                                            # no ring via on the net's own pads (solder wicking)
            stamp(viaok, o.geom, d / 2 + 0.05)
            if o.hole is not None:
                stamp(small, o.hole, vip["hole_to_hole"] + SLACK + vip["drill"] / 2)

        def node(p):
            return round((p[1] - y0) / GRID), round((p[0] - x0) / GRID)

        in_pad, nodes, snap = set(), [], {}
        for p in pads:
            ls = range(len(SIGNAL_LAYERS)) if p["drill"] else \
                [i for i, l in enumerate(SIGNAL_LAYERS) if l == ("F.Cu" if p["side"] == "top" else "B.Cu")]
            y, x = node(p["at"])
            mine = [(i, y, x) for i in ls]
            if not mine or not (0 <= y < ny and 0 <= x < nx):
                return "a pad is outside the routing layers or window"
            nodes.append(mine)
            snap[y, x] = (float(p["at"][0]), float(p["at"][1]))       # joints at a pad use its exact centre
            for n in mine:
                free[n] = 1
            if self.vip and p["ref"] in vip["refs"] and not p["drill"]:
                g = poly(p["poly"])
                inner = g.buffer(-0.06)
                a, b, c, e = g.bounds
                (j0, i0), (j1, i1) = node((a, b)), node((c, e))
                for j in range(max(0, j0), min(ny, j1 + 1)):
                    for i in range(max(0, i0), min(nx, i1 + 1)):
                        if small[j, i] and inner.contains(Point(gx[i], gy[j])):
                            viaok[j, i] = 2
                            in_pad.add((j, i))
                            free[mine[0][0], j, i] = 1
            elif p["drill"]:
                viaok[y, x] = 0
        best = None
        for s in range(min(len(pads), 6)):
            r = self._tree(s, nodes, free, viaok.copy(), int((d + geo.hole_gap) / GRID) + 1)
            if r is None:
                continue
            segs, sites = r
            at = lambda n: snap.get((n[1], n[2]), (round(float(gx[n[2]]), 4), round(float(gy[n[1]]), 4)))
            tr = [(SIGNAL_LAYERS[a[0]], w, at(a), at(b)) for a, b in segs]
            tr = self._split(tr)
            vi = [(*at((0, *yx)), vip["d"], vip["drill"]) if yx in in_pad else (*at((0, *yx)), d, drill) for yx in sites]
            if (best is None or score(tr, vi)[0] < best[0][0]) and self.legal(net, tr, vi, in_pad):
                best = (score(tr, vi), tr, vi)
        return best or "no legal path"

    @staticmethod
    def _tree(start, nodes, free, viaok, via_gap):
        """Grow a tree from one pad; each search runs from all pads not yet joined to the tree."""
        tree = np.zeros_like(free)
        done, segs, sites = {start}, [], {}
        for n in nodes[start]:
            tree[n] = 1
        while len(done) < len(nodes):
            src = [n for i, ns in enumerate(nodes) if i not in done for n in ns]
            path = search(free, viaok, src, tree, BEND / GRID, VIA / GRID)
            if path is None:
                return None
            done |= {i for i, ns in enumerate(nodes) if path[0] in ns}
            run = [path[0]]
            for a, b in zip(path, path[1:]):
                if a[0] == b[0]:
                    run.append(b)
                    continue
                segs += Router._runs(run)
                run = [b]
                y, x = b[1:]
                sites[y, x] = 1
                tree[:, y, x] = free[:, y, x]
                viaok[max(0, y - via_gap):y + via_gap + 1, max(0, x - via_gap):x + via_gap + 1] = 0
            segs += Router._runs(run)
            for n in path:
                tree[n] = 1
            for i in done:
                for n in nodes[i]:
                    tree[n] = 1
        return segs, list(sites)

    @staticmethod
    def _runs(run):
        c = corners([n[1:] for n in run])
        return [((run[0][0], *a), (run[0][0], *b)) for a, b in zip(c, c[1:]) if a != b]

    @staticmethod
    def _split(tracks):
        """Cut segments at T junctions so every joint is a common end point."""
        ends, out = {(t[0], p) for t in tracks for p in t[2:]}, []
        for l, w, a, b in tracks:
            mid = [p for m, p in ends if m == l and p not in (a, b)
                   and abs(math.dist(a, p) + math.dist(p, b) - math.dist(a, b)) < 1e-6]
            chain = [a, *sorted(mid, key=lambda p: math.dist(a, p)), b]
            out += [(l, w, p, q) for p, q in zip(chain, chain[1:])]
        return out

    def legal(self, net, tracks, vias, in_pad) -> bool:
        """The raster proposes, the exact geometry decides. The net's old copper is not an obstacle to itself."""
        geo = self.geo
        hidden = [i for i in geo.items if i.net == net and i.kind in ("track", "via")]
        geo.remove(lambda i: i.net == net and i.kind in ("track", "via"))
        try:
            ok = all(geo.segment_ok(net, l, w, a, b) for l, w, a, b in tracks)
            return ok and all(geo.via_ok(net, v[:2], v[2], v[3], self.vip["hole_clr"] if self.vip and v[2] == self.vip["d"] else None)
                              for v in vias)
        finally:
            geo.add(*hidden)

    def commit(self, net, tracks, vias) -> None:
        self.geo.remove(lambda i: i.net == net and i.kind in ("track", "via"))
        self.geo.add(*(self.geo.track_item(net, l, w, [a, b]) for l, w, a, b in tracks),
                     *(self.geo.via_item(net, v[:2], v[2], v[3]) for v in vias))
        self.tracks[net], self.vias[net] = list(tracks), list(vias)


def reroute(geo: Geo, wanted, skip=()):
    r, gain = Router(geo), float(FIN.get("min_gain_mm", 0.3))
    keep_off = re.compile(FIN.get("skip_regex") or r"$^")
    names = [n for n in r.tracks if n and wanted(n)]
    ops = dict(remove_tracks=[], remove_vias=[], tracks=[], vias=[])
    log = []
    for net in sorted(names, key=lambda n: -score(r.tracks[n], r.vias[n])[2]):
        old = score(r.tracks[net], r.vias[net])
        why = "skipped" if keep_off.search(net) or net in skip or net in r.arcs or len(r.pads[net]) < 2 else None
        t0 = time.time()
        new = why or r.route(net)
        if isinstance(new, str):
            log.append(dict(net=net, old=old, result=new))
        elif new[0][0] >= old[0] - gain:
            log.append(dict(net=net, old=old, new=new[0], result="old route is as good"))
        else:
            ops["remove_tracks"] += [dict(net=net, layer=l, pts=[list(a), list(b)]) for l, _, a, b in r.tracks[net]]
            ops["remove_vias"] += [dict(net=net, at=list(v[:2])) for v in r.vias[net]]
            r.commit(net, new[1], new[2])
            ops["tracks"] += [dict(net=net, layer=l, w=w, a=list(a), b=list(b)) for l, w, a, b in new[1]]
            ops["vias"] += [dict(net=net, at=list(v[:2]), d=v[2], drill=v[3]) for v in new[2]]
            log.append(dict(net=net, old=old, new=new[0], result="replaced"))
        print(net, [round(v, 1) for v in old], log[-1]["result"],
              [round(v, 1) for v in log[-1].get("new", [])], f"{time.time() - t0:.1f}s", flush=True)
    return ops, log


def main() -> None:
    geo = geomlib.load(sys.argv[1], sys.argv[2])
    sel = sys.argv[4]
    want = re.compile(sel[1:]).search if sel.startswith("@") else set(sel.split(",")).__contains__
    skip = set(json.loads(Path(sys.argv[5]).read_text(encoding="utf-8"))) if len(sys.argv) > 5 else set()
    ops, log = reroute(geo, want, skip)
    geomlib.write_ops(sys.argv[3], **ops)
    print("reroute_net: replaced", sum(e["result"] == "replaced" for e in log), "of", len(log))


if __name__ == "__main__":
    main()
