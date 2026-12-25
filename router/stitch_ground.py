"""stitch_ground.py: add ground stitching vias on a grid, only where they do not choke other nets.

usage: python stitch_ground.py geom.json board.kicad_pro ops.json
A via is placed when all of this holds: the net is poured on at least two layers at that point, every other net stays
clearance_mm (or its class clearance, if larger) away on all layers, the next via of the same net is pitch_mm away, and the
point is not between the pads of a part. stitch_planes.py connects stranded pads; this pass only adds return paths.
finish.ground_stitch in config.yaml sets the nets, the numbers and avoid boxes. Clearances that exist only as .kicad_dru
rules (isolation barriers) are not known here: draw them as avoid boxes, and let the DRC gate decide."""
import math
import sys

from shapely.geometry import MultiPoint, Point, box
from shapely.ops import unary_union
from shapely.prepared import prep

import geomlib
from geomlib import FIN, Geo, poly


def stitch(geo: Geo, cfg: dict | None = None):
    cfg = {**(FIN.get("ground_stitch") or {}), **(cfg or {})}
    nets = list(cfg.get("nets") or [])
    known = {f["net"] for f in geo.g["fills"]}
    if not nets or set(nets) - known:
        raise SystemExit(f"finish.ground_stitch.nets must name poured nets; not poured: {sorted(set(nets) - known) or 'none given'}")
    d, drill = float(cfg.get("d", 0.6)), float(cfg.get("drill", 0.3))
    step, pitch = float(cfg.get("grid_mm", 2.5)), float(cfg.get("pitch_mm", 4.0))
    clearance, inset = float(cfg.get("clearance_mm", 0.45)), float(cfg.get("inset_mm", 0.1))
    pads: dict[str, list] = {}
    for p in geo.g["pads"]:
        pads.setdefault(p["ref"], []).extend(p["poly"] or [p["at"]])
    blocked = [MultiPoint(pts).convex_hull.buffer(d / 2 + 0.2) for pts in pads.values()]
    blocked += [box(*b).buffer(d / 2) for b in cfg.get("avoid") or []]
    blocked = prep(unary_union(blocked))
    vias = []
    for net in nets:
        layers: dict[str, list] = {}
        for f in geo.g["fills"]:
            if f["net"] == net:
                layers.setdefault(f["layer"], []).extend(poly(r[0], r[1:]) for r in f["polys"])
        fills = [unary_union(ps).buffer(-(d / 2 + inset)) for ps in layers.values()]
        fills = [f for f in fills if not f.is_empty]
        if len(fills) < 2:
            continue
        x0, y0, x1, y1 = unary_union(fills).bounds
        fills = [prep(f) for f in fills]
        taken = [tuple(v["at"]) for v in geo.g["vias"] if v["net"] == net]
        for i in range(math.ceil(x0 / step), math.floor(x1 / step) + 1):
            for j in range(math.ceil(y0 / step), math.floor(y1 / step) + 1):
                at = (round(i * step, 3), round(j * step, 3))
                p = Point(at)
                if sum(f.contains(p) for f in fills) < 2 or blocked.contains(p) or any(math.dist(at, q) < pitch for q in taken):
                    continue
                ring = p.buffer(d / 2 + clearance)
                if any(o.net != net and o.geom.intersects(ring) for o in geo.near(ring, 0)) or not geo.via_ok(net, at, d, drill):
                    continue
                vias.append(dict(net=net, at=list(at), d=d, drill=drill))
                taken.append(at)
                geo.add(geo.via_item(net, at, d, drill))
    return vias


def main() -> None:
    vias = stitch(geomlib.load(sys.argv[1], sys.argv[2]))
    geomlib.write_ops(sys.argv[3], vias=vias)
    print("ground stitching vias", len(vias))


if __name__ == "__main__":
    main()
