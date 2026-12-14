"""Exact connectivity per net from export_geom json (pads polygons, tracks, vias; zones by fill polygons).
usage: python3 connect_check.py geom.json [out.txt]   -> nets with >1 island, island members"""
import sys, json, collections
from rcfg import CFG   # board-specific constants: config.yaml
from shapely.geometry import Polygon, LineString, Point
from shapely.strtree import STRtree
G = json.load(open(sys.argv[1]))
def P(pts):
    p = Polygon(pts); return p if p.is_valid else p.buffer(0)
items = collections.defaultdict(list)   # net -> [(geom, layers, label)]
ALL = set(CFG['board']['copper_layers'])
for p in G['pads']:
    if not p['net']: continue
    g = P(p['poly']) if len(p['poly']) > 2 else Point(p['at']).buffer(0.3)
    items[p['net']].append((g, ALL if p['drill'] else ({'F.Cu'} if p['side'] == 'top' else {'B.Cu'}), '%s.%s' % (p['ref'], p['num'])))
for t in G['tracks']:
    items[t['net']].append((LineString(t['pts']).buffer(t['w'] / 2), {t['layer']}, None))
for v in G['vias']:
    items[v['net']].append((Point(v['at']).buffer(v['d'] / 2), ALL, None))
for f in G.get('fills', []):
    for poly in f['polys']:
        if len(poly) > 2: items[f['net']].append((P(poly), {f['layer']}, None))
bad = []
for net, its in items.items():
    if not net or not any(l for _, _, l in its): continue
    n = len(its); par = list(range(n))
    def fd(a):
        while par[a] != a: par[a] = par[par[a]]; a = par[a]
        return a
    tree = STRtree([g for g, _, _ in its])
    for i, (g, ls, _) in enumerate(its):
        for j in tree.query(g.buffer(0.001)):
            if j > i and (ls & its[j][1]) and g.distance(its[j][0]) < 0.002: par[fd(i)] = fd(j)
    comp = collections.defaultdict(list)
    for i, (_, _, l) in enumerate(its):
        if l: comp[fd(i)].append(l)
    if len(comp) > 1: bad.append((net, sorted(comp.values(), key=len, reverse=True)))
out = open(sys.argv[2], 'w') if len(sys.argv) > 2 else sys.stdout
for net, c in sorted(bad): print(net, len(c), c, file=out)
print('nets with islands:', len(bad), file=out)
