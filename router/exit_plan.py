"""exit_plan.py: pin-exit planner for the fine-pitch ICs listed in config.yaml (exit_plan.ics).
usage: python exit_plan.py inputs/g_clean.json inputs/fr_clean.json inputs/g_exits.json runs/exits.json
Each signal pin with an open net gets a 0.10 mm stub straight out of the pad. The stub ends either
 - at a short fan-out point on F.Cu, when every other pad of the net is a top/through pad lying outward of the pin, or
 - at a via (size from config.yaml) on one of 3 staggered rings of candidate sites outside the pin row.
Sites and stubs are checked with exact geometry against all hard copper: pads on both sides (also the bottom caps
under the IC), tracks, vias, keepouts and reserve areas. Clearance is max(own, other) per net class, read from the .kicad_pro
named in the plan's "pro" key, so a plan with other class clearances gives other exits.
Pins go to sites by min-cost matching (scipy linear_sum_assignment). The cost is stub length, plus a penalty for leaving
the pin's own lane (order along the side), plus a penalty for each neighbour lane crossed. Then pairwise conflicts
between assigned exits are removed by forbidding the dearer pair, and the matching is solved again.
Output: g_exits.json is the geometry with the exits added as fixed copper (tracks w=0.1, vias flagged "exit": true).
exits.json lists every pin with its exit or the reason it has none.
Via-in-pad is off unless finish.via_in_pad.preset is set in config.yaml (or the plan has a "vip" key, or EXIT_SET overrides
it): mode "fallback" gives a via in the pad only to pins the ring leaves without an exit; mode "all" tries the pad first."""
import sys, json, re, math, fnmatch, time, os
from rcfg import CFG   # board-specific constants: config.yaml
import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.geometry import Polygon, Point, LineString
from shapely.strtree import STRtree
from shapely.ops import unary_union

t0 = time.time()
G = json.load(open(sys.argv[1])); PL = json.load(open(sys.argv[2]))
PL.update(json.loads(os.environ.get('EXIT_SET', '{}')))   # plan-key overrides, e.g. EXIT_SET={"vip":{"preset":"small_via","refs":["IC1"]}}
ICS = tuple(CFG['exit_plan']['ics'])
W_STUB, VIA_D, VIA_DR = CFG['exit_plan']['stub_w'], CFG['via']['d'], CFG['via']['drill']
# ---- via-in-pad preset: fab-dependent numbers come from templates/via_in_pad_presets.json, never from this script ----
VIP = {**((CFG.get('finish') or {}).get('via_in_pad') or {}), **(PL.get('vip') or {})}
if VIP.get('preset'):
    _pf = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates', 'via_in_pad_presets.json')
    VIP = {**json.load(open(VIP.get('presets', _pf), encoding='utf-8'))['presets'][VIP['preset']], **VIP}
    VIP.setdefault('mode', 'fallback'); VIP.setdefault('refs', list(ICS))
    _miss = [k for k in ('d', 'drill', 'clr', 'hole_clr', 'hole_to_hole') if VIP.get(k) is None]
    if _miss: raise SystemExit(f'via-in-pad preset {VIP["preset"]} has no value for {_miss}: fill them from the fab before use')
    print('via-in-pad ON:', {k: VIP[k] for k in ('preset', 'refs', 'mode', 'd', 'drill', 'clr', 'hole_clr', 'hole_to_hole')}, flush=True)
else:
    VIP = {}
PRO = json.load(open(PL.get('pro', CFG['paths']['kicad_pro'])))['net_settings']
CLS = {c['name']: c for c in PRO['classes']}; BASECLR = PL.get('base_clr', 0.1)
spec_clr = {s['net']: s.get('clr', 0.1) for s in PL['nets']}
_cc = {}
def ncls(n):
    if n in _cc: return _cc[n]
    c = 'Default'
    for p in (PRO.get('netclass_patterns') or []):
        if fnmatch.fnmatchcase(n, p['pattern']): c = p['netclass']; break
    _cc[n] = CLS[c]; return CLS[c]
def nclr(n): return max(BASECLR, ncls(n).get('clearance', BASECLR)) if n else BASECLR
def myclr(n): return max(spec_clr.get(n, 0.1), nclr(n))
def poly(pts):
    p = Polygon(pts); return p if p.is_valid else p.buffer(0)

signal = set(s['net'] for s in PL['nets'])
pads_of = {}
for p in G['pads']:
    if p['net']: pads_of.setdefault(p['net'], []).append(p)

# ---- movable plane fan-out (plane-net vias + stubs near the ICs that serve only IC pins) ----
# A track/via component of a plane net is movable when it lies within 3 mm of an IC, touches only pads of the ICs
# (no caps or other parts) and its net has a fill to drop a via into. Its IC pins then join the assignment as plane
# pins: one via each, on their own net, inside the net's fill, within PLANE_R of the pad end.
# A supply net without a fill stays fixed.
PLANE_NETS = tuple(PL.get('exit_plane_nets', CFG['nets']['plane_nets'])); PLANE_R = CFG['exit_plan']['plane_radius']
FILL = {}
for f in G['fills']:
    for pp in f['polys']:
        try: FILL.setdefault(f['net'], []).append(poly(pp[0]))
        except Exception: pass
ic_box = {}; ic_body = {}; ep_pad = {}
KEEP_PINS = set(tuple(x) for x in json.loads(os.environ.get('EXIT_KEEP_PINS', '[]')))   # plane pins that keep their old fan-out
for ref in ICS:
    ps = [p for p in G['pads'] if p['ref'] == ref]
    ar = [poly(p['poly']).area for p in ps]; ep_pad[ref] = ps[int(np.argmax(ar))]['num'] if max(ar) > 4 * float(np.median(ar)) else None
    ic_body[ref] = Polygon([(min(p['at'][0] for p in ps), min(p['at'][1] for p in ps)), (max(p['at'][0] for p in ps), min(p['at'][1] for p in ps)),
                            (max(p['at'][0] for p in ps), max(p['at'][1] for p in ps)), (min(p['at'][0] for p in ps), max(p['at'][1] for p in ps))])
    ic_box[ref] = Polygon([(min(p['at'][0] for p in ps), min(p['at'][1] for p in ps)), (max(p['at'][0] for p in ps), min(p['at'][1] for p in ps)),
                           (max(p['at'][0] for p in ps), max(p['at'][1] for p in ps)), (min(p['at'][0] for p in ps), max(p['at'][1] for p in ps))]).buffer(CFG['exit_plan']['ic_zone_mm'])
zone = unary_union([ic_box[r] for r in ICS])
cand = [('t', i, LineString(t['pts']).buffer(t['w'] / 2 + 0.005), t['net']) for i, t in enumerate(G['tracks'])
        if t['net'] in PLANE_NETS and t['net'] in FILL and zone.contains(LineString(t['pts']))]
cand += [('v', i, Point(v['at']).buffer(v['d'] / 2 + 0.005), v['net']) for i, v in enumerate(G['vias'])
         if v['net'] in PLANE_NETS and v['net'] in FILL and zone.contains(Point(v['at']))]
par = list(range(len(cand)))
def _f(a):
    while par[a] != a: par[a] = par[par[a]]; a = par[a]
    return a
ct = STRtree([c[2] for c in cand])
for a in range(len(cand)):
    for b in ct.query(cand[a][2]):
        if b > a and cand[b][3] == cand[a][3] and cand[a][2].intersects(cand[b][2]): par[_f(a)] = _f(b)
comps = {}
for a in range(len(cand)): comps.setdefault(_f(a), []).append(a)
pad_geo = [(poly(p['poly']) if len(p['poly']) > 2 else Point(p['at']).buffer(0.3), p) for p in G['pads']]
pt = STRtree([g for g, _ in pad_geo])
rm_t, rm_v, plane_pins = set(), set(), set()
for comp in comps.values():
    geo = [cand[a][2] for a in comp]; net = cand[comp[0]][3]; touched = []
    for gg in geo:
        for k in pt.query(gg):
            if pad_geo[k][1]['net'] == net and pad_geo[k][0].intersects(gg): touched.append(pad_geo[k][1])
    if not touched or any(p['ref'] not in ICS for p in touched): continue
    if any(p['num'] == ep_pad[p['ref']] for p in touched): continue                       # exposed-pad thermal vias stay
    if any((p['ref'], p['num']) in KEEP_PINS for p in touched): continue
    if any(cand[a][0] == 'v' and any(b.contains(Point(G['vias'][cand[a][1]]['at'])) for b in ic_body.values()) for a in comp): continue
    if not any(cand[a][0] == 'v' for a in comp): continue
    for a in comp: (rm_t if cand[a][0] == 't' else rm_v).add(cand[a][1])
    for p in touched: plane_pins.add((p['ref'], p['num']))
removed = dict(tracks=[G['tracks'][i] for i in sorted(rm_t)], vias=[G['vias'][i] for i in sorted(rm_v)])
G = dict(G); G['tracks'] = [t for i, t in enumerate(G['tracks']) if i not in rm_t]; G['vias'] = [v for i, v in enumerate(G['vias']) if i not in rm_v]
print('movable plane fan-out: removed', len(rm_t), 'tracks', len(rm_v), 'vias; plane pins', len(plane_pins), flush=True)

# ---- static obstacles: (geometry, net, layers) ----
ALL = set(CFG['board']['copper_layers'])   # a through via needs room on every copper layer, plane layers included
obs = []
for p in G['pads']:
    g = poly(p['poly']) if len(p['poly']) > 2 else Point(p['at']).buffer(0.3)
    ls = ALL if p['drill'] else ({'F.Cu'} if p['side'] == 'top' else {'B.Cu'})
    obs.append((g, p['net'] or '', ls))
for t in G['tracks']: obs.append((LineString(t['pts']).buffer(t['w'] / 2), t['net'], {t['layer']}))
for v in G['vias']: obs.append((Point(v['at']).buffer(v['d'] / 2), v['net'], ALL))
for k in G['keepouts']:
    if (k['name'] or '').startswith(CFG['domains']['area_prefix']): continue
    obs.append((poly(k['outline']), None, set(k['layers']) & ALL or ALL))
for r in (json.load(open(PL['reserve'])) if PL.get('reserve') else []):
    if r['net'] == '': obs.append((poly(r['poly']), None, {'F.Cu'} | {'VIA'}))
tree = STRtree([o[0] for o in obs])

def _hr(dr): return (max(dr) if isinstance(dr, (list, tuple)) else float(dr)) / 2
HOLES = [(Point(p['at']), _hr(p['drill']), p['net'] or '') for p in G['pads'] if p['drill']]   # every drilled hole (any net)
HOLES += [(Point(v['at']), v['drill'] / 2, v['net']) for v in G['vias']]
EXTRA = []   # via-in-pad copper placed by this run, seen by later legal() checks: (geom, net, layers)

def legal(geom, net, layers, r_clr):
    """geom is the centre geometry (line or point) with half-width r; True if it clears all static copper."""
    c = myclr(net)
    for i in tree.query(geom.buffer(r_clr + 0.5)):
        g, n2, ls = obs[i]
        if n2 == net: continue
        if not (ls & layers) and not ('VIA' in ls and layers == ALL): continue
        d = c if n2 is None else max(c, nclr(n2))
        if g.distance(geom) < r_clr + d - 1e-4: return False
    for g, n2, ls in EXTRA:
        if n2 == net or not (ls & layers): continue
        if g.distance(geom) < r_clr + max(c, nclr(n2)) - 1e-4: return False
    return True

def vip_place(ref, pins, n, nst, record):
    """Via-in-pad for these signal pins of one IC side (n = the side's outward normal). Returns {pad num: [x, y]}."""
    d, dr, hc, hh = VIP['d'], VIP['drill'], VIP['hole_clr'], VIP['hole_to_hole']
    done = {}
    for p in pins:
        net = p['net']; c = np.array(p['at']); pg = poly(p['poly']); cl = max(VIP['clr'], myclr(net))
        al = [float(np.dot(np.array(q) - c, n)) for q in p['poly']]
        off = max(0.0, (max(al) - min(al)) / 2 - d / 2)
        for xy in ([c + n * off, c - n * off, c] if off > 1e-3 else [c]):
            xy = np.round(xy, 4); pt = Point(xy.tolist())
            if not pg.contains(pt) or not legal(pt, net, ALL, d / 2): continue
            if any(obs[i][1] not in (None, net) and obs[i][0].distance(pt) < dr / 2 + hc - 1e-4
                   for i in tree.query(pt.buffer(dr / 2 + hc + 0.5))): continue          # hole to other-net copper, any layer
            if any(abs(hp.x - pt.x) < 2 and abs(hp.y - pt.y) < 2 and hp.distance(pt) < hr + dr / 2 + hh - 1e-4
                   for hp, hr, hn in HOLES): continue                                      # hole to hole, any net
            if any(tk['net'] != net and LineString(tk['pts']).distance(pt) < tk['w'] / 2 + d / 2 + max(cl, myclr(tk['net'])) - 1e-4
                   for tk in new_tracks): continue
            if any((v['net'] != net and Point(v['at']).distance(pt) < v['d'] / 2 + d / 2 + max(cl, myclr(v['net'])) - 1e-4)
                   or Point(v['at']).distance(pt) < v['drill'] / 2 + dr / 2 + hh - 1e-4 for v in new_vias): continue
            done[p['num']] = xy.tolist()
            new_vias.append(dict(net=net, at=xy.tolist(), d=d, drill=dr, exit=True, vip=True))
            HOLES.append((pt, dr / 2, net)); EXTRA.append((pt.buffer(d / 2), net, ALL))
            if record: exits.append(dict(ref=ref, pad=p['num'], net=net, kind='vip', end=xy.tolist()))
            nst['vip'] = nst.get('vip', 0) + 1
            break
    return done

exits = []; new_tracks = []; new_vias = []; stats = {}
for ref in ICS:
    part = next(p for p in G['parts'] if p['ref'] == ref); cx, cy = part['at']
    pads = [p for p in G['pads'] if p['ref'] == ref]
    area = [poly(p['poly']).area for p in pads]
    ep = max(area) > 4 * float(np.median(area))
    pins = [p for p, a in zip(pads, area) if not (ep and a == max(area))]
    hx = max(abs(p['at'][0] - cx) for p in pins) or 1.0; hy = max(abs(p['at'][1] - cy) for p in pins) or 1.0   # single-row parts
    sides = {}
    for p in pins:
        dx, dy = (p['at'][0] - cx) / hx, (p['at'][1] - cy) / hy
        n = (np.sign(dx), 0.0) if abs(dx) >= abs(dy) else (0.0, np.sign(dy))
        sides.setdefault(n, []).append(p)
    nst = dict(pins=0, via=0, fan=0, none=0)
    for n, sp in sides.items():
        n = np.array(n); t = np.array([-n[1], n[0]])
        def pend(p):   # outer end of the pad along n
            c = np.array(p['at']); return c + n * max(float(np.dot(np.array(q) - c, n)) for q in p['poly'])
        row = max(float(np.dot(pend(p), n)) for p in sp)
        sp.sort(key=lambda p: float(np.dot(p['at'], t)))
        todo = [p for p in sp if p['net'] in signal and len(pads_of.get(p['net'], [])) > 1]
        planes = [p for p in sp if (ref, p['num']) in plane_pins]
        nst['pins'] += len(todo); nst.setdefault('plane', 0); nst.setdefault('plane_ok', 0); nst['plane'] += len(planes)
        if not todo and not planes: continue
        alongs = [float(np.dot(p['at'], t)) for p in sp]; pitch = float(np.median(np.diff(alongs))) if len(alongs) > 1 else 0.5
        # fan-out-only pins: every other pad is on F.Cu (top or through) and lies outward of this pin
        via_pins = list(planes)
        for p in todo:
            others = [q for q in pads_of[p['net']] if q is not p]
            outward = all((q['drill'] or q['side'] == 'top') and np.dot(np.array(q['at']) - pend(p), n) > 0.5 for q in others)
            if outward:
                a = pend(p) + n * 0.25; ln = LineString([p['at'], a.tolist()])
                if legal(ln, p['net'], {'F.Cu'}, W_STUB / 2):
                    new_tracks.append(dict(net=p['net'], layer='F.Cu', pts=[p['at'], [round(a[0], 4), round(a[1], 4)]], w=W_STUB, arc=False, exit=True))
                    exits.append(dict(ref=ref, pad=p['num'], net=p['net'], kind='fanout', end=a.round(4).tolist())); nst['fan'] += 1; continue
            via_pins.append(p)
        if VIP and ref in VIP['refs'] and VIP['mode'] == 'all':
            done = vip_place(ref, [p for p in via_pins if (ref, p['num']) not in plane_pins], n, nst, True)
            via_pins = [p for p in via_pins if p['num'] not in done]
        if not via_pins: continue
        # candidate via sites: 3 staggered rings outside the pin row
        cmax = max(myclr(p['net']) for p in via_pins)
        s = VIA_D + 2 * cmax + W_STUB + 0.02          # along spacing: one stub lane fits between two vias
        g0 = VIA_D / 2 + cmax + 0.05                    # ring 0 clears the pad ends
        gap = 0.5; NR = int(PL.get('exit_rings', CFG['exit_plan']['rings'])); step = CFG['exit_plan']['ring_step']   # dense candidates; spacing is enforced by the exact conflict check
        lo, hi = min(alongs) - 1.2, max(alongs) + 1.2
        sites = []
        for k in range(NR):
            a = lo + (step / 2) * (k % 2)
            while a <= hi:
                sites.append((k, (n * (row + g0 + k * gap) + t * a)))
                a += step
        P = len(via_pins); S = len(sites); BIG = 1e6
        cost = np.full((P, S), BIG); geo = {}
        isplane = [(ref, p['num']) in plane_pins for p in via_pins]
        for i, p in enumerate(via_pins):
            pa = float(np.dot(p['at'], t)); A = pend(p) + n * 0.12
            for j, (k, xy) in enumerate(sites):
                sa = float(np.dot(xy, t))
                if abs(sa - pa) > 1.8 + k * 0.6: continue
                if isplane[i]:   # plane pin: own-net via inside the net's fill, within PLANE_R of the pad end
                    if np.hypot(*(xy - pend(p))) > PLANE_R: continue
                    if not any(fp.contains(Point(xy.tolist())) for fp in FILL[p['net']]): continue
                pts = [p['at'], A.tolist(), xy.tolist()]
                ln = LineString(pts); vp = Point(xy.tolist())
                if not legal(ln, p['net'], {'F.Cu'}, W_STUB / 2): continue
                if not legal(vp, p['net'], ALL, VIA_D / 2): continue
                lanes = abs(sa - pa) / pitch          # neighbour lanes crossed by the dogleg
                cost[i, j] = ln.length + 0.4 * lanes + 0.15 * k + (0.5 if isplane[i] else 0.0)
                geo[i, j] = (pts, xy)
        # matching + conflict removal
        for it in range(400):
            ri, cj = linear_sum_assignment(cost)
            sel = [(i, j) for i, j in zip(ri, cj) if cost[i, j] < BIG]
            shapes = {i: (LineString(geo[i, j][0]), Point(geo[i, j][1].tolist())) for i, j in sel}
            bads = set(); bad = None
            for a_ in range(len(sel)):
                for b_ in range(a_ + 1, len(sel)):
                    i1, j1 = sel[a_]; i2, j2 = sel[b_]
                    n1, n2 = via_pins[i1]['net'], via_pins[i2]['net']
                    if n1 == n2: continue
                    d = max(myclr(n1), myclr(n2)) - 1e-4
                    l1, v1 = shapes[i1]; l2, v2 = shapes[i2]
                    if (l1.distance(l2) < W_STUB + d or l1.distance(v2) < W_STUB / 2 + VIA_D / 2 + d
                            or v1.distance(l2) < W_STUB / 2 + VIA_D / 2 + d or v1.distance(v2) < VIA_D + d):
                        bads.add((i1, j1) if cost[i1, j1] >= cost[i2, j2] else (i2, j2))
            if not bads: break
            for b in bads: cost[b] = BIG
        # also check against fan-out stubs already placed on this IC
        fan_geo = [(LineString(tk['pts']), tk['net']) for tk in new_tracks if tk.get('exit')]
        for i, j in sel:
            p = via_pins[i]; pts, xy = geo[i, j]; l1 = LineString(pts); v1 = Point(xy.tolist())
            if any(fn != p['net'] and (fl.distance(l1) < W_STUB + max(myclr(fn), myclr(p['net'])) - 1e-4 or
                                       fl.distance(v1) < W_STUB / 2 + VIA_D / 2 + max(myclr(fn), myclr(p['net'])) - 1e-4)
                   for fl, fn in fan_geo): continue
            pr = [[round(x, 4), round(y, 4)] for x, y in pts]
            for a_, b_ in zip(pr, pr[1:]):
                if a_ != b_: new_tracks.append(dict(net=p['net'], layer='F.Cu', pts=[a_, b_], w=W_STUB, arc=False, exit=True))
            new_vias.append(dict(net=p['net'], at=pr[-1], d=VIA_D, drill=VIA_DR, exit=True))
            exits.append(dict(ref=ref, pad=p['num'], net=p['net'], kind='plane_via' if isplane[i] else 'via', ring=sites[j][0], end=pr[-1]))
            nst['plane_ok' if isplane[i] else 'via'] += 1
        got = {i for i, j in sel}
        for i, p in enumerate(via_pins):
            if not any(e['ref'] == ref and e['pad'] == p['num'] for e in exits):
                exits.append(dict(ref=ref, pad=p['num'], net=p['net'], kind='plane_none' if isplane[i] else 'none',
                                  why='no legal site' if np.all(cost[i] >= BIG) else 'conflict'))
                nst['plane_none' if isplane[i] else 'none'] = nst.get('plane_none' if isplane[i] else 'none', 0) + 1
        if VIP and ref in VIP['refs'] and VIP['mode'] == 'fallback':
            nopads = {e['pad'] for e in exits if e['ref'] == ref and e['kind'] == 'none'}
            done = vip_place(ref, [p for p in via_pins if p['num'] in nopads], n, nst, False)
            for e in exits:
                if e['ref'] == ref and e['kind'] == 'none' and e['pad'] in done:
                    e['kind'] = 'vip'; e['end'] = done[e['pad']]; e.pop('why', None); nst['none'] -= 1
    stats[ref] = nst
    print(ref, nst, flush=True)

fail_planes = [(e['ref'], e['pad']) for e in exits if e['kind'] == 'plane_none']
if fail_planes and int(os.environ.get('EXIT_PASS', '0')) < 4:
    # a plane pin without a new via keeps its original fan-out: fix those and plan again (exits must never cut a pin off its plane)
    os.environ['EXIT_KEEP_PINS'] = json.dumps(sorted(KEEP_PINS | set(fail_planes))); os.environ['EXIT_PASS'] = str(int(os.environ.get('EXIT_PASS', '0')) + 1)
    print('plane pins without via', fail_planes, '-> keep their old fan-out, re-planning', flush=True); sys.stdout.flush()
    os.execv(sys.executable, [sys.executable] + sys.argv)
g2 = dict(G); g2['tracks'] = G['tracks'] + new_tracks; g2['vias'] = G['vias'] + new_vias
json.dump(g2, open(sys.argv[3], 'w'))
json.dump(dict(stats=stats, settings=dict(pro=PL.get('pro'), stub_w=W_STUB, via=[VIA_D, VIA_DR], plane_nets=PLANE_NETS, plane_r=PLANE_R, vip=VIP or None),
               exits=exits, removed=removed), open(sys.argv[4], 'w'), indent=1)
print('exit tracks', len(new_tracks), 'vias', len(new_vias), 'in', round(time.time() - t0, 1), 's')
