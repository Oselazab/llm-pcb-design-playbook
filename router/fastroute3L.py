"""fastroute3: grid router outside KiCad with transactional rip-up (a push is kept only if every pushed net re-routes) (numpy/scipy/numba + shapely).
usage: python3 fastroute2.py geom.json plan.json out.json
plan.json: {"nets":[{"net","w","clr"}], "res":0.05, "via_cost_mm":1.5, "margin_mm":6, "rip_penalty":40,
            "max_rounds":4, "fixed_regex":"...", "reserve":"reserve.json"}
Copper is HARD (pads, keepouts, vias/tracks of fixed nets, escape stubs w<=0.1, plane-net copper) or SOFT
(routed tracks/vias of signal nets). A path may cross SOFT copper at a penalty per pixel; the nets it crosses are
ripped (all their soft copper) and queued again with a growing history penalty (PathFinder style).
Output: {"tracks":[...],"vias":[...],"remove_tracks":[...],"remove_vias":[...],"failed":[...]}"""
import sys, json, math, time, re, os
from rcfg import CFG   # board-specific constants: config.yaml
from raster import net_copper, raster_base
import numpy as np
from scipy import ndimage
from PIL import Image, ImageDraw
from shapely.geometry import Polygon, Point, LineString, box as sbox
from shapely.strtree import STRtree
import numba as nb

G = json.load(open(sys.argv[1])); PL = json.load(open(sys.argv[2]))
RES = PL.get('res', 0.05); X0, Y0, X1, Y1 = CFG['board']['bbox']
W = int(round((X1 - X0) / RES)); H = int(round((Y1 - Y0) / RES))
LAY = PL.get('layers', CFG['board']['route_layers']); NL = len(LAY)
VIA_D, VIA_DR = CFG['via']['d'], CFG['via']['drill']
VCOST = PL.get('via_cost_mm', 1.5) / RES
RIP = PL.get('rip_penalty', 40.0)
FIX = re.compile(PL.get('fixed_regex', CFG['nets']['fixed_regex']))
t0 = time.time()
import fnmatch
PRO = json.load(open(PL.get('pro', CFG['paths']['kicad_pro'])))['net_settings']
CLS = {c['name']: c for c in PRO['classes']}
WMIN = {}
for _r in re.findall(r'track_width \(min ([\d.]+)mm\).*?\(condition "([^"]*)"', open(PL.get('dru', CFG['paths']['kicad_dru'])).read(), re.S):
    if 'intersectsCourtyard' in _r[1]: continue
    for _n in re.findall(r"A.NetName == '([^']*)'", _r[1]): WMIN[_n] = max(WMIN.get(_n, 0), float(_r[0]))
_cc = {}
def ncls(n):
    if n in _cc: return _cc[n]
    b = n[:-2] if n.endswith('_x') else n; c = 'Default'
    for p in (PRO.get('netclass_patterns') or []):
        if fnmatch.fnmatchcase(b, p['pattern']): c = p['netclass']; break
    _cc[n] = CLS[c]; return CLS[c]
BASECLR = PL.get('base_clr', 0.127)
def nclr(n): return max(BASECLR, ncls(n).get('clearance', BASECLR)) if n else BASECLR
BASECLR = raster_base(BASECLR, G, nclr)
def nw(n): return max(WMIN.get(n[:-2] if n.endswith('_x') else n, 0), ncls(n).get('track_width', 0.15)) if n else 0.15
def rippable(n): return n and not FIX.search(n) and nw(n) < CFG['classes']['hard_min_width_mm'] and ncls(n)['name'] not in CFG['classes']['hard']
names = {'': 1}
def nid(n):
    if n not in names: names[n] = len(names) + 1
    return names[n]
def px(x, y): return ((x - X0) / RES, (y - Y0) / RES)
def stamp(img, g, val, clear_val=None):
    if g.is_empty: return
    polys = [g] if g.geom_type == 'Polygon' else list(getattr(g, 'geoms', []))
    bx0, by0, bx1, by1 = g.bounds
    cx0 = max(0, int((bx0 - X0) / RES) - 2); cy0 = max(0, int((by0 - Y0) / RES) - 2)
    cx1 = min(W, int((bx1 - X0) / RES) + 3); cy1 = min(H, int((by1 - Y0) / RES) + 3)
    if cx1 <= cx0 or cy1 <= cy0: return
    im = Image.fromarray(np.ascontiguousarray(img[cy0:cy1, cx0:cx1])); d = ImageDraw.Draw(im)
    for p in polys:
        d.polygon([(px(*c)[0] - cx0, px(*c)[1] - cy0) for c in p.exterior.coords], fill=int(val))
    img[cy0:cy1, cx0:cx1] = np.asarray(im)
def poly(pts):
    p = Polygon(pts); return p if p.is_valid else p.buffer(0)
hard = [np.zeros((H, W), np.int32) for _ in LAY]; soft = [np.zeros((H, W), np.int32) for _ in LAY]
vhard = np.zeros((H, W), np.int32); vsoft = np.zeros((H, W), np.int32)   # what a via must clear (all layers)
items = []   # dict(g, net, layers:set, soft:bool, alive, kind, src)
def add_item(g, net, ls, is_soft, kind, src):
    it = dict(g=g, net=net, ls=ls, soft=is_soft, alive=True, kind=kind, src=src); items.append(it); draw(it); return it
def draw(it, val=None):
    v = nid(it['net']) if val is None else val
    ex = nclr(it['net']) - BASECLR
    if 'gd' not in it: it['gd'] = it['g'].buffer(ex) if ex > 0.001 else it['g']
    tgt = soft if it['soft'] else hard; vt = vsoft if it['soft'] else vhard
    for i, l in enumerate(LAY):
        if l in it['ls'] or (l.startswith('In') and 'In' in it['ls'] and len(it['ls']) > 1): stamp(tgt[i], it['gd'], v)
    if len(it['ls'] & set(LAY)) == 2 or 'In' in it['ls']: stamp(vt, it['gd'], v)   # only copper through all layers
for p in G['pads']:
    g = poly(p['poly']) if len(p['poly']) > 2 else Point(p['at']).buffer(0.3)
    ls = {'F.Cu', 'B.Cu', 'In', 'In1.Cu', 'In2.Cu'} if p['drill'] else ({'F.Cu'} if p['side'] == 'top' else {'B.Cu'})
    add_item(g, p['net'] or '', ls, False, 'pad', None)
for t in G['tracks']:
    s_ = rippable(t['net']) and t['w'] > 0.105
    add_item(LineString(t['pts']).buffer(t['w'] / 2), t['net'], {t['layer']}, s_, 'track', t)
for v_ in G['vias']:
    s_ = rippable(v_['net'])
    add_item(Point(v_['at']).buffer(v_['d'] / 2), v_['net'], {'F.Cu', 'B.Cu', 'In', 'In1.Cu', 'In2.Cu'}, s_, 'via', v_)
# plan key "pours": nets whose zone fills count as their own copper. A fill gives way to other nets, so it is not drawn.
for f_ in G.get('fills', []):
    if f_['net'] in PL.get('pours', []):
        items += [dict(g=Polygon(r_[0], r_[1:]).buffer(0), net=f_['net'], ls={f_['layer']}, soft=False, alive=True, kind='fill', src=None) for r_ in f_['polys'] if r_ and len(r_[0]) > 2]
        nid(f_['net'])
KEEP = -1
for k in G['keepouts']:
    if (k['name'] or '').startswith(CFG['domains']['area_prefix']): continue
    g = poly(k['outline'])
    for i, l in enumerate(LAY):
        if l in k['layers'] and not k.get('vias_only'): stamp(hard[i], g, KEEP)
    stamp(vhard, g, KEEP)
for r in (json.load(open(PL['reserve'])) if PL.get('reserve') else []):
    if r['net'] == '': stamp(hard[0], poly(r['poly']), KEEP); stamp(vhard, poly(r['poly']), KEEP)
e = int(CFG['board']['edge_keepout_mm'] / RES)
for o in hard + [vhard]: o[:e, :] = KEEP; o[-e:, :] = KEEP; o[:, :e] = KEEP; o[:, -e:] = KEEP
def rebuild_tree():
    global tree, alive_items
    alive_items = [it for it in items if it['alive'] and it['kind'] != 'fill']; tree = STRtree([it['g'] for it in alive_items])
rebuild_tree()
print('raster', W, 'x', H, 'in', round(time.time() - t0, 1), 's', flush=True)

@nb.njit(cache=True)
def push(hk, hv, n, k, v):
    i = n; hk[i] = k; hv[i] = v
    while i > 0:
        pp = (i - 1) >> 1
        if hk[pp] <= hk[i]: break
        t = hk[pp]; hk[pp] = hk[i]; hk[i] = t; u = hv[pp]; hv[pp] = hv[i]; hv[i] = u; i = pp
    return n + 1
@nb.njit(cache=True)
def pop(hk, hv, n):
    k = hk[0]; v = hv[0]; n -= 1; hk[0] = hk[n]; hv[0] = hv[n]; i = 0
    while True:
        l = 2 * i + 1; r = l + 1; m = i
        if l < n and hk[l] < hk[m]: m = l
        if r < n and hk[r] < hk[m]: m = r
        if m == i: break
        t = hk[m]; hk[m] = hk[i]; hk[i] = t; u = hv[m]; hv[m] = hv[i]; hv[i] = u; i = m
    return k, v, n
@nb.njit(cache=True)
def dijkstra(passT, costT, passV, costV, src, tgt, vcost):
    L, h, w = passT.shape
    dist = np.full((L, h, w), 1e18); prev = np.full((L, h, w), -1, np.int64)
    cap = L * h * w + 16; hk = np.empty(cap, np.float64); hv = np.empty(cap, np.int64); n = 0
    for z in range(L):
        for y in range(h):
            for x in range(w):
                if src[z, y, x]:
                    dist[z, y, x] = 0.0; n = push(hk, hv, n, 0.0, (z * h + y) * w + x)
    dx = np.array([1, -1, 0, 0, 1, 1, -1, -1]); dy = np.array([0, 0, 1, -1, 1, -1, 1, -1])
    dc = np.array([1.0, 1.0, 1.0, 1.0, 1.4142, 1.4142, 1.4142, 1.4142])
    while n > 0:
        k, v, n = pop(hk, hv, n)
        z = v // (h * w); y = (v // w) % h; x = v % w
        if k > dist[z, y, x]: continue
        if tgt[z, y, x]: return v, prev
        for d in range(8):
            nx = x + dx[d]; ny = y + dy[d]
            if nx < 0 or ny < 0 or nx >= w or ny >= h: continue
            ok = passT[z, ny, nx] or src[z, ny, nx] or tgt[z, ny, nx]
            if not ok: continue
            if d >= 4:
                if not (passT[z, y, nx] or src[z, y, nx] or tgt[z, y, nx] or passT[z, ny, x] or src[z, ny, x] or tgt[z, ny, x]): continue
            nk = k + dc[d] * (1.0 + costT[z, ny, nx]) + (0.2 if z == 1 else 0.0)
            if nk < dist[z, ny, nx]:
                dist[z, ny, nx] = nk; prev[z, ny, nx] = v
                if n < cap: n = push(hk, hv, n, nk, (z * h + ny) * w + nx)
        if passV[y, x]:
            for z2 in range(L):
                if z2 == z: continue
                nk = k + vcost + costV[y, x]
                if nk < dist[z2, y, x]:
                    dist[z2, y, x] = nk; prev[z2, y, x] = v
                    if n < cap: n = push(hk, hv, n, nk, (z2 * h + y) * w + x)
    return -1, prev

def islands(v, sl):
    m, vb = net_copper(items, next(n for n, i in names.items() if i == v), LAY, sl, RES, X0, Y0)
    lab = np.zeros((NL,) + m[0].shape, np.int32); off = 0
    for i in range(NL):
        l, k = ndimage.label(m[i], structure=np.ones((3, 3))); lab[i] = np.where(l > 0, l + off, 0); off += k
    parent = list(range(off + 1))
    def f(a):
        while parent[a] != a: parent[a] = parent[parent[a]]; a = parent[a]
        return a
    for i1 in range(NL - 1):
        both = vb & (lab[i1] > 0) & (lab[i1 + 1] > 0)
        for a, b in set(zip(lab[i1][both].tolist(), lab[i1 + 1][both].tolist())): parent[f(a)] = f(b)
    if off:
        mp = np.array([f(a) for a in range(off + 1)], np.int32); lab = mp[lab]
    return lab

def exact_bad(net, segs, vias, w, clr, rip):
    geo = [(LineString([a, b]), w / 2, {LAY[li]}) for (a, b, li) in segs] + [(Point(x, y), VIA_D / 2, {'F.Cu', 'B.Cu', 'In', 'In1.Cu', 'In2.Cu'}) for (x, y) in vias]
    for (c, r, ls) in geo:
        q = c.buffer(r + 0.85)
        for i in tree.query(q):
            it = alive_items[i]
            if it['net'] == net or not (it['ls'] & ls): continue
            d = max(clr, nclr(it['net']))
            if it['g'].distance(c) < r + d - 0.0005:
                if it['soft']: rip.add(names[it['net']])
                else:
                    try: return c.interpolate(c.project(it['g'].centroid)) if c.geom_type == 'LineString' else c
                    except Exception: return c.centroid
    return None

pads_by = {}
for p in G['pads']:
    if p['net']: pads_by.setdefault(p['net'], []).append(p['at'])
spec_by = {s['net']: s for s in PL['nets']}
inv = {}
M = PL.get('margin_mm', 6); t_route = 0.0; npaths = 0
by_net = {}
for it in items: by_net.setdefault(it['net'], []).append(it)
def add_new(g, net, ls, kind, src):
    it = add_item(g, net, ls, rippable(net), kind, src); by_net.setdefault(net, []).append(it); return it
def kill(it):
    it['alive'] = False
def redraw_net(n):
    v = names[n]
    for i in range(NL): soft[i][soft[i] == v] = 0
    vsoft[vsoft == v] = 0
    for it in by_net.get(n, []):
        if it['alive'] and it['soft']: draw(it)
def spec(net):
    s = spec_by.get(net, {}); return max(s.get('w', 0.12), WMIN.get(net, 0), 0.1), max(s.get('clr', 0.13), nclr(net))

HARDC = {}
def route_net(net, allow_rip, locked=frozenset()):
    """route until the net is one island. Returns (ok, new_items, victims(set of net names), reason)."""
    global t_route, npaths
    w, clr = spec(net); v = names[net]; pts = pads_by[net]; created = []; victims = set()
    x0 = max(0, int((min(p[0] for p in pts) - M - X0) / RES)); x1 = min(W, int((max(p[0] for p in pts) + M - X0) / RES))
    y0 = max(0, int((min(p[1] for p in pts) - M - Y0) / RES)); y1 = min(H, int((max(p[1] for p in pts) + M - Y0) / RES))
    sl = (slice(y0, y1), slice(x0, x1))
    rt = (w / 2 + clr) / RES + 0.8; rv = (VIA_D / 2 + clr) / RES + 0.8
    blocks = []; soft_dirty = [True]; softc = [None]
    for _ in range(40):
        lab = islands(v, sl); ids = [i for i in np.unique(lab) if i]
        if len(ids) <= 1: return True, created, victims, ''
        sizes = {i: int((lab == i).sum()) for i in ids}; main = max(sizes, key=sizes.get)
        src = lab == main; tgt = (lab > 0) & ~src
        hp = HARDC.get(net)
        if hp is None:
            hpT = np.zeros(src.shape, np.bool_); dmin = None
            for i in range(NL):
                dh = ndimage.distance_transform_edt(~((hard[i][sl] != 0) & (hard[i][sl] != v))); hpT[i] = dh >= rt
                dmin = dh if dmin is None else np.minimum(dmin, dh)
            dvh = ndimage.distance_transform_edt(~((vhard[sl] != 0) & (vhard[sl] != v)))
            hp = HARDC[net] = (hpT, (dmin >= rv) & (dvh >= rv))
        if soft_dirty[0]:
            near = []
            for i in range(NL):
                sf = (soft[i][sl] != 0) & (soft[i][sl] != v)
                if sf.any():
                    ds, idx = ndimage.distance_transform_edt(~sf, return_indices=True); lb = soft[i][sl][idx[0], idx[1]]
                else: ds = np.full(sf.shape, 1e9); lb = np.zeros(sf.shape, np.int32)
                near.append((ds, lb))
            vsf = (vsoft[sl] != 0) & (vsoft[sl] != v)
            dvs = ndimage.distance_transform_edt(~vsf) if vsf.any() else np.full(vsf.shape, 1e9)
            softc[0] = (near, dvs); soft_dirty[0] = False
        near, dvs = softc[0]
        passT = hp[0].copy(); costT = np.zeros(src.shape, np.float64)
        if allow_rip and locked:
            lkv = [names[n_] for n_ in locked]
            for i in range(NL):
                lk = np.isin(soft[i][sl], lkv)
                if lk.any(): passT[i] &= ndimage.distance_transform_edt(~lk) >= rt
        dsmin = np.min([nn_[0] for nn_ in near], axis=0)
        for i in range(NL):
            if allow_rip: costT[i] = np.where(near[i][0] < rt, RIP, 0.0)
            else: passT[i] &= near[i][0] >= rt
        if allow_rip:
            passV = hp[1].copy()
            costV = np.where((dvs < rv) | (dsmin < rv), RIP * 4, 0.0)
        else:
            passV = hp[1] & (dsmin >= rv) & (dvs >= rv); costV = np.zeros(src.shape[1:], np.float64)
        for (bx, by) in blocks:
            cx, cy = int((bx - X0) / RES) - x0, int((by - Y0) / RES) - y0; r = int(rt) + 2
            passT[:, max(0, cy - r):cy + r, max(0, cx - r):cx + r] = False; passV[max(0, cy - r):cy + r, max(0, cx - r):cx + r] = False
        for i_ in range(NL):
            if LAY[i_].startswith('In'): costT[i_] += PL.get('inner_pen', 1.0)
        tr = time.time(); end, prev = dijkstra(passT, costT, passV, costV, src, tgt, VCOST); t_route += time.time() - tr
        if end < 0: return False, created, victims, 'nopath'
        hh, ww = src.shape[1], src.shape[2]; path = []; cur = end
        while cur >= 0:
            z = cur // (hh * ww); y = (cur // ww) % hh; x = cur % ww; path.append((z, x, y))
            if src[z, y, x]: break
            cur = prev[z, y, x]
        path.reverse()
        rip = set()
        for (z, x, y) in path:
            ds, lb = near[z]
            if ds[y, x] < rt and lb[y, x] > 1: rip.add(int(lb[y, x]))
        def mm(x, y): return (round(X0 + (x + x0 + 0.5) * RES, 4), round(Y0 + (y + y0 + 0.5) * RES, 4))
        segs = []; vias = []; i = 0
        while i < len(path) - 1:
            z, x, y = path[i]; z2, x2, y2 = path[i + 1]
            if z2 != z: vias.append(mm(x, y)); i += 1; continue
            j = i + 1; ddx, ddy = x2 - x, y2 - y
            while j + 1 < len(path) and path[j + 1][0] == z and (path[j + 1][1] - path[j][1], path[j + 1][2] - path[j][2]) == (ddx, ddy): j += 1
            segs.append((mm(x, y), mm(path[j][1], path[j][2]), z)); i = j
        softhit = set()
        bad = exact_bad(net, segs, vias, w, clr, softhit)
        if not allow_rip and softhit and bad is None:
            # treat a soft clash as a block in no-rip mode
            bad = Point(segs[0][0]) if segs else Point(vias[0])
        rip |= softhit
        if bad is not None:
            blocks.append((bad.x, bad.y))
            if len(blocks) > 10: return False, created, victims, 'exact'
            continue
        for rv_ in rip:
            rn = inv.get(rv_)
            if not rn or rn == net or not rippable(rn) or rn in locked: continue
            for it in by_net.get(rn, []):
                if it['alive'] and it['soft']: kill(it); ripped_log.append(it)
            redraw_net(rn); victims.add(rn); soft_dirty[0] = True
        npaths += 1
        for a, b, li in segs:
            created.append(add_new(LineString([a, b]).buffer(w / 2), net, {LAY[li]}, 'new_track', dict(net=net, layer=LAY[li], a=list(a), b=list(b), w=w)))
        for (x, y) in vias:
            created.append(add_new(Point(x, y).buffer(VIA_D / 2), net, set(LAY) | {'In'}, 'new_via', dict(net=net, at=[x, y], d=VIA_D, drill=VIA_DR)))
        rebuild_tree()
    return False, created, victims, 'iters'

def undo(created, ripped):
    nets_ = set()
    for it in created: kill(it); nets_.add(it['net'])
    for it in ripped: it['alive'] = True; nets_.add(it['net'])
    for n in nets_: redraw_net(n)
    rebuild_tree()

ok_nets = []; failed = {}; removed = []; ripped_log = []
order = [s['net'] for s in PL['nets'] if s['net'] in pads_by and s['net'] in names]
if os.environ.get('FR_ONLY'): order = [q for q in order if q in set(os.environ['FR_ONLY'].split('|'))]
for rnd in range(PL.get('rounds', 2)):
    todo = [n for n in order if n not in ok_nets]
    for net in todo:
        inv = {b: a for a, b in names.items()}
        tn = time.time(); ripped_log = []
        allc = []
        def tx(n_, depth, locked):
            ok_, c_, v_, w_ = route_net(n_, allow_rip=depth > 0, locked=locked); allc.extend(c_)
            if not ok_: return False, '%s %s' % (n_, w_), v_
            budget[0] -= len(v_)
            if budget[0] < 0: return False, 'budget', v_
            for vn in sorted(v_):
                ok2, w2, _ = tx(vn, depth - 1, locked | {n_} | v_)
                if not ok2: return False, 'victim ' + w2, v_
            return True, '', v_
        budget = [PL.get('budget', 8)]
        ok, why, victims = tx(net, PL.get('depth', 2) if (rnd > 0 or PL.get('rip_first', False)) else 0, frozenset())
        if not ok and not (PL.get('partial') and not ripped_log): undo(allc, ripped_log)   # plan key "partial": keep the joins made so far
        if ok:
            ok_nets.append(net); failed.pop(net, None)
            for it in ripped_log:
                if it['src'] is not None and it['kind'] in ('track', 'via'): removed.append(it)
        else: failed[net] = why
        print(('OK  ' if ok else 'FAIL'), rnd, round(time.time() - tn, 2), 's', net, '' if ok else why, 'victims', sorted(victims) if ok else '', flush=True)
removed = [it for it in removed if not it['alive']]
newi = [it for it in items if it['alive'] and it['kind'] in ('new_track', 'new_via')]
out = {'tracks': [it['src'] for it in newi if it['kind'] == 'new_track'], 'vias': [it['src'] for it in newi if it['kind'] == 'new_via'],
       'remove_tracks': [it['src'] for it in removed if it['kind'] == 'track'], 'remove_vias': [it['src'] for it in removed if it['kind'] == 'via'],
       'failed': failed}
json.dump(out, open(sys.argv[3], 'w'))
print('routed', len(ok_nets), 'of', len(order), 'paths', npaths, 'search', round(t_route, 1), 's wall', round(time.time() - t0, 1), 's; new tracks',
      len(out['tracks']), 'vias', len(out['vias']), 'removed old', len(out['remove_tracks']) + len(out['remove_vias']), '\nfailed', failed)
if os.environ.get('FR_DIAG'):
    for net in os.environ['FR_DIAG'].split('|'):
        w, clr = spec(net); v = names[net]; pts = pads_by[net]
        x0 = max(0, int((min(p[0] for p in pts) - M - X0) / RES)); x1 = min(W, int((max(p[0] for p in pts) + M - X0) / RES))
        y0 = max(0, int((min(p[1] for p in pts) - M - Y0) / RES)); y1 = min(H, int((max(p[1] for p in pts) + M - Y0) / RES))
        sl = (slice(y0, y1), slice(x0, x1)); rt = (w / 2 + clr) / RES + 0.8
        lab = islands(v, sl)
        img = np.zeros(lab.shape[1:] + (3,), np.uint8)
        for i in range(NL):
            hf = (hard[i][sl] != 0) & (hard[i][sl] != v); dh = ndimage.distance_transform_edt(~hf)
            sf = (soft[i][sl] != 0) & (soft[i][sl] != v); ds = ndimage.distance_transform_edt(~sf)
            esc = []
            for k in [k for k in np.unique(lab[i]) if k]:
                ring = ndimage.binary_dilation(lab[i] == k, iterations=2) & (lab[i] != k)
                esc.append((int(k), int((ring & (dh >= rt)).sum()), int((ring & (dh >= rt) & (ds >= rt)).sum())))
            print(net, LAY[i], 'w', w, 'clr', clr, 'island:(free ring px hard-only, also soft-free)', esc)
            ch = img[..., i]; ch[hf] = 120; ch[lab[i] > 0] = 255
        img[..., 2] = np.where(lab[0] + lab[1] > 0, 255, 0)
        Image.fromarray(img[::-1] if False else img).resize((img.shape[1] * 2, img.shape[0] * 2)).save('/tmp/diag_%s.png' % re.sub(r'\W', '_', net))
