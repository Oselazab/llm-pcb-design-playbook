"""via_off_pad.py: move ordinary vias off solder pads (solder wicks down an open via) and leave a stub behind.

usage: python via_off_pad.py geom.json board.kicad_pro ops.json
For every via whose centre sits in a pad, find the nearest site within 1.5 mm where the via edge is at least
finish.mask_dam_mm away from the pad, legal on every layer, with a straight stub from the old centre on each layer in use.
Left alone: filled via-in-pad vias of the configured preset, and pads over finish.thermal_pad_mm2 (stitched on purpose)."""
import json
import math
import sys

from shapely.geometry import Point

import geomlib
from geomlib import FIN, Geo, poly


def plan(geo: Geo):
    vip, dam, big = geomlib.via_in_pad(), float(FIN.get("mask_dam_mm", 0.05)), float(FIN.get("thermal_pad_mm2", 1.0))
    pads = [(poly(p["poly"]), p) for p in geo.g["pads"] if len(p["poly"]) > 2 and not p["drill"]]
    moves, tracks, stuck = [], [], []
    for v in geo.g["vias"]:
        c, r, net = Point(v["at"]), v["d"] / 2, v["net"]
        hit = [(g, p) for g, p in pads if g.contains(c)]
        if not hit or any(g.area > big for g, _ in hit):
            continue
        if vip and hit[0][1]["ref"] in vip["refs"] and abs(v["d"] - vip["d"]) < 1e-3:
            continue
        widths = {("F.Cu" if p["side"] == "top" else "B.Cu"): 0.0 for _, p in hit}
        for t in geo.g["tracks"]:
            if t["net"] == net and any(math.dist(q, v["at"]) <= r for q in (t["pts"][0], t["pts"][-1])):
                widths[t["layer"]] = max(widths.get(t["layer"], 0.0), t["w"])
        widths = {l: w or geo.cls.width(net) for l, w in widths.items()}
        same = lambda i, v=v: i.kind == "via" and i.net == v["net"] and i.geom.centroid.distance(Point(v["at"])) < 1e-3
        old = [i for i in geo.items if same(i)]
        geo.remove(same)
        site = None
        for s in (k * 0.05 for k in range(1, 31)):
            for k in range(16):
                a = k * math.pi / 8
                q = (round(v["at"][0] + s * math.cos(a), 4), round(v["at"][1] + s * math.sin(a), 4))
                if any(Point(q).buffer(r).distance(g) < dam for g, _ in hit):
                    continue
                if geo.via_ok(net, q, v["d"], v["drill"]) and all(geo.segment_ok(net, l, w, v["at"], q) for l, w in widths.items()):
                    site = q
                    break
            if site:
                break
        if not site:
            geo.add(*old)
            stuck.append(dict(net=net, at=v["at"], pad=f'{hit[0][1]["ref"]}.{hit[0][1]["num"]}'))
            continue
        moves.append(dict(net=net, old=v["at"], new=list(site)))
        tracks += [dict(net=net, layer=l, w=w, a=list(v["at"]), b=list(site)) for l, w in widths.items()]
        geo.add(geo.via_item(net, site, v["d"], v["drill"]), *(geo.track_item(net, l, w, [v["at"], site]) for l, w in widths.items()))
    return moves, tracks, stuck


def main() -> None:
    moves, tracks, stuck = plan(geomlib.load(sys.argv[1], sys.argv[2]))
    geomlib.write_ops(sys.argv[3], move_vias=moves, tracks=tracks)
    print("via_off_pad: moved", len(moves), "stubs", len(tracks), "no site", len(stuck), json.dumps(stuck))


if __name__ == "__main__":
    main()
