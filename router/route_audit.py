"""route_audit.py: numbers for "is this routing tidy?", so a polish pass is judged by counts and not by a picture.

usage: python route_audit.py geom.json board.kicad_pro [out.json]
Totals over the signal nets (nets.fixed_regex left out): length, bends, jogs (segments under 0.3 mm between two bends), vias.
Findings, each a list in out.json:
  hairline         tracks narrower than board minimum (clearance.base_mm)
  mixed_width      nets with more than one width away from their pads
  via_nonstandard  size not in finish.std_vias and not the via-in-pad preset
  via_on_pad       open via inside a solder pad (a thermal pad over finish.thermal_pad_mm2 is allowed)
  via_overlap      two vias of one net that touch, or holes closer than finish.hole_to_hole_mm
  non_octilinear   segments that are not at a multiple of 45 degrees
  acute            corners sharper than 90 degrees in open copper
  split_crossing   signal tracks that cross from one ground or power pour to another on the neighbouring plane layer"""
import collections
import json
import math
import re
import sys
from pathlib import Path

from shapely.geometry import LineString, Point
from shapely.ops import unary_union

import geomlib
from geomlib import CFG, FIN, LAYERS, Geo, poly


def _q(p):
    return round(p[0], 3), round(p[1], 3)


def audit(geo: Geo) -> dict:
    g, vip = geo.g, geomlib.via_in_pad()
    fixed = re.compile(CFG["nets"]["fixed_regex"])
    std = {tuple(v) for v in FIN.get("std_vias") or [[CFG["via"]["d"], CFG["via"]["drill"]]]}
    big = float(FIN.get("thermal_pad_mm2", 1.0))
    R = {k: [] for k in ("hairline", "mixed_width", "via_nonstandard", "via_on_pad", "via_overlap", "non_octilinear", "acute", "split_crossing")}
    pads = collections.defaultdict(list)
    for p in g["pads"]:
        if len(p["poly"]) > 2:
            pads[p["net"]].append((poly(p["poly"]), p))
    segs, per_net = collections.defaultdict(list), {}
    for t in g["tracks"]:
        if not t.get("arc"):
            for a, b in zip(t["pts"], t["pts"][1:]):
                if _q(a) != _q(b):
                    segs[t["net"]].append((t["layer"], t["w"], _q(a), _q(b)))
    via_at = collections.defaultdict(set)
    for v in g["vias"]:
        via_at[v["net"]].add(_q(v["at"]))
    for net, ss in segs.items():
        on = lambda p, l: any(s.distance(Point(p)) < 1e-6 and (q["drill"] or (q["side"] == "top") == (l == "F.Cu") and l in ("F.Cu", "B.Cu"))
                              for s, q in pads[net])
        arms, widths, length = collections.defaultdict(list), set(), 0.0
        ends = {(l, p): on(p, l) for l, _, a, b in ss for p in (a, b)}
        for l, w, a, b in ss:
            length += math.dist(a, b)
            arms[l, a].append(b)
            arms[l, b].append(a)
            if w < float(CFG["clearance"]["base_mm"]) - 1e-6:
                R["hairline"].append([net, l, a, w])
            if not (ends[l, a] or ends[l, b]):
                widths.add(round(w, 3))
            dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
            if min(dx, dy) > 0.002 and abs(dx - dy) > 0.002:
                R["non_octilinear"].append([net, l, a, b])
        if len(widths) > 1:
            R["mixed_width"].append([net, sorted(widths)])
        bent = set()
        for (l, p), o in arms.items():
            if len(o) != 2 or p in via_at[net]:
                continue
            t1, t2 = (math.atan2(q[1] - p[1], q[0] - p[0]) for q in o)
            ang = abs((math.degrees(t1 - t2) + 180) % 360 - 180)
            if ang < 179:
                bent.add((l, p))
            if ang < 89 and not ends[l, p]:
                R["acute"].append([net, l, p, round(ang)])
        jogs = sum(math.dist(a, b) < 0.3 and (l, a) in bent and (l, b) in bent for l, _, a, b in ss)
        per_net[net] = dict(length=round(length, 2), bends=len(bent), jogs=jogs, vias=len(via_at[net]))
    for i, v in enumerate(g["vias"]):
        size, c = (round(v["d"], 3), round(v["drill"], 3)), Point(v["at"])
        host = next(((s, p) for s, p in pads[v["net"]] if s.contains(c)), None)
        filled = bool(vip and size == (vip["d"], vip["drill"]) and host and host[1]["ref"] in vip["refs"])
        if size not in std and not filled:
            R["via_nonstandard"].append([v["net"], v["at"], *size])
        if host and not filled and not host[1]["drill"] and host[0].area <= big:
            R["via_on_pad"].append([v["net"], v["at"], f'{host[1]["ref"]}.{host[1]["num"]}'])
        for u in g["vias"][i + 1:]:
            gap = math.dist(u["at"], v["at"])
            if gap - (u["drill"] + v["drill"]) / 2 < geo.hole_gap - 1e-6 or (u["net"] == v["net"] and gap < (u["d"] + v["d"]) / 2):
                R["via_overlap"].append([v["net"], u["net"], v["at"], round(gap, 3)])
    pours = collections.defaultdict(dict)
    for f in g["fills"]:
        if f["layer"] not in ("F.Cu", "B.Cu") and f["polys"]:
            old = pours[f["layer"]].get(f["net"])
            pours[f["layer"]][f["net"]] = unary_union([poly(r[0], r[1:]) for r in f["polys"]] + ([old] if old else []))
    # a pour's own antipads are not splits: compare against the pours' outer shapes
    outer = {l: {n: unary_union([poly(p.exterior.coords) for p in getattr(a, "geoms", [a])]) for n, a in d.items()} for l, d in pours.items()}
    for net, ss in segs.items():
        if fixed.search(net):
            continue
        for l, _, a, b in ss:
            i = LAYERS.index(l)
            for ref in (LAYERS[j] for j in (i - 1, i + 1) if 0 <= j < len(LAYERS) and LAYERS[j] in outer):
                hit = sorted(n for n, s in outer[ref].items() if s.intersects(LineString([a, b])))
                if len(hit) > 1:
                    R["split_crossing"].append([net, l, ref, hit, a])
    sig = {n: v for n, v in per_net.items() if n and not fixed.search(n)}
    total = {k: round(sum(v[k] for v in sig.values()), 1) for k in ("length", "bends", "jogs", "vias")}
    return dict(signal_nets=len(sig), total=total, counts={k: len(v) for k, v in R.items()}, nets=per_net, findings=R)


def main() -> None:
    r = audit(geomlib.load(sys.argv[1], sys.argv[2]))
    if len(sys.argv) > 3:
        Path(sys.argv[3]).write_text(json.dumps(r, indent=1), encoding="utf-8")
    print("signal nets", r["signal_nets"], r["total"])
    for k, n in r["counts"].items():
        print(f"  {k:16s} {n}")


if __name__ == "__main__":
    main()
