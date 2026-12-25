"""fastroute3: grid router outside KiCad with transactional rip-up (a push is kept only if every pushed net re-routes) (numpy/scipy/numba + shapely).
usage: python3 fastroute2.py geom.json plan.json out.json
plan.json: {"nets":[{"net","w","clr"}], "res":0.05, "via_cost_mm":1.5, "margin_mm":6, "rip_penalty":40,
            "max_rounds":4, "fixed_regex":"...", "reserve":"reserve.json"}
Copper is HARD (pads, keepouts, vias/tracks of fixed nets, escape stubs w<=0.1, plane-net copper) or SOFT
(routed tracks/vias of signal nets). A path may cross SOFT copper at a penalty per pixel; the nets it crosses are
ripped (all their soft copper) and queued again with a growing history penalty (PathFinder style).
Output: {"tracks":[...],"vias":[...],"remove_tracks":[...],"remove_vias":[...],"failed":[...]}"""
import sys, json, math, time, re, os, random
from rcfg import CFG   # board-specific constants: config.yaml
from raster import net_copper, raster_base
import numpy as np
from scipy import ndimage
from PIL import Image, ImageDraw
from shapely.geometry import Polygon, Point, LineString, box as sbox
from shapely.strtree import STRtree
import cupy as cp
from cupyx.scipy import ndimage as cndi
# GPU port: per-net distance transforms, island labelling and the maze search run on the GPU (cupy).
# The host grids stay the master copy for PIL stamping; every stamp/redraw is mirrored to GPU copies,
# so window slices are taken on the GPU without re-uploading the board.
GPU = {}          # id(host array) -> cupy mirror
T = dict(edt=0.0, isl=0.0, search=0.0, sweeps=0, exact=0.0, redraw=0.0)

G = json.load(open(sys.argv[1])); PL = json.load(open(sys.argv[2]))
PL.update(json.loads(os.environ.get('FR_SET', '{}')))   # gpu2: plan-key overrides, e.g. FR_SET={"depth":2,"budget":8,"rounds":3}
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
    g_ = GPU.get(id(img))
    if g_ is not None: g_[cy0:cy1, cx0:cx1] = cp.asarray(img[cy0:cy1, cx0:cx1])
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
# gpu2: incremental clearance index. A static STRtree over the original items (built once) plus a 2 mm bucket hash
# of items created while routing; dead items are skipped by their alive flag, so nothing is rebuilt after a path.
GB = 2.0; NEWB = {}; tree = None
def rebuild_tree():
    global tree, static_items
    if tree is None: static_items = list(items); tree = STRtree([it['g'] for it in static_items])
def bucket_add(it):
    b = it['g'].bounds
    for cx in range(int(b[0] // GB), int(b[2] // GB) + 1):
        for cy in range(int(b[1] // GB), int(b[3] // GB) + 1): NEWB.setdefault((cx, cy), []).append(it)
def near_items(q):
    for i in tree.query(q):
        it = static_items[i]
        if it['alive']: yield it
    b = q.bounds; seen = set()
    for cx in range(int(b[0] // GB), int(b[2] // GB) + 1):
        for cy in range(int(b[1] // GB), int(b[3] // GB) + 1):
            for it in NEWB.get((cx, cy), ()):
                if not it['alive'] or id(it) in seen: continue
                seen.add(id(it)); ib = it['g'].bounds
                if ib[0] <= b[2] and ib[2] >= b[0] and ib[1] <= b[3] and ib[3] >= b[1]: yield it
rebuild_tree()
hardg = [cp.asarray(a) for a in hard]; softg = [cp.asarray(a) for a in soft]; vhardg = cp.asarray(vhard); vsoftg = cp.asarray(vsoft)
for a, g_ in zip(hard + soft + [vhard, vsoft], hardg + softg + [vhardg, vsoftg]): GPU[id(a)] = g_
print('raster', W, 'x', H, 'in', round(time.time() - t0, 1), 's', flush=True)

def edt(mask_free, return_indices=False):
    """distance from each pixel to the nearest False pixel of mask_free (GPU, same as scipy distance_transform_edt)."""
    t_ = time.time(); r = cndi.distance_transform_edt(mask_free, return_indices=return_indices); T['edt'] += time.time() - t_
    return r

_SRC = r'''
#define DIST(z,y,x) dist[((long long)(z)*h+(y))*w+(x)]
#define IDX(z,y,x) (((long long)(z)*h+(y))*w+(x))
__device__ __forceinline__ bool okc(const unsigned char* passT, const unsigned char* st, long long i){ return passT[i] || st[i]; }
// candidate distances into cell (z,y,x), in a fixed order; cb(cand, from_index) is called for each legal edge.
// in-plane move d from u=(y-dy,x-dx) to v: same passability + diagonal corner rule and the same cost as the CPU dijkstra.
#define FOR_EDGES(BODY) { \
  const int DX[8]={1,-1,0,0,1,1,-1,-1}; const int DY[8]={0,0,1,-1,1,-1,1,-1}; \
  const double DC[8]={1.0,1.0,1.0,1.0,1.4142,1.4142,1.4142,1.4142}; \
  long long v=IDX(z,y,x); \
  if (okc(passT,st,v)) { double cv=costT[v]; \
    for(int d=0; d<8; d++){ int ux=x-DX[d], uy=y-DY[d]; if(ux<0||uy<0||ux>=w||uy>=h) continue; \
      if(d>=4){ if(!(okc(passT,st,IDX(z,uy,x)) || okc(passT,st,IDX(z,y,ux)))) continue; } \
      long long u=IDX(z,uy,ux); double cand = dist[u] + DC[d]*(1.0+cv) + (z==1?0.2:0.0); BODY } } \
  long long p2=(long long)y*w+x; \
  if (passV[p2]) { for(int z2=0; z2<L; z2++){ if(z2==z) continue; long long u=IDX(z2,y,x); \
      double cand = dist[u] + vcost + costV[p2]; BODY } } }

extern "C" __global__ void sweep(double* dist, const unsigned char* passT, const double* costT, const unsigned char* passV,
    const double* costV, const unsigned char* st, int L, int h, int w, int dir, double vcost, int* changed){
  int t = blockIdx.x*blockDim.x + threadIdx.x;
  int nl = (dir<2) ? L*h : L*w; if (t>=nl) return;
  int z, fx; if (dir<2){ z=t/h; fx=t%h; } else { z=t/w; fx=t%w; }
  int n = (dir<2) ? w : h; int any=0;
  for (int s=0; s<n; s++){
    int i = (dir==0||dir==2) ? s : n-1-s; int x, y; if (dir<2){ x=i; y=fx; } else { y=i; x=fx; }
    double best = DIST(z,y,x);
    FOR_EDGES( if (cand < best) best = cand; )
    if (best < DIST(z,y,x)) { DIST(z,y,x) = best; any=1; }
  }
  if (any) *changed = 1;
}
extern "C" __global__ void prevk(const double* dist, const unsigned char* passT, const double* costT, const unsigned char* passV,
    const double* costV, const unsigned char* st, const unsigned char* src, int L, int h, int w, double vcost, long long* prev){
  long long t = (long long)blockIdx.x*blockDim.x + threadIdx.x; if (t >= (long long)L*h*w) return;
  int z = t/((long long)h*w); int y = (t/w)%h; int x = t%w;
  prev[t] = -1; double dv = dist[t]; if (src[t] || dv >= 1e17) return;
  long long found = -1;
  FOR_EDGES( if (found < 0 && cand == dv) found = u; )
  prev[t] = found;
}
'''
_mod = cp.RawModule(code=_SRC, options=('-std=c++14',))
_sweep = _mod.get_function('sweep'); _prevk = _mod.get_function('prevk')

def dijkstra(passT, costT, passV, costV, src, tgt, vcost):
    """GPU wavefront replacement of the numba dijkstra: Gauss-Seidel Bellman-Ford with alternating row/column sweeps
    (GAMER-style) until a full round changes nothing, then prev pointers from the fixed point. Same edges, same costs,
    same passability; returns (end, prev) like the CPU version (prev on the host for the usual path reconstruction)."""
    L, h, w = passT.shape
    pT = passT.astype(cp.uint8); st = (src | tgt).astype(cp.uint8); pV = passV.astype(cp.uint8)
    cT = cp.ascontiguousarray(costT, cp.float64); cV = cp.ascontiguousarray(costV, cp.float64)
    dist = cp.full((L, h, w), 1e18, cp.float64); dist[src] = 0.0
    ch = cp.zeros(1, cp.int32); vc = np.float64(vcost); B = 64
    args = lambda d: (dist, pT, cT, pV, cV, st, np.int32(L), np.int32(h), np.int32(w), np.int32(d), vc, ch)
    while True:
        ch.fill(0)
        for d in (0, 1, 2, 3):
            nl = L * h if d < 2 else L * w
            _sweep(((nl + B - 1) // B,), (B,), args(d))
        T['sweeps'] += 1
        if int(ch.get()[0]) == 0: break
    dt = cp.where(tgt, dist, cp.inf)
    end = int(cp.argmin(dt))
    if not float(dt.ravel()[end]) < 1e17: return -1, None
    prev = cp.empty(L * h * w, cp.int64); N = L * h * w
    _prevk(((N + 255) // 256,), (256,), (dist, pT, cT, pV, cV, st, src.astype(cp.uint8), np.int32(L), np.int32(h), np.int32(w), vc, prev))
    return end, prev.reshape(L, h, w).get()

_S33 = cp.ones((3, 3), cp.int32)
def islands(v, sl):
    """GPU labelling (cupyx), same 8-connectivity; the small union-find over via-joined label pairs runs on the host."""
    t_ = time.time()
    m, vb = map(cp.asarray, net_copper(items, next(n for n, i in names.items() if i == v), LAY, sl, RES, X0, Y0))
    lab = cp.zeros((NL,) + m[0].shape, cp.int32); off = 0
    for i in range(NL):
        l, k = cndi.label(m[i], structure=_S33); k = int(k); lab[i] = cp.where(l > 0, l + off, 0); off += k
    parent = list(range(off + 1))
    def f(a):
        while parent[a] != a: parent[a] = parent[parent[a]]; a = parent[a]
        return a
    for i1 in range(NL - 1):
        both = vb & (lab[i1] > 0) & (lab[i1 + 1] > 0)
        key = cp.unique(lab[i1][both].astype(cp.int64) * (off + 1) + lab[i1 + 1][both]).get()
        for kk in key.tolist(): a, b = divmod(kk, off + 1); parent[f(a)] = f(b)
    if off:
        mp = cp.asarray(np.array([f(a) for a in range(off + 1)], np.int32)); lab = mp[lab]
    T['isl'] += time.time() - t_
    return lab

def exact_bad(net, segs, vias, w, clr, rip):
    t_ = time.time()
    try: return _exact_bad(net, segs, vias, w, clr, rip)
    finally: T['exact'] += time.time() - t_
def _exact_bad(net, segs, vias, w, clr, rip):
    geo = [(LineString([a, b]), w / 2, {LAY[li]}) for (a, b, li) in segs] + [(Point(x, y), VIA_D / 2, {'F.Cu', 'B.Cu', 'In', 'In1.Cu', 'In2.Cu'}) for (x, y) in vias]
    for (c, r, ls) in geo:
        q = c.buffer(r + 0.85)
        for it in near_items(q):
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
    it = add_item(g, net, ls, rippable(net), kind, src); by_net.setdefault(net, []).append(it); bucket_add(it); return it
def kill(it):
    it['alive'] = False
def redraw_net(n):
    # gpu2: clear only the bounding box of everything this net ever drew (soft pixels of v come only from its soft items)
    t_ = time.time(); v = names[n]
    bb = [it['gd'].bounds for it in by_net.get(n, []) if it['soft'] and 'gd' in it and not it['gd'].is_empty]
    if bb:
        cx0 = max(0, int((min(b[0] for b in bb) - X0) / RES) - 3); cy0 = max(0, int((min(b[1] for b in bb) - Y0) / RES) - 3)
        cx1 = min(W, int((max(b[2] for b in bb) - X0) / RES) + 4); cy1 = min(H, int((max(b[3] for b in bb) - Y0) / RES) + 4)
        s_ = (slice(cy0, cy1), slice(cx0, cx1))
        for a in soft + [vsoft]:
            h_ = a[s_]; h_[h_ == v] = 0
        for a in softg + [vsoftg]:
            g_ = a[s_]; g_[g_ == v] = 0
    T['redraw'] += time.time() - t_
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
        lab = islands(v, sl); cnt = cp.bincount(lab.ravel()); cnt[0] = 0
        if int(cp.count_nonzero(cnt)) <= 1: return True, created, victims, ''
        main = int(cp.argmax(cnt))          # first largest island, as max(sizes) over sorted ids
        src = lab == main; tgt = (lab > 0) & ~src
        hp = HARDC.get(net)
        if hp is None:
            hpT = cp.zeros(src.shape, cp.bool_); dmin = None
            for i in range(NL):
                hf = (hardg[i][sl] != 0) & (hardg[i][sl] != v)
                dh = edt(~hf) if bool(hf.any()) else cp.full(hf.shape, 1e9); hpT[i] = dh >= rt
                dmin = dh if dmin is None else cp.minimum(dmin, dh)
            vhf = (vhardg[sl] != 0) & (vhardg[sl] != v)
            dvh = edt(~vhf) if bool(vhf.any()) else cp.full(vhf.shape, 1e9)
            hp = HARDC[net] = (hpT, (dmin >= rv) & (dvh >= rv))
        if soft_dirty[0]:
            near = []
            for i in range(NL):
                sw = softg[i][sl]; sf = (sw != 0) & (sw != v)
                if bool(sf.any()):
                    ds, idx = edt(~sf, return_indices=True); lb = sw[idx[0], idx[1]]
                else: ds = cp.full(sf.shape, 1e9); lb = cp.zeros(sf.shape, cp.int32)
                near.append((ds, lb))
            vsf = (vsoftg[sl] != 0) & (vsoftg[sl] != v)
            dvs = edt(~vsf) if bool(vsf.any()) else cp.full(vsf.shape, 1e9)
            softc[0] = (near, dvs, cp.stack([n_[0] for n_ in near]), cp.stack([n_[1] for n_ in near])); soft_dirty[0] = False
        near, dvs, DSs, LBs = softc[0]
        passT = hp[0].copy(); costT = cp.zeros(src.shape, cp.float64)
        if allow_rip and locked:
            lkv = cp.asarray([names[n_] for n_ in locked], cp.int32)
            for i in range(NL):
                lk = cp.isin(softg[i][sl], lkv)
                if bool(lk.any()): passT[i] &= edt(~lk) >= rt
        dsmin = DSs.min(axis=0)
        for i in range(NL):
            if allow_rip: costT[i] = cp.where(near[i][0] < rt, RIP, 0.0)
            else: passT[i] &= near[i][0] >= rt
        if allow_rip:
            passV = hp[1].copy()
            costV = cp.where((dvs < rv) | (dsmin < rv), RIP * 4, 0.0)
        else:
            passV = hp[1] & (dsmin >= rv) & (dvs >= rv); costV = cp.zeros(src.shape[1:], cp.float64)
        for (bx, by) in blocks:
            cx, cy = int((bx - X0) / RES) - x0, int((by - Y0) / RES) - y0; r = int(rt) + 2
            passT[:, max(0, cy - r):cy + r, max(0, cx - r):cx + r] = False; passV[max(0, cy - r):cy + r, max(0, cx - r):cx + r] = False
        for i_ in range(NL):
            if LAY[i_].startswith('In'): costT[i_] += PL.get('inner_pen', 1.0)
        tr = time.time(); end, prev = dijkstra(passT, costT, passV, costV, src, tgt, VCOST); t_route += time.time() - tr
        if end < 0: return False, created, victims, 'nopath'
        srch = src.get()
        hh, ww = src.shape[1], src.shape[2]; path = []; cur = end
        while cur >= 0:
            z = cur // (hh * ww); y = (cur // ww) % hh; x = cur % ww; path.append((z, x, y))
            if srch[z, y, x]: break
            cur = prev[z, y, x]
        path.reverse()
        rip = set()
        pz, px_, py = (cp.asarray([p_[k] for p_ in path], cp.int64) for k in range(3))
        pds = DSs[pz, py, px_].get(); plb = LBs[pz, py, px_].get()
        for k in range(len(path)):
            if pds[k] < rt and plb[k] > 1: rip.add(int(plb[k]))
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
ORD = os.environ.get('FR_ORDER', 'plan')
_ref = {}
for p in G['pads']:
    if p['net'] and p['ref'] in CFG['exit_plan']['ics']: _ref[p['net']] = _ref.get(p['net'], 0) + 1
def _hp(n): xs = [q[0] for q in pads_by[n]]; ys = [q[1] for q in pads_by[n]]; return max(xs) - min(xs) + max(ys) - min(ys)
if ORD == 'constrained': order.sort(key=lambda n: -_ref.get(n, 0))
elif ORD == 'longest': order.sort(key=lambda n: -_hp(n))
elif ORD == 'shortest': order.sort(key=_hp)
elif ORD.startswith('random'): random.Random(int(ORD[6:] or 0)).shuffle(order)
print('order', ORD, 'settings', {k: PL.get(k) for k in ('depth', 'budget', 'rounds')}, flush=True)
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
        if not ok: undo(allc, ripped_log)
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
print('GPU timers: edt', round(T['edt'], 1), 's islands', round(T['isl'], 1), 's search', round(t_route, 1), 's sweep-rounds', T['sweeps'],
      'exact', round(T['exact'], 1), 's redraw', round(T['redraw'], 1), 's', flush=True)
json.dump(dict(order=ORD, settings={k: PL.get(k) for k in ('depth', 'budget', 'rounds')}, routed=len(ok_nets), of=len(order),
               vias=len(out['vias']), tracks=len(out['tracks']), wall=round(time.time() - t0, 1), search=round(t_route, 1),
               failed=sorted(failed)), open(sys.argv[3][:-5] + '_summary.json', 'w'))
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
