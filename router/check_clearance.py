"""check_clearance.py: exact (shapely) clearance check of a router output against the board geometry.
usage: python check_clearance.py geom_exits.json plan.json route_out.json [gated_out.json]
Every new track/via is checked against all copper of other nets: pads, existing tracks/vias, keepouts, and the other new items.
Clearance is max(own, other) from the plan's .kicad_pro classes and the plan's per-net clr. Exit items that are already in the
geometry file are skipped as duplicates. Prints the violation count, the worst gap and the nets involved."""
import sys, json, fnmatch
from rcfg import CFG   # board-specific constants: config.yaml
from shapely.geometry import Polygon, Point, LineString
from shapely.strtree import STRtree
G = json.load(open(sys.argv[1])); PL = json.load(open(sys.argv[2])); O = json.load(open(sys.argv[3]))
PRO = json.load(open(PL['pro']))['net_settings']; CLS = {c['name']: c for c in PRO['classes']}; BASE = PL.get('base_clr', 0.1)
spec = {s['net']: s.get('clr', 0.1) for s in PL['nets']}; _c = {}
def clr(n):
    if not n: return BASE
    if n not in _c:
        c = 'Default'
        for p in PRO['netclass_patterns']:
            if fnmatch.fnmatchcase(n, p['pattern']): c = p['netclass']; break
        _c[n] = max(BASE, CLS[c].get('clearance', BASE), spec.get(n, 0))
    return _c[n]
def poly(pts):
    p = Polygon(pts); return p if p.is_valid else p.buffer(0)
ALL = set(CFG['board']['copper_layers'])
items = []   # (geom, net, layers, is_new, label)
for p in G['pads']:
    items.append((poly(p['poly']) if len(p['poly']) > 2 else Point(p['at']).buffer(0.3), p['net'] or '', ALL if p['drill'] else ({'F.Cu'} if p['side'] == 'top' else {'B.Cu'}), False, 'pad ' + p['ref'] + '.' + p['num']))
for t in G['tracks']: items.append((LineString(t['pts']).buffer(t['w'] / 2), t['net'], {t['layer']}, False, 'track'))
for v in G['vias']: items.append((Point(v['at']).buffer(v['d'] / 2), v['net'], ALL, False, 'via'))
for k in G['keepouts']:
    if (k['name'] or '').startswith(CFG['domains']['area_prefix']): continue
    items.append((poly(k['outline']), None, set(k['layers']) & ALL or ALL, False, 'keepout ' + str(k['name'])))
n_old = len(items)
for t in O['tracks']:
    if t.get('exit'): continue
    items.append((LineString([t['a'], t['b']]).buffer(t['w'] / 2), t['net'], {t['layer']}, True, 'new track'))
for v in O['vias']:
    if v.get('exit'): continue
    items.append((Point(v['at']).buffer(v['d'] / 2), v['net'], ALL, True, 'new via'))
tree = STRtree([i[0] for i in items])
viol = []; seen = set()
for a in range(n_old, len(items)):
    g, n, ls, _, lab = items[a]
    for b in tree.query(g.buffer(0.5)):
        if b == a or (b, a) in seen: continue
        g2, n2, ls2, new2, lab2 = items[b]
        if n2 == n or not (ls & ls2): continue
        need = max(clr(n), clr(n2)) if n2 is not None else clr(n)
        d = g.distance(g2)
        if d < need - 0.002:
            seen.add((a, b)); viol.append((round(need - d, 3), n, n2, lab, lab2, [round(c, 2) for c in g.centroid.coords[0]]))
viol.sort(reverse=True)
nets = sorted(set(v[1] for v in viol))
print('new items', len(items) - n_old, 'violations', len(viol), 'worst shortfall mm', viol[0][0] if viol else 0, 'nets involved', len(nets))
for v in viol[:25]: print(' ', v)
json.dump(dict(violations=viol, nets=nets), open(sys.argv[3][:-5] + '_drc.json', 'w'), indent=1)
if len(sys.argv) > 4:   # gate: write a copy without the new copper of every net that has a violation
    bad = set(v[1] for v in viol)
    O2 = dict(O); O2['tracks'] = [t for t in O['tracks'] if t.get('exit') or t['net'] not in bad]
    O2['vias'] = [v for v in O['vias'] if v.get('exit') or v['net'] not in bad]
    O2['failed'] = dict(O['failed']); O2['failed'].update({n: 'dropped (exact clearance)' for n in bad})
    json.dump(O2, open(sys.argv[4], 'w')); print('gated output', sys.argv[4], 'dropped nets', sorted(bad))
