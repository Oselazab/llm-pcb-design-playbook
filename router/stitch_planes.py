"""stitch_planes.py: drop stranded plane-net copper into its plane with a via and a short stub.

usage: python stitch_planes.py geom.json drc.json board.kicad_pro ops.json
For every end of a DRC "unconnected" item on a plane net that has no via of its net within 0.3 mm, take the nearest legal
site 0.5-2.5 mm away. A site is legal when the via and the stub clear all foreign copper exactly, the hole keeps its gap
to every hole, and the via lands inside a filled polygon of the net on the plane layer (largest polygons first).
finish.stitch in config.yaml: inset_mm (distance kept from the fill's edge), polygons (how many are tried), stub_w."""
import json
import math
import sys
from pathlib import Path

from shapely.geometry import Point

import geomlib
from geomlib import CFG, FIN, Geo, net_in, poly


def stitch(geo: Geo, drc: dict):
    st = dict(FIN.get("stitch") or {})
    inset, tries, w = float(st.get("inset_mm", 0.1)), int(st.get("polygons", 1)), float(st.get("stub_w", 0.2))
    d, drill = float(CFG["via"]["d"]), float(CFG["via"]["drill"])
    planes = geo.plane_layer()
    fills: dict[str, list] = {}
    for f in geo.g["fills"]:
        if planes.get(f["net"]) == f["layer"]:
            fills.setdefault(f["net"], []).extend(poly(r[0], r[1:]) for r in f["polys"])
    for ps in fills.values():
        ps.sort(key=lambda p: -p.area)
    via_at = [(v["net"], tuple(v["at"])) for v in geo.g["vias"]]
    tracks, vias, failed, done = [], [], [], []

    def site(net, at, layer):
        for f in fills.get(net, [])[:tries]:
            inner = f.buffer(-inset)
            if inner.is_empty or inner.distance(Point(at)) > 2.6:
                continue
            for r in range(5, 26):
                for k in range(24):
                    th = math.pi * k / 12
                    p = (round(at[0] + r / 10 * math.cos(th), 3), round(at[1] + r / 10 * math.sin(th), 3))
                    if inner.contains(Point(p)) and geo.via_ok(net, p, d, drill) and geo.segment_ok(net, layer, w, at, p):
                        return p
        return None

    for u in drc["unconnected_items"]:
        for it in u["items"]:
            net, at = net_in(it["description"]), (it["pos"]["x"], it["pos"]["y"])
            if net not in planes or it["description"].startswith("Zone") or any(math.dist(at, q) < 0.05 for q in done):
                continue
            done.append(at)
            if any(n == net and math.dist(at, q) < 0.3 for n, q in via_at):
                continue
            layer = "B.Cu" if "on B.Cu" in geomlib.std_layers(it["description"], geo.g) else "F.Cu"
            p = site(net, at, layer)
            if p is None:
                failed.append(dict(net=net, at=at))
                continue
            vias.append(dict(net=net, at=list(p), d=d, drill=drill))
            tracks.append(dict(net=net, layer=layer, a=list(at), b=list(p), w=w))
            geo.add(geo.via_item(net, p, d, drill), geo.track_item(net, layer, w, [at, p]))
            via_at.append((net, p))
    return tracks, vias, failed


def main() -> None:
    geo = geomlib.load(sys.argv[1], sys.argv[3])
    tracks, vias, failed = stitch(geo, json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
    geomlib.write_ops(sys.argv[4], tracks=tracks, vias=vias)
    print("stitched", len(vias), "no site", len(failed), failed)


if __name__ == "__main__":
    main()
