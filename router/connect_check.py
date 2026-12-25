"""Exact connectivity per net from export_geom json (pad polygons, tracks, vias, zone fills).
usage: python3 connect_check.py geom.json [out.txt]   -> nets with >1 island, island members"""
import collections
import json
import sys

from rcfg import CFG  # board-specific constants: config.yaml
from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree


def _poly(rings):
    p = Polygon(rings[0], rings[1:])
    return p if p.is_valid else p.buffer(0)


def islands(geom: dict, nets=None) -> dict[str, list[list[str]]]:
    """{net: [[pad, ...], ...]} for every net (of `nets`, if given) whose pads are not all joined; largest island first."""
    every = set(CFG["board"]["copper_layers"])
    items = collections.defaultdict(list)                      # net -> [(shape, layers, pad label or None)]
    for p in geom["pads"]:
        g = _poly([p["poly"]]) if len(p["poly"]) > 2 else Point(p["at"]).buffer(0.3)
        ls = every if p["drill"] or p["side"] == "both" else {"F.Cu"} if p["side"] == "top" else {"B.Cu"}
        items[p["net"]].append((g, ls, f"{p['ref']}.{p['num']}"))
    for t in geom["tracks"]:
        items[t["net"]].append((LineString(t["pts"]).buffer(t["w"] / 2), {t["layer"]}, None))
    for v in geom["vias"]:
        items[v["net"]].append((Point(v["at"]).buffer(v["d"] / 2), every, None))
    for f in geom.get("fills", []):
        items[f["net"]] += [(_poly(rings), {f["layer"]}, None) for rings in f["polys"] if rings and len(rings[0]) > 2]
    split = {}
    for net, its in items.items():
        if not net or (nets is not None and net not in nets):
            continue
        parent = list(range(len(its)))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        tree = STRtree([g for g, _, _ in its])
        for i, (g, ls, _) in enumerate(its):
            for j in tree.query(g.buffer(0.001)):
                if j > i and ls & its[j][1] and g.distance(its[j][0]) < 0.0001:
                    parent[find(i)] = find(int(j))
        groups = collections.defaultdict(list)
        for i, (_, _, label) in enumerate(its):
            if label:
                groups[find(i)].append(label)
        if len(groups) > 1:
            split[net] = sorted(groups.values(), key=len, reverse=True)
    return split


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as f:
        bad = islands(json.load(f))
    lines = [f"{net} {len(c)} {c}" for net, c in sorted(bad.items())] + [f"nets with islands: {len(bad)}"]
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    else:
        print("\n".join(lines))


if __name__ == "__main__":
    main()
