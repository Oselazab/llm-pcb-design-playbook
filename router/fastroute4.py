"""fastroute4: PathFinder negotiated-congestion router on a raster (outside KiCad) (numpy/scipy/numba + shapely).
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
LAY = ['F.Cu', 'B.Cu']; NL = 2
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
        if l in it['ls']: stamp(tgt[i], it['gd'], v)
    if len(it['ls'] & set(LAY)) == 2 or 'In' in it['ls']: stamp(vt, it['gd'], v)   # only copper through all layers
for p in G['pads']:
    g = poly(p['poly']) if len(p['poly']) > 2 else Point(p['at']).buffer(0.3)
    ls = {'F.Cu', 'B.Cu', 'In'} if p['drill'] else ({'F.Cu'} if p['side'] == 'top' else {'B.Cu'})
    add_item(g, p['net'] or '', ls, False, 'pad', None)
for t in G['tracks']:
    s_ = rippable(t['net']) and t['w'] > 0.105
    add_item(LineString(t['pts']).buffer(t['w'] / 2), t['net'], {t['layer']} if t['layer'] in LAY else {'In'}, s_, 'track', t)
for v_ in G['vias']:
    s_ = rippable(v_['net'])
    add_item(Point(v_['at']).buffer(v_['d'] / 2), v_['net'], {'F.Cu', 'B.Cu', 'In'}, s_, 'via', v_)
KEEP = -1
for k in G['keepouts']:
    if (k['name'] or '').startswith(CFG['domains']['area_prefix']): continue
    g = poly(k['outline'])
    for i, l in enumerate(LAY):
        if l in k['layers']: stamp(hard[i], g, KEEP)
    stamp(vhard, g, KEEP)
for r in (json.load(open(PL['reserve'])) if PL.get('reserve') else []):
    if r['net'] == '': stamp(hard[0], poly(r['poly']), KEEP); stamp(vhard, poly(r['poly']), KEEP)
e = int(CFG['board']['edge_keepout_mm'] / RES)
for o in hard + [vhard]: o[:e, :] = KEEP; o[-e:, :] = KEEP; o[:, :e] = KEEP; o[:, -e:] = KEEP
def rebuild_tree():
    global tree, alive_items
    alive_items = [it for it in items if it['alive']]; tree = STRtree([it['g'] for it in alive_items])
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
    m = [(hard[i][sl] == v) | (soft[i][sl] == v) for i in range(NL)]
    lab = np.zeros((NL,) + m[0].shape, np.int32); off = 0
    for i in range(NL):
        l, k = ndimage.label(m[i], structure=np.ones((3, 3))); lab[i] = np.where(l > 0, l + off, 0); off += k
    vb = (vhard[sl] == v) | (vsoft[sl] == v)
    parent = list(range(off + 1))
    def f(a):
        while parent[a] != a: parent[a] = parent[parent[a]]; a = parent[a]
        return a
    both = vb & (lab[0] > 0) & (lab[1] > 0)
    for a, b in set(zip(lab[0][both].tolist(), lab[1][both].tolist())): parent[f(a)] = f(b)
    if off:
        mp = np.array([f(a) for a in range(off + 1)], np.int32); lab = mp[lab]
    return lab

def exact_bad(net, segs, vias, w, clr, rip):
    geo = [(LineString([a, b]), w / 2, {LAY[li]}) for (a, b, li) in segs] + [(Point(x, y), VIA_D / 2, {'F.Cu', 'B.Cu', 'In'}) for (x, y) in vias]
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

# ---------------- PathFinder ----------------
pads_by = {}
for p in G['pads']:
    if p['net']: pads_by.setdefault(p['net'], []).append(p['at'])
spec_by = {s['net']: s for s in PL['nets']}
def spec(net):
    s = spec_by.get(net, {}); return max(s.get('w', 0.12), WMIN.get(net, 0), 0.1), max(s.get('clr', 0.13), nclr(net))
M = PL.get('margin_mm', 4); HW_O = 0.06
occT = [np.zeros((H, W), np.float32) for _ in LAY]; occV = np.zeros((H, W), np.float32)
hist = [np.zeros((H, W), np.float32) for _ in LAY]
patches = {}   # net -> list of (target 'T0','T1','V', y0, x0, mask(float32))
def put(net, key, y0, x0, m, sign=1):
    a = occT[int(key[1])] if key[0] == 'T' else occV
    a[y0:y0 + m.shape[0], x0:x0 + m.shape[1]] += sign * m
def add_patch(net, key, y0, x0, m):
    patches.setdefault(net, []).append((key, y0, x0, m)); put(net, key, y0, x0, m)
def rip_patches(net):
    for (key, y0, x0, m) in patches.pop(net, []): put(net, key, y0, x0, m, -1)
def geom_patch(net, g, buf, key):
    g2 = g.buffer(buf); bx0, by0, bx1, by1 = g2.bounds
    x0 = max(0, int((bx0 - X0) / RES) - 1); y0 = max(0, int((by0 - Y0) / RES) - 1)
    x1 = min(W, int((bx1 - X0) / RES) + 2); y1 = min(H, int((by1 - Y0) / RES) + 2)
    im = Image.new('L', (x1 - x0, y1 - y0), 0); d = ImageDraw.Draw(im)
    for p in ([g2] if g2.geom_type == 'Polygon' else list(g2.geoms)):
        d.polygon([((c[0] - X0) / RES - x0, (c[1] - Y0) / RES - y0) for c in p.exterior.coords], fill=1)
    add_patch(net, key, y0, x0, np.asarray(im, np.float32))
# old soft copper -> occupancy
old_items = {}
for it in items:
    if not it['soft'] or not it['alive']: continue
    n = it['net']; c = nclr(n); old_items.setdefault(n, []).append(it)
    if it['kind'] == 'via':
        for z in range(NL): geom_patch(n, it['g'], c + HW_O, 'T%d' % z)
        geom_patch(n, it['g'], c + VIA_D / 2, 'V')
    else:
        z = LAY.index(list(it['ls'])[0]) if list(it['ls'])[0] in LAY else None
        if z is None: continue
        geom_patch(n, it['g'], c + HW_O, 'T%d' % z); geom_patch(n, it['g'], c + VIA_D / 2, 'V')
old_patches = {n: list(p) for n, p in patches.items()}
print('occupancy built', round(time.time() - t0, 1), 's', flush=True)
cache = {}
def window(net):
    pts = pads_by[net]
    x0 = max(0, int((min(p[0] for p in pts) - M - X0) / RES)); x1 = min(W, int((max(p[0] for p in pts) + M - X0) / RES))
    y0 = max(0, int((min(p[1] for p in pts) - M - Y0) / RES)); y1 = min(H, int((max(p[1] for p in pts) + M - Y0) / RES))
    return y0, y1, x0, x1
def static(net):
    if net in cache: return cache[net]
    w, clr = spec(net); v = names[net]; y0, y1, x0, x1 = window(net); sl = (slice(y0, y1), slice(x0, x1))
    rt = (w / 2 + clr) / RES + 0.8; rv = (VIA_D / 2 + clr) / RES + 0.8
    passT = np.zeros((NL, y1 - y0, x1 - x0), np.bool_); dmin = None
    for i in range(NL):
        hf = (hard[i][sl] != 0) & (hard[i][sl] != v); dh = ndimage.distance_transform_edt(~hf)
        passT[i] = dh >= rt; dmin = dh if dmin is None else np.minimum(dmin, dh)
    dvh = ndimage.distance_transform_edt(~((vhard[sl] != 0) & (vhard[sl] != v)))
    passV = (dmin >= rv) & (dvh >= rv)
    own, ownV = net_copper([it for it in items if not it['soft']], net, LAY, sl, RES, X0, Y0)   # real pads and stubs, without their clearance halo
    cache[net] = (sl, (y0, x0), passT, passV, own, ownV, w, clr); return cache[net]
def lab_islands(own, ownV):
    lab = np.zeros(own.shape, np.int32); off = 0
    for i in range(NL):
        l, k = ndimage.label(own[i], structure=np.ones((3, 3))); lab[i] = np.where(l > 0, l + off, 0); off += k
    par = list(range(off + 1))
    def f(a):
        while par[a] != a: par[a] = par[par[a]]; a = par[a]
        return a
    both = ownV & (lab[0] > 0) & (lab[1] > 0)
    for a, b in set(zip(lab[0][both].tolist(), lab[1][both].tolist())): par[f(a)] = f(b)
    mp = np.array([f(a) for a in range(off + 1)], np.int32); return mp[lab]
routes = {}   # net -> dict(segs, vias, center masks)
PRES = PL.get('pres0', 0.5); HF = PL.get('hist_fac', 0.4)
def route(net):
    sl, (y0, x0), passT, passV, own, ownV, w, clr = static(net)
    own = own.copy(); ownV = ownV.copy()
    costT = np.stack([(HF * hist[i][sl] + PRES * occT[i][sl]).astype(np.float64) for i in range(NL)])
    costV = (PRES * 3 * occV[sl]).astype(np.float64)
    segs = []; vias = []
    for _ in range(40):
        lab = lab_islands(own, ownV); ids = [i for i in np.unique(lab) if i]
        if len(ids) <= 1: break
        sizes = {i: int((lab == i).sum()) for i in ids}; main = max(sizes, key=sizes.get)
        src = lab == main; tgt = (lab > 0) & ~src
        end, prev = dijkstra(passT, costT, passV, costV, src, tgt, VCOST)
        if end < 0: return None
        hh, ww = src.shape[1], src.shape[2]; path = []; cur = end
        while cur >= 0:
            z = cur // (hh * ww); y = (cur // ww) % hh; x = cur % ww; path.append((z, x, y))
            if src[z, y, x]: break
            cur = prev[z, y, x]
        path.reverse()
        r = max(1, int((w / 2) / RES))
        for k, (z, x, y) in enumerate(path):
            own[z, max(0, y - r):y + r + 1, max(0, x - r):x + r + 1] = True
            if k + 1 < len(path) and path[k + 1][0] != z: ownV[y, x] = True; vias.append((x, y))
        segs.append(path)
    return dict(paths=segs, vias=vias, sl=sl, y0=y0, x0=x0, w=w, clr=clr, ownh=static(net)[4], ownhv=static(net)[5])
def stamp_route(net, R):
    sl = R['sl']; hh = sl[0].stop - sl[0].start; ww = sl[1].stop - sl[1].start
    cl = np.zeros((NL, hh, ww), bool); vc = np.zeros((hh, ww), bool)
    for path in R['paths']:
        for (z, x, y) in path: cl[z, y, x] = True
    for (x, y) in R['vias']: vc[y, x] = True
    cl &= ~R['ownh']; vc &= ~R['ownhv']
    w, clr = R['w'], R['clr']
    dv = ndimage.distance_transform_edt(~vc) if vc.any() else None
    for z in range(NL):
        d = ndimage.distance_transform_edt(~cl[z]) if cl[z].any() else None
        m = np.zeros((hh, ww), np.float32)
        if d is not None: m += (d <= (w / 2 + clr + HW_O) / RES)
        if dv is not None: m += (dv <= (VIA_D / 2 + clr + HW_O) / RES)
        add_patch(net, 'T%d' % z, R['y0'], R['x0'], np.minimum(m, 1))
    mv = np.zeros((hh, ww), np.float32)
    for z in range(NL):
        if cl[z].any(): mv = np.maximum(mv, ndimage.distance_transform_edt(~cl[z]) <= (w / 2 + clr + VIA_D / 2) / RES)
    if dv is not None: mv = np.maximum(mv, dv <= (VIA_D + clr) / RES)
    add_patch(net, 'V', R['y0'], R['x0'], mv.astype(np.float32)); R['cl'] = cl; R['vc'] = vc
def own_sum(net, key, sl):
    s = np.zeros((sl[0].stop - sl[0].start, sl[1].stop - sl[1].start), np.float32)
    for (k, y0, x0, m) in patches.get(net, []):
        if k != key: continue
        ya, yb = max(y0, sl[0].start), min(y0 + m.shape[0], sl[0].stop); xa, xb = max(x0, sl[1].start), min(x0 + m.shape[1], sl[1].stop)
        if ya < yb and xa < xb: s[ya - sl[0].start:yb - sl[0].start, xa - sl[1].start:xb - sl[1].start] += m[ya - y0:yb - y0, xa - x0:xb - x0]
    return s
def conflicts(net):
    R = routes.get(net)
    if not R: return 0, set()
    sl = R['sl']; n = 0
    for z in range(NL):
        o = occT[z][sl] - own_sum(net, 'T%d' % z, sl); bad = R['cl'][z] & (o > 0.5) & ~R['ownh'][z]; n += int(bad.sum())
        if bad.any(): hist[z][sl][bad] += 1
    o = occV[sl] - own_sum(net, 'V', sl); n += int((R['vc'] & (o > 0.5) & ~R['ownhv']).sum())
    return n, None
def who(net):
    """old (non-S) nets whose occupancy the route overlaps"""
    R = routes[net]; sl = R['sl']; hit = set()
    for n2, ps in patches.items():
        if n2 == net or n2 in S: continue
        for (k, y0, x0, m) in ps:
            if k == 'V':
                cm = R['vc'] & ~R['ownhv']
            else:
                cm = R['cl'][int(k[1])] & ~R['ownh'][int(k[1])]
            ya, yb = max(y0, sl[0].start), min(y0 + m.shape[0], sl[0].stop); xa, xb = max(x0, sl[1].start), min(x0 + m.shape[1], sl[1].stop)
            if ya < yb and xa < xb and (cm[ya - sl[0].start:yb - sl[0].start, xa - sl[1].start:xb - sl[1].start] & (m[ya - y0:yb - y0, xa - x0:xb - x0] > 0)).any():
                hit.add(n2); break
    return hit
ORIG = [s['net'] for s in PL['nets'] if s['net'] in pads_by and s['net'] in names]
if os.environ.get('FR_ONLY'): ORIG = [q for q in ORIG if q in set(os.environ['FR_ONLY'].split('|'))]
S = list(ORIG); Sset = set(S)
for n in S: rip_patches(n)          # open nets start from their pads and hard stubs only
unroutable = set(); tr = time.time()
for itn in range(PL.get('iters', 30)):
    todo = [n for n in S if n not in unroutable and (itn == 0 or n not in routes or conflicts_now.get(n, 0) > 0)]
    for n in todo:
        rip_patches(n); routes.pop(n, None)
        R = route(n)
        if R is None: unroutable.add(n); continue
        routes[n] = R; stamp_route(n, R)
    conflicts_now = {n: conflicts(n)[0] for n in routes}
    nconf = sum(1 for v_ in conflicts_now.values() if v_)
    # pull in old nets that block a route
    newS = set()
    if itn >= 1:
        for n in [n for n, v_ in conflicts_now.items() if v_]:
            newS |= who(n)
        newS -= Sset
        for n in newS:
            if not rippable(n) or n not in pads_by: continue
            S.append(n); Sset.add(n); rip_patches(n); conflicts_now[n] = 1
    print('iter', itn, 'routed', len(todo), 'nets in conflict', nconf, 'pulled in', len(newS), 'S', len(S), 'pres', round(PRES, 2), 't', round(time.time() - tr, 1), flush=True)
    if nconf == 0 and not newS: break
    PRES *= PL.get('pres_mul', 1.6)
if os.environ.get('FR_CDBG'):
    for n, R in routes.items():
        sl = R['sl']
        for z in range(NL):
            o = occT[z][sl] - own_sum(n, 'T%d' % z, sl); bad = R['cl'][z] & (o > 0.5) & ~R['ownh'][z]
            ys, xs = np.nonzero(bad)
            if len(ys):
                y, x = ys[0], xs[0]; Y = sl[0].start + y; X = sl[1].start + x
                ws = [n2 for n2, ps in patches.items() if n2 != n and any(k == 'T%d' % z and y0 <= Y < y0 + m.shape[0] and x0 <= X < x0 + m.shape[1] and m[Y - y0, X - x0] > 0 for (k, y0, x0, m) in ps)]
                print('CONF', n, LAY[z], len(ys), 'px at', (round(X0 + X * RES, 3), round(Y0 + Y * RES, 3)), 'with', ws, 'occ', occT[z][Y, X], 'own', o[y, x])
# legalize (monotone): strict re-route of conflicting nets with zero overlap; pulled-in nets that cannot be
# re-routed go back to their old copper, and any new route touching that old copper is dropped.
STRICT = True
def route_strict(net):
    global PRES
    sl, (y0, x0), passT, passV, own, ownV, w, clr = static(net)
    pT = passT & np.stack([occT[i][sl] < 0.5 for i in range(NL)]); pV = passV & (occV[sl] < 0.5)
    cache_bak = cache[net]; cache[net] = (sl, (y0, x0), pT, pV, own, ownV, w, clr)
    try: return route(net)
    finally: cache[net] = cache_bak
dropped = set(); reverted = set()
cn = {n: conflicts(n)[0] for n in routes}
bad = sorted([n for n, v_ in cn.items() if v_], key=lambda k: cn[k])
for n in bad: rip_patches(n); routes.pop(n)
for n in bad:
    R = route_strict(n)
    if R is not None: routes[n] = R; stamp_route(n, R)
    else: dropped.add(n)
# pulled-in nets left unrouted: restore old copper, drop new routes that clash with it
pend = [n for n in dropped if n in old_items]
while pend:
    n = pend.pop(); reverted.add(n)
    for (key, y0, x0, m) in old_patches.get(n, []): add_patch(n, key, y0, x0, m)
    routes.pop(n, None)
    for n2 in list(routes):
        if n2 == n: continue
        R = routes[n2]; sl = R['sl']; hit = False
        for (key, y0, x0, m) in old_patches.get(n, []):
            cm = R['vc'] if key == 'V' else R['cl'][int(key[1])]
            ya, yb = max(y0, sl[0].start), min(y0 + m.shape[0], sl[0].stop); xa, xb = max(x0, sl[1].start), min(x0 + m.shape[1], sl[1].stop)
            if ya < yb and xa < xb and (cm[ya - sl[0].start:yb - sl[0].start, xa - sl[1].start:xb - sl[1].start] & (m[ya - y0:yb - y0, xa - x0:xb - x0] > 0)).any(): hit = True; break
        if hit:
            rip_patches(n2); routes.pop(n2); dropped.add(n2)
            if n2 in old_items and n2 not in reverted: pend.append(n2)
left = [n for n in routes if conflicts(n)[0]]
print('legalize: strict-rerouted', len(bad) - len([n for n in bad if n in dropped]), 'of', len(bad), 'reverted', len(reverted), 'still in conflict', len(left), flush=True)
def mm(x, y, R): return (round(X0 + (x + R['x0'] + 0.5) * RES, 4), round(Y0 + (y + R['y0'] + 0.5) * RES, 4))
out = dict(tracks=[], vias=[], remove_tracks=[], remove_vias=[])
for n, R in routes.items():
    for path in R['paths']:
        i = 0
        while i < len(path) - 1:
            z, x, y = path[i]; z2, x2, y2 = path[i + 1]
            if z2 != z: i += 1; continue
            j = i + 1; ddx, ddy = x2 - x, y2 - y
            while j + 1 < len(path) and path[j + 1][0] == z and (path[j + 1][1] - path[j][1], path[j + 1][2] - path[j][2]) == (ddx, ddy): j += 1
            out['tracks'].append(dict(net=n, layer=LAY[z], a=list(mm(x, y, R)), b=list(mm(path[j][1], path[j][2], R)), w=R['w'])); i = j
    for (x, y) in R['vias']: out['vias'].append(dict(net=n, at=list(mm(x, y, R)), d=VIA_D, drill=VIA_DR))
    if n in reverted: continue
    for it in old_items.get(n, []):
        (out['remove_vias'] if it['kind'] == 'via' else out['remove_tracks']).append(it['src'])
out['failed'] = {n: 'no route' for n in sorted(set(ORIG) - set(routes))}
out['reverted'] = sorted(reverted)
json.dump(out, open(sys.argv[3], 'w'))
print('routed', len([n for n in ORIG if n in routes]), 'of', len(ORIG), '| pulled-in nets rerouted', len([n for n in routes if n not in ORIG]),
      '| reverted', len(out['reverted']), '| wall', round(time.time() - t0, 1), 's\nfailed', list(out['failed']))
