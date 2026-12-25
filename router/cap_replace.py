"""cap_replace.py: re-place bottom-side parts out of an IC's pin-exit ring (planner, shapely + scipy).
usage: python cap_replace.py geom.json plan.json moves.json
geom.json: export_geom(_pcbnew) dump of the board to change. plan.json: strip plan (its nets are re-routed later).
Settings are in CFG below (IC, parts, ring width, grid, clearances).
Ring  = the IC's pin-tip box grown by RING mm, on both layers. A moved part (pads + its vias) may not touch it, except
        fully inside the "inner" box = pin-tip box shrunk by (pin length + INNER_MARGIN) (under the IC body).
Sites = 0.25 mm grid, 2 rotations. A site is legal when the part's courtyard (pad bbox + CY) and its vias keep CLR from
        every fixed obstacle on the bottom side / through all layers, and the courtyard stays >= EDGE from the board edge
        and inside the part's domain area.
Cost  = distance from the part's IC-side pad to the nearest IC pad on the same net (else to the IC centre).
Parts go to sites by linear_sum_assignment; pairwise conflicts between chosen sites are forbidden and it is solved again.
Each pad gets a via (size from config.yaml) at the pad's outer end, except pads whose net the router will route (plan nets):
those are reached by the router directly. Plane-net pads (fills on inner layers) drop into their plane."""
import sys, json, math, time
import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.geometry import Polygon, Point, LineString, box
from shapely.affinity import rotate, translate
from shapely.strtree import STRtree
from shapely.ops import unary_union
from rcfg import CFG as _RC
CFG = _RC

t0 = time.time()
CFG_GND = set(_RC['nets'].get('ground_nets', ['GND']))
CFG = dict(CFG['cap_replace'], via_d=CFG['via']['d'], via_dr=CFG['via']['drill'], domain=CFG['domains']['route_domain'])
G = json.load(open(sys.argv[1])); PL = json.load(open(sys.argv[2]))
ROUTED = {n['net'] for n in PL['nets']} | {t['net'] for t in PL.get('strip_tracks', [])} | {v['net'] for v in PL.get('strip_vias', [])}
PLANE = {f['net'] for f in G['fills'] if f['layer'].startswith('In')}
M = set(CFG['parts'])
def P(pts):
    p = Polygon(pts); return p if p.is_valid else p.buffer(0)

icp = [p for p in G['pads'] if p['ref'] == CFG['ic']]
ar = sorted(P(p['poly']).area for p in icp); med = ar[len(ar) // 2]
pins = [p for p in icp if P(p['poly']).area < 4 * med]
tip = unary_union([P(p['poly']) for p in pins]).envelope
x0, y0, x1, y1 = tip.bounds
ring = box(x0 - CFG['ring'], y0 - CFG['ring'], x1 + CFG['ring'], y1 + CFG['ring'])
k = CFG['pin_len'] + CFG['inner_margin']
inner = box(x0 + k, y0 + k, x1 - k, y1 - k)
forbid = ring.difference(inner)
icc = ((x0 + x1) / 2, (y0 + y1) / 2)
print('pin-tip box', [round(v, 3) for v in tip.bounds], 'ring', [round(v, 3) for v in ring.bounds], 'inner', [round(v, 3) for v in inner.bounds])

# board outline / domain
edge = None
for kz in G['keepouts']:
    if kz['name'] == CFG['domain']: edge = P(kz['outline'])
allxy = [q for p in G['pads'] for q in p['poly']]
bd = box(min(q[0] for q in allxy), min(q[1] for q in allxy), max(q[0] for q in allxy), max(q[1] for q in allxy))
okarea = (edge if edge is not None else bd).buffer(-CFG['edge'])

# moved parts: pads relative to part centre
part = {p['ref']: p for p in G['parts']}
mp = {}
for p in G['pads']:
    if p['ref'] in M: mp.setdefault(p['ref'], []).append(p)
near_m = unary_union([P(p['poly']).buffer(1.3) for r in M for p in mp[r]])

# fixed obstacles: (geom, kind) - bottom pads/courtyards of other parts, through pads, fixed vias, fixed B.Cu tracks
obs = []
cy_other = {}
for p in G['pads']:
    if p['ref'] in M: continue
    g = P(p['poly']) if len(p['poly']) > 2 else Point(p['at']).buffer(0.3)
    if p['side'] in ('bottom', 'both'): obs.append(g)
    if p['side'] == 'bottom': cy_other.setdefault(p['ref'], []).append(g)
for r, gs in cy_other.items(): obs.append(unary_union(gs).envelope.buffer(CFG['cy'], join_style=2))
for v in G['vias']:
    if v['net'] in ROUTED: continue                      # re-routed: stripped before routing
    if near_m.contains(Point(v['at'])) and v['net'] in {p['net'] for r in M for p in mp[r]}: continue   # the moved parts' own vias
    obs.append(Point(v['at']).buffer(v['d'] / 2))
for t in G['tracks']:
    if t['layer'] != 'B.Cu' or t['net'] in ROUTED: continue
    if near_m.intersects(LineString(t['pts'])) and t['net'] in {p['net'] for r in M for p in mp[r]}: continue
    obs.append(LineString(t['pts']).buffer(t['w'] / 2))
for kz in G['keepouts']:
    if (kz['name'] or '').startswith(CFG['domains']['area_prefix']): continue
    if 'B.Cu' in kz['layers']: obs.append(P(kz['outline']))
tree = STRtree(obs)
vobs = list(obs)
for p in G['pads']:
    if p['ref'] in M or p['side'] != 'top': continue
    vobs.append(P(p['poly']) if len(p['poly']) > 2 else Point(p['at']).buffer(0.3))
for t in G['tracks']:
    if t['layer'] == 'B.Cu' or t['net'] in ROUTED: continue
    vobs.append(LineString(t['pts']).buffer(t['w'] / 2))
for kz in G['keepouts']:
    if (kz['name'] or '').startswith(CFG['domains']['area_prefix']) or 'B.Cu' in kz['layers']: continue
    vobs.append(P(kz['outline']))
vtree = STRtree(vobs)
print('obstacles', len(obs), round(time.time() - t0, 1), 's')

def shape(ref, x, y, rot):
    """pads, vias and courtyard of part ref centred at (x,y) with extra rotation rot (deg)."""
    c = part[ref]['at']; out = []; vias = []
    for p in mp[ref]:
        g = translate(rotate(translate(P(p['poly']), -c[0], -c[1]), rot, origin=(0, 0)), x, y)
        ax, ay = p['at'][0] - c[0], p['at'][1] - c[1]
        a = math.radians(rot); rx, ry = ax * math.cos(a) - ay * math.sin(a), ax * math.sin(a) + ay * math.cos(a)
        L = math.hypot(rx, ry) or 1.0
        bx0, by0, bx1, by1 = g.bounds; half = max(bx1 - bx0, by1 - by0) / 2 if abs(rx) > abs(ry) else max(by1 - by0, bx1 - bx0) / 2
        ext = (abs(rx) / L) * (bx1 - bx0) / 2 + (abs(ry) / L) * (by1 - by0) / 2
        dv = ext + CFG['via_gap'] + CFG['via_d'] / 2
        need_via = p['net'] not in ROUTED
        vxy = (x + rx + rx / L * dv, y + ry + ry / L * dv)
        out.append(dict(num=p['num'], net=p['net'], g=g, at=(x + rx, y + ry), via=vxy if need_via else None))
        if need_via: vias.append(Point(vxy).buffer(CFG['via_d'] / 2))
    cy = unary_union([o['g'] for o in out]).envelope.buffer(CFG['cy'], join_style=2)
    return out, vias, cy

def legal(ref, x, y, rot):
    pads, vias, cy = shape(ref, x, y, rot)
    whole = unary_union([cy] + vias)
    if not okarea.contains(whole): return None
    if whole.intersects(forbid): return None
    q = whole.buffer(CFG['clr'])
    for i in tree.query(q):
        if obs[i].intersects(q): return None
    for vg in vias:
        qv = vg.buffer(CFG['clr'])
        for i in vtree.query(qv):
            if vobs[i].intersects(qv): return None
    return pads, vias, cy, whole

def icside(ref):
    nets = [p['net'] for p in mp[ref] if p['net'] not in CFG_GND]
    for n in nets:
        tg = [p for p in icp if p['net'] == n]
        if tg: return n, tg
    return (nets[0] if nets else None), []

refs = sorted(M)
g_ = CFG['grid']; S = CFG['search']
xs = np.arange(round((x0 - S) / g_) * g_, x1 + S + 1e-9, g_); ys = np.arange(round((y0 - S) / g_) * g_, y1 + S + 1e-9, g_)
sites = []; info = {}
kinds = {}
for r in refs:
    c_ = part[r]['at']; sig = tuple(sorted((round(p['at'][0] - c_[0], 2), round(p['at'][1] - c_[1], 2), round(P(p['poly']).area, 3), p['net'] in ROUTED) for p in mp[r]))
    kinds.setdefault(sig, []).append(r)
print('part kinds', len(kinds), 'grid', len(xs), 'x', len(ys))
cand = {r: [] for r in refs}
for sig, rs in kinds.items():
    rep = rs[0]
    for rot in (0, 90):
        for x in xs:
            for y in ys:
                if forbid.contains(Point(x, y)): continue
                L_ = legal(rep, float(x), float(y), rot)
                if L_ is None: continue
                for r in rs: cand[r].append((float(x), float(y), rot))
print('legal sites per part', {r: len(c) for r, c in cand.items()}, round(time.time() - t0, 1), 's')

def cost(r, x, y, rot):
    n, tg = icside(r)
    pads, _, _ = shape(r, x, y, rot)
    pp = next((p for p in pads if p['net'] == n), pads[0])
    if tg: return min(math.dist(pp['at'], t['at']) for t in tg)
    return math.dist(pp['at'], icc)

# candidate pool: best 400 per part
pool = {}
for r in refs:
    cs = sorted(cand[r], key=lambda s: cost(r, *s))[:400]; pool[r] = cs
allsites = sorted({s for r in refs for s in pool[r]})
sidx = {s: i for i, s in enumerate(allsites)}
BIG = 1e6
C = np.full((len(refs), len(allsites)), BIG)
for i, r in enumerate(refs):
    for s in pool[r]: C[i, sidx[s]] = cost(r, *s)
banned = set()
geo = {}
for it in range(200):
    Cm = C.copy()
    for (i, j) in banned: Cm[i, j] = BIG
    ri, cj = linear_sum_assignment(Cm)
    chosen = {refs[i]: allsites[j] for i, j in zip(ri, cj)}
    if any(Cm[i, j] >= BIG for i, j in zip(ri, cj)): print('no legal assignment for some parts'); break
    shp = {}
    for r, s in chosen.items():
        k_ = (r, s)
        if k_ not in geo: geo[k_] = legal(r, *s)
        shp[r] = geo[k_][3].buffer(CFG['clr'] / 2)
    conf = []
    rl = list(chosen)
    for a in range(len(rl)):
        for b in range(a + 1, len(rl)):
            if shp[rl[a]].intersects(shp[rl[b]]): conf.append((rl[a], rl[b]))
    if not conf: break
    for a, b in conf:   # the dearer of each conflicting pair may not use any site that hits the cheaper one's shape
        ia, ib = refs.index(a), refs.index(b)
        ca, cb = C[ia, sidx[chosen[a]]], C[ib, sidx[chosen[b]]]
        lo, hi = (b, a) if ca >= cb else (a, b)
        ih = refs.index(hi); wl = shp[lo]
        for s2 in pool[hi]:
            k2 = (hi, s2)
            if k2 not in geo: geo[k2] = legal(hi, *s2)
            if geo[k2] is None or geo[k2][3].buffer(CFG['clr'] / 2).intersects(wl): banned.add((ih, sidx[s2]))
print('assignment rounds', it + 1, 'conflicts left', len(conf), round(time.time() - t0, 1), 's')

moves = []
for r in refs:
    s = chosen[r]; pads, vias, cy, _ = geo[(r, s)]
    n, tg = icside(r)
    moves.append(dict(ref=r, at=[round(s[0], 4), round(s[1], 4)], rot_add=s[2], old_at=part[r]['at'], ic_net=n,
                      cost_mm=round(cost(r, *s), 3), inward=inner.contains(cy),
                      pads=[dict(num=p['num'], net=p['net'], at=[round(p['at'][0], 4), round(p['at'][1], 4)],
                                 via=[round(p['via'][0], 4), round(p['via'][1], 4)] if p['via'] else None) for p in pads]))
    print(f"{r:11s} -> ({s[0]:.2f},{s[1]:.2f}) +{s[2]:3d}deg  {'inward' if moves[-1]['inward'] else 'outward'}  pin dist {moves[-1]['cost_mm']:.2f} mm  ({n})")
json.dump(dict(cfg=CFG, ring=list(ring.bounds), inner=list(inner.bounds), moves=moves,
               max_cost_mm=max(m['cost_mm'] for m in moves), wall_s=round(time.time() - t0, 1)), open(sys.argv[3], 'w'), indent=1)
print('max cap-to-pin', max(m['cost_mm'] for m in moves), 'mm; wall', round(time.time() - t0, 1), 's')
