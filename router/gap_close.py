"""gap_close.py: close short unconnected gaps that a grid router leaves behind.

usage: python gap_close.py geom.json drc.json board.kicad_pro ops.json
For every DRC "unconnected" pair whose ends are both real copper (not a zone) and at most finish.gap_max_mm apart, the
first legal option wins:
  1. a via in the pad (only on finish.via_in_pad refs, when a preset is set): plane nets drop into their plane;
  2. one straight, L or 45-degree-knee path on a layer both ends share;
  3. a via beside one end plus one straight segment on each end's layer.
Legal means exact clearance on every layer used (geomlib). Pairs that stay open are listed, never forced."""
import json
import math
import re
import sys
from pathlib import Path

import geomlib
from geomlib import CFG, FIN, SIGNAL_LAYERS, Geo, net_in, poly, std_layers


def end_layers(desc: str) -> set:
    if desc.startswith(("Via", "PTH")):
        return set(SIGNAL_LAYERS)
    m = re.search(r" on (\S+\.Cu)", desc)
    return {m.group(1)} if m else set()


def shapes(a, b):
    """Straight, then two L paths, then two paths with a 45-degree leg."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    s = min(abs(dx), abs(dy))
    sx, sy = math.copysign(s, dx), math.copysign(s, dy)
    yield [a, b]
    for k in ((a[0], b[1]), (b[0], a[1]), (a[0] + sx, a[1] + sy), (b[0] - sx, b[1] - sy)):
        pts = [a, (round(k[0], 4), round(k[1], 4)), b]
        yield [p for i, p in enumerate(pts) if i == 0 or math.dist(p, pts[i - 1]) > 1e-4]


def close(geo: Geo, drc: dict):
    d, drill = float(CFG["via"]["d"]), float(CFG["via"]["drill"])
    vip, gap = geomlib.via_in_pad(), float(FIN.get("gap_max_mm", 4.0))
    planes, pads = geo.plane_layer(), {(p["ref"], p["num"]): p for p in geo.g["pads"]}
    tracks, vias, still_open = [], [], []

    def pad_sites(desc):
        m = re.match(r"Pad (\S+) \[.*?\] of (\S+) on", desc)
        p = pads.get((m.group(2), m.group(1))) if m and vip and m.group(2) in vip["refs"] else None
        if not p or p["drill"]:
            return []
        g = poly(p["poly"])
        x0, y0, x1, y1 = g.bounds
        off = max(0.0, max(x1 - x0, y1 - y0) / 2 - vip["d"] / 2)
        ux, uy = (1, 0) if x1 - x0 >= y1 - y0 else (0, 1)
        return [(round(g.centroid.x + ux * o, 4), round(g.centroid.y + uy * o, 4)) for o in (off, -off, 0.0)]

    def solve(net, w, a, b, la, lb, da, db):
        """-> (segments [(layer, p, q)], vias [(at, d, drill)]) or None"""
        for desc, far, lfar in ((da, b, lb), (db, a, la)):
            for p in pad_sites(desc):
                if not geo.via_ok(net, p, vip["d"], vip["drill"], vip["hole_clr"]):
                    continue
                if net in planes:
                    return [], [(p, vip["d"], vip["drill"])]
                for l in SIGNAL_LAYERS:
                    if l in lfar and geo.segment_ok(net, l, w, p, far):
                        return [(l, p, far)], [(p, vip["d"], vip["drill"])]
        for l in SIGNAL_LAYERS:
            if l in la & lb:
                for pts in shapes(a, b):
                    segs = [(l, p, q) for p, q in zip(pts, pts[1:])]
                    if all(geo.segment_ok(net, l, w, p, q) for _, p, q in segs):
                        return segs, []
        for near, far, ln, lf in ((a, b, la, lb), (b, a, lb, la)):
            for r in range(3, 16):
                for k in range(16):
                    th = math.pi * k / 8
                    p = (round(near[0] + r / 10 * math.cos(th), 3), round(near[1] + r / 10 * math.sin(th), 3))
                    if not geo.via_ok(net, p, d, drill):
                        continue
                    s1 = next((l for l in SIGNAL_LAYERS if l in ln and geo.segment_ok(net, l, w, near, p)), None)
                    s2 = next((l for l in SIGNAL_LAYERS if l in lf and geo.segment_ok(net, l, w, p, far)), None)
                    if s1 and s2:
                        return [(s1, near, p), (s2, p, far)], [(p, d, drill)]
        return None

    for u in drc["unconnected_items"]:
        da, db = (std_layers(i["description"], geo.g) for i in u["items"][:2])
        if da.startswith("Zone") or db.startswith("Zone"):
            continue
        net = net_in(da)
        a, b = ((i["pos"]["x"], i["pos"]["y"]) for i in u["items"][:2])
        dist = round(math.dist(a, b), 2)
        w = geo.cls.width(net)
        res = solve(net, w, a, b, end_layers(da), end_layers(db), da, db) if dist <= gap else None
        if res is None:
            still_open.append(dict(net=net, gap=dist, a=a, b=b))
            continue
        for l, p, q in res[0]:
            tracks.append(dict(net=net, layer=l, a=list(p), b=list(q), w=w))
            geo.add(geo.track_item(net, l, w, [p, q]))
        for p, vd, vh in res[1]:
            vias.append(dict(net=net, at=list(p), d=vd, drill=vh))
            geo.add(geo.via_item(net, p, vd, vh))
    return tracks, vias, still_open


def main() -> None:
    geo = geomlib.load(sys.argv[1], sys.argv[3])
    tracks, vias, still_open = close(geo, json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
    geomlib.write_ops(sys.argv[4], tracks=tracks, vias=vias)
    print("gap_close: tracks", len(tracks), "vias", len(vias), "still open", len(still_open))
    for o in still_open:
        print("  open", o)


if __name__ == "__main__":
    main()
