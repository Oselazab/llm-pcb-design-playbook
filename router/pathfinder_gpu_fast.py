"""pathfinder_gpu.py (header taken from fastroute_gpu2.py) / fastroute3: grid router outside KiCad with transactional rip-up (a push is kept only if every pushed net re-routes) (numpy/scipy/numba + shapely).
usage: python3 fastroute2.py geom.json plan.json out.json
plan.json: {"nets":[{"net","w","clr"}], "res":0.05, "via_cost_mm":1.5, "margin_mm":6, "rip_penalty":40,
            "max_rounds":4, "fixed_regex":"...", "reserve":"reserve.json"}
Copper is HARD (pads, keepouts, vias/tracks of fixed nets, escape stubs w<=0.1, plane-net copper) or SOFT
(routed tracks/vias of signal nets). A path may cross SOFT copper at a penalty per pixel; the nets it crosses are
ripped (all their soft copper) and queued again with a growing history penalty (PathFinder style).
Output: {"tracks":[...],"vias":[...],"remove_tracks":[...],"remove_vias":[...],"failed":[...]}"""
import sys, json, math, time, re, os, random
from rcfg import CFG   # board-specific constants: config.yaml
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
    for p in PRO['netclass_patterns']:
        if fnmatch.fnmatchcase(b, p['pattern']): c = p['netclass']; break
    _cc[n] = CLS[c]; return CLS[c]
BASECLR = PL.get('base_clr', 0.127)
def nclr(n): return max(BASECLR, ncls(n).get('clearance', BASECLR)) if n else BASECLR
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
    m = [(hardg[i][sl] == v) | (softg[i][sl] == v) for i in range(NL)]
    lab = cp.zeros((NL,) + m[0].shape, cp.int32); off = 0
    for i in range(NL):
        l, k = cndi.label(m[i], structure=_S33); k = int(k); lab[i] = cp.where(l > 0, l + off, 0); off += k
    vb = (vhardg[sl] == v) | (vsoftg[sl] == v)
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


# =====================================================================================================================
# pathfinder_gpu.py: negotiated-congestion (PathFinder) routing on the GPU.
# Everything above this line is the rasteriser + GPU helpers of fastroute_gpu2.py. All copper in the geometry
# (pads, power copper, the pin exits from exit_plan.py) is fixed; only the plan's nets are routed.
# Per iteration: nets whose windows do not overlap are packed into one padded stack and searched together by a
# batched sweep wavefront (one launch for the whole batch). Occupancy / history / cost grids stay on the GPU.
# Cell cost = (1+hist)*(1+pres*occ_other) (+1 on In2.Cu); pres *= 1.5 and hist += 1 on still-overlapping cells.
# After at most PF_ITERS iterations: legalise (re-route overlapping nets with overlaps forbidden, else drop).
# =====================================================================================================================
for i in range(NL):                       # all existing copper is fixed for PathFinder
    hardg[i] = cp.where(softg[i] != 0, softg[i], hardg[i])
vhardg = cp.where(vsoftg != 0, vsoftg, vhardg)

pads_by = {}
for p in G['pads']:
    if p['net']: pads_by.setdefault(p['net'], []).append(p['at'])
spec_by = {s['net']: s for s in PL['nets']}
def spec(net):
    s = spec_by.get(net, {}); return max(s.get('w', 0.12), WMIN.get(net, 0), 0.1), max(s.get('clr', 0.13), nclr(net))
M = PL.get('margin_mm', 4)
ITERS = int(os.environ.get('PF_ITERS', PL.get('pf_iters', 30)))
PRES0, PRES_F, HIST_F = 0.5, 1.5, 1.0
CELL_BUDGET = int(os.environ.get('PF_CELLS', 20_000_000))     # cells per batch stack (L*Hm*Wm*B)
_RAW_DIRS = PL.get('layer_dirs', CFG.get('board', {}).get('layer_dirs', []))
_DIR_MAP = {'H': 1, 'V': 2, 'ANY': 0, '': 0}
LAYER_DIRS = [_DIR_MAP.get(str(_RAW_DIRS[i]).upper(), 0) if i < len(_RAW_DIRS) else (1 if i % 2 == 0 else 2) for i in range(NL)]
WW_PEN = float(PL.get('wrong_way_pen', CFG.get('board', {}).get('wrong_way_pen', 0.2)))

_BSRC = r'''
#define IDX(z,y,x) (base + ((long long)(z)*Hm+(y))*Wm+(x))
__device__ __forceinline__ bool okc(const unsigned char* passT, const unsigned char* st, long long i){ return passT[i] || st[i]; }
#define FOR_EDGES(BODY) { \
  const int DX[8]={1,-1,0,0,1,1,-1,-1}; const int DY[8]={0,0,1,-1,1,-1,1,-1}; \
  const float DC[8]={1.0,1.0,1.0,1.0,1.4142f,1.4142f,1.4142f,1.4142f}; \
  long long v=IDX(z,y,x); \
  if (okc(passT,st,v)) { float cv=costT[v]; \
    for(int d=0; d<8; d++){ int ux=x-DX[d], uy=y-DY[d]; if(ux<0||uy<0||ux>=w||uy>=h) continue; \
      if(d>=4){ if(!(okc(passT,st,IDX(z,uy,x)) || okc(passT,st,IDX(z,y,ux)))) continue; } \
      float ww = ((ldir[z]==1 && DY[d]!=0 && DX[d]==0) || (ldir[z]==2 && DX[d]!=0 && DY[d]==0)) ? wwpen : 0.0f; \
      long long u=IDX(z,uy,ux); float cand = dist[u] + DC[d]*(1.0f+cv) + ww + (z==1?0.2f:0.0f); BODY } } \
  long long p2=vbase+(long long)y*Wm+x; \
  if (passV[p2]) { for(int z2=0; z2<L; z2++){ if(z2==z) continue; long long u=IDX(z2,y,x); \
      float cand = dist[u] + vcost + costV[p2]; BODY } } }
extern "C" __global__ void sweepB(float* dist, const unsigned char* passT, const float* costT, const unsigned char* passV,
    const float* costV, const unsigned char* st, const int* ldir, float wwpen, int B, int L, int Hm, int Wm, const int* hs, const int* ws, int dir, float vcost, int* changed){
  long long t = (long long)blockIdx.x*blockDim.x + threadIdx.x;
  int per = (dir<2) ? L*Hm : L*Wm; if (t >= (long long)B*per) return;
  int b = t / per; int r = t % per; int h = hs[b], w = ws[b]; if (h == 0) return;
  int z, fx; if (dir<2){ z=r/Hm; fx=r%Hm; if (fx>=h) return; } else { z=r/Wm; fx=r%Wm; if (fx>=w) return; }
  long long base = (long long)b*L*Hm*Wm; long long vbase = (long long)b*Hm*Wm;
  int n = (dir<2) ? w : h; int any=0;
  for (int s=0; s<n; s++){
    int i = (dir==0||dir==2) ? s : n-1-s; int x, y; if (dir<2){ x=i; y=fx; } else { y=i; x=fx; }
    float best = dist[IDX(z,y,x)];
    FOR_EDGES( if (cand < best) best = cand; )
    if (best < dist[IDX(z,y,x)]) { dist[IDX(z,y,x)] = best; any=1; }
  }
  if (any) *changed = 1;
}
// trace one path per batch item straight from the converged distances (no prev array needed)
extern "C" __global__ void traceB(const float* dist, const unsigned char* passT, const float* costT, const unsigned char* passV,
    const float* costV, const unsigned char* st, const unsigned char* src, const int* ldir, float wwpen, int B, int L, int Hm, int Wm, const int* hs, const int* ws,
    float vcost, const long long* ends, long long* out, int maxlen, int* lens){
  int b = blockIdx.x*blockDim.x + threadIdx.x; if (b >= B) return;
  lens[b] = 0; int h = hs[b], w = ws[b]; if (h == 0 || ends[b] < 0) return;
  long long base = (long long)b*L*Hm*Wm; long long vbase = (long long)b*Hm*Wm;
  long long cur = ends[b]; int n = 0;
  while (n < maxlen) {
    long long loc = cur; int z = loc/((long long)Hm*Wm); int y = (loc/Wm)%Hm; int x = loc%Wm;
    out[(long long)b*maxlen + n++] = cur;
    if (src[base+cur]) break;
    float dv = dist[base+cur]; long long found = -1;
    FOR_EDGES( if (found < 0 && cand == dv) found = u - base; )
    if (found < 0) { n = -n; break; }
    cur = found;
  }
  lens[b] = n;
}
'''
_bmod = cp.RawModule(code=_BSRC, options=('-std=c++14',))
_sweepB = _bmod.get_function('sweepB'); _traceB = _bmod.get_function('traceB')
_LDIR_GPU = cp.asarray(LAYER_DIRS, cp.int32)
MAXLEN = 30000

def search_batch(pT, cT, pV, cV, src, tgt, hs, ws, vcost, dist=None):
    """pT,cT,src,tgt: (B,L,Hm,Wm); pV,cV: (B,Hm,Wm). Returns (list of path index arrays (local flat z,y,x) or None, dist).
    With dist given (from the previous connection of the same nets), the sweeps continue from it: adding sources only
    lowers distances, so the old field is a valid upper bound and only the area near the new tree has to re-converge."""
    B, L, Hm, Wm = pT.shape
    st = (src | tgt).astype(cp.uint8); pT8 = pT.astype(cp.uint8); pV8 = pV.astype(cp.uint8)
    if dist is None: dist = cp.full(pT.shape, 1e18, cp.float32)
    dist[src] = 0.0
    hs_ = cp.asarray(hs, cp.int32); ws_ = cp.asarray(ws, cp.int32); ch = cp.zeros(1, cp.int32); vc = np.float32(vcost); ww_ = np.float32(WW_PEN); TB = 64
    T['rnd'] = 0
    while True:
        if T['rnd'] % 2 == 0: ch.fill(0)        # flag covers a pair of rounds; stop when a whole pair changed nothing
        for d in (0, 1, 2, 3):
            nl = B * L * (Hm if d < 2 else Wm)
            _sweepB(((nl + TB - 1) // TB,), (TB,), (dist, pT8, cT, pV8, cV, st, _LDIR_GPU, ww_, np.int32(B), np.int32(L), np.int32(Hm), np.int32(Wm), hs_, ws_, np.int32(d), vc, ch))
        T['sweeps'] += 1
        rnd = T.get('rnd', 0) + 1; T['rnd'] = rnd
        if rnd % 2 == 0 and int(ch.get()[0]) == 0: break   # convergence flag read every 2nd round (1 sync per 8 launches)
        if rnd % 2 == 1: continue
    T['rnd'] = 0
    dt = cp.where(tgt, dist, cp.inf).reshape(B, -1)
    ends = cp.argmin(dt, axis=1); ok = cp.take_along_axis(dt, ends[:, None], 1)[:, 0] < 1e17
    ends = cp.where(ok, ends, -1).astype(cp.int64)
    out = cp.empty((B, MAXLEN), cp.int64); lens = cp.zeros(B, cp.int32)
    _traceB(((B + 31) // 32,), (32,), (dist, pT8, cT, pV8, cV, st, src.astype(cp.uint8), _LDIR_GPU, ww_, np.int32(B), np.int32(L), np.int32(Hm), np.int32(Wm),
                                       hs_, ws_, vc, ends, out, np.int32(MAXLEN), lens))
    lens = lens.get()
    return [out[b, :lens[b]] if lens[b] > 0 else None for b in range(B)], dist

# ---------------- per-net static data ----------------
def _net_box(pts, margin_mm):
    x0 = max(0, int((min(p[0] for p in pts) - margin_mm - X0) / RES)); x1 = min(W, int((max(p[0] for p in pts) + margin_mm - X0) / RES))
    y0 = max(0, int((min(p[1] for p in pts) - margin_mm - Y0) / RES)); y1 = min(H, int((max(p[1] for p in pts) + margin_mm - Y0) / RES))
    return (x0, y0, x1, y1), (slice(y0, y1), slice(x0, x1))

def expand_window(nd, margin_mm):
    pts = nd['pts']
    bx, sl = _net_box(pts, margin_mm)
    if bx != nd['box']:
        nd['box'] = bx; nd['sl'] = sl; nd['hp'] = None; nd['margin'] = margin_mm
        return True
    return False

order = [s['net'] for s in PL['nets'] if s['net'] in pads_by and s['net'] in names]
NET = {}
for net in order:
    w, clr = spec(net); pts = pads_by[net]
    bx, sl = _net_box(pts, M)
    NET[net] = dict(w=w, clr=clr, v=names[net], pts=pts, margin=M, box=bx, sl=sl,
                    rt=(w / 2 + clr) / RES + 0.8, rv=(VIA_D / 2 + clr) / RES + 0.8, path=[], fp=None, hp=None)
WM = 0.06                                                              # footprint margin seen by the 0.10 mm nets
WMW = max(0.06, max(nd['w'] for nd in NET.values()) / 2 + 0.005)       # margin seen by wider nets (half the widest track + 5 um)
for nd in NET.values(): nd['wide'] = nd['w'] > 2 * WM + 0.001
t_s = time.time()
def static_pass(nd):
    if nd['hp'] is None:
        sl, v = nd['sl'], nd['v']; dmin = None; hpT = []
        for i in range(NL):
            hf = (hardg[i][sl] != 0) & (hardg[i][sl] != v)
            dh = edt(~hf) if bool(hf.any()) else cp.full(hf.shape, 1e9); hpT.append(dh >= nd['rt'])
            dmin = dh if dmin is None else cp.minimum(dmin, dh)
        vhf = (vhardg[sl] != 0) & (vhardg[sl] != v)
        dvh = edt(~vhf) if bool(vhf.any()) else cp.full(vhf.shape, 1e9)
        nd['hp'] = (cp.stack(hpT), (dmin >= nd['rv']) & (dvh >= nd['rv']))
        nd['lab'] = islands(v, sl)
    return nd['hp']

# ---------------- occupancy (global, on GPU) ----------------
occ = cp.zeros((NL, H, W), cp.int16); occW = cp.zeros((NL, H, W), cp.int16); vocc = cp.zeros((H, W), cp.int16); hist = cp.zeros((NL, H, W), cp.float32); vhist = cp.zeros((H, W), cp.float32)
def footprint(nd):
    """dilated footprint of a routed net: (y0,x0, fpT[L,h,w] bool, fpV[h,w] bool) in global coords."""
    cells = cp.concatenate(nd['path']) if nd['path'] else None
    if cells is None: return None
    z, y, x = cells[:, 0], cells[:, 1], cells[:, 2]
    w, clr = nd['w'], nd['clr']
    rf = (w / 2 + clr + WM) / RES; rvt = (VIA_D / 2 + clr + WM) / RES; rfW = (w / 2 + clr + WMW) / RES; rvtW = (VIA_D / 2 + clr + WMW) / RES; rtv = (VIA_D / 2 + clr + w / 2) / RES; rvv = (VIA_D + clr) / RES
    pad = int(max(rf, rvt, rfW, rvtW, rtv, rvv)) + 2
    gy0 = max(0, int(y.min()) - pad); gx0 = max(0, int(x.min()) - pad); gy1 = min(H, int(y.max()) + pad + 1); gx1 = min(W, int(x.max()) + pad + 1)
    h, ww = gy1 - gy0, gx1 - gx0
    cen = cp.zeros((NL, h, ww), cp.bool_); cen[z, y - gy0, x - gx0] = True
    vm = cp.zeros((h, ww), cp.bool_)
    for vz in nd['vias']: vm[vz[0] - gy0, vz[1] - gx0] = True
    dv = edt(~vm) if len(nd['vias']) else cp.full((h, ww), 1e9)
    fpT = cp.zeros((NL, h, ww), cp.bool_); fpTW = cp.zeros((NL, h, ww), cp.bool_); dall = None
    for i in range(NL):
        di = edt(~cen[i]) if bool(cen[i].any()) else cp.full((h, ww), 1e9)
        fpT[i] = (di <= rf) | (dv <= rvt); fpTW[i] = (di <= rfW) | (dv <= rvtW); dall = di if dall is None else cp.minimum(dall, di)
    fpV = (dall <= rtv) | (dv <= rvv)
    return (gy0, gx0, fpT, fpV, fpTW)
def fp_apply(nd, sign):
    f = nd['fp']
    if f is None: return
    gy0, gx0, fpT, fpV, fpTW = f; h, ww = fpV.shape
    occ[:, gy0:gy0 + h, gx0:gx0 + ww] += sign * fpT.astype(cp.int16); occW[:, gy0:gy0 + h, gx0:gx0 + ww] += sign * fpTW.astype(cp.int16); vocc[gy0:gy0 + h, gx0:gx0 + ww] += sign * fpV.astype(cp.int16)
def overlaps(nd):
    """path cells of this net that lie in another net's footprint (occ includes this net's own footprint once)."""
    if not nd['path']: return 0
    oc = occW if nd['wide'] else occ
    c = cp.concatenate(nd['path']); n = int((oc[c[:, 0], c[:, 1], c[:, 2]] > 1).sum())
    if nd['vias']:
        vv = cp.asarray(nd['vias'], cp.int64); n += int((vocc[vv[:, 0], vv[:, 1]] > 1).sum())
    return n

# ---------------- batched routing of a list of nets ----------------
def route_nets(nets, pres, forbid=False):
    """route each net from scratch in its window (all nets here have disjoint windows). Returns set of failed nets."""
    for n_ in nets: fp_apply(NET[n_], -1); NET[n_]['fp'] = None; NET[n_]['path'] = []; NET[n_]['vias'] = []
    nds = [NET[n_] for n_ in nets]; B = len(nds)
    Hm = max(nd['sl'][0].stop - nd['sl'][0].start for nd in nds); Wm = max(nd['sl'][1].stop - nd['sl'][1].start for nd in nds)
    pT = cp.zeros((B, NL, Hm, Wm), cp.bool_); cT = cp.zeros((B, NL, Hm, Wm), cp.float32)
    pV = cp.zeros((B, Hm, Wm), cp.bool_); cV = cp.zeros((B, Hm, Wm), cp.float32)
    lab = cp.zeros((B, NL, Hm, Wm), cp.int32); hs = []; ws = []
    for b, nd in enumerate(nds):
        hpT, hpV = static_pass(nd); sl = nd['sl']; h, w = hpV.shape; hs.append(h); ws.append(w)
        o = (occW if nd['wide'] else occ)[:, sl[0], sl[1]].astype(cp.float64); vo = vocc[sl].astype(cp.float64)
        if forbid:
            pT[b, :, :h, :w] = hpT & (o == 0); pV[b, :h, :w] = hpV & (vo == 0); cT[b, :, :h, :w] = 0.0
        else:
            pT[b, :, :h, :w] = hpT; pV[b, :h, :w] = hpV
            cT[b, :, :h, :w] = (1.0 + HIST_F * hist[:, sl[0], sl[1]]) * (1.0 + pres * o) - 1.0
            cV[b, :h, :w] = VCOST * ((1.0 + HIST_F * vhist[sl]) * (1.0 + pres * vo) - 1.0)
        for i_ in range(NL):
            if LAY[i_].startswith('In'): cT[b, i_, :h, :w] += PL.get('inner_pen', 1.0)
        lab[b, :, :h, :w] = nd['lab']
    # tree = largest island; repeatedly connect the nearest other island
    cnt = [cp.bincount(lab[b].ravel()) for b in range(B)]
    tree = cp.zeros((B, NL, Hm, Wm), cp.bool_); hs_live = list(hs); failed = set()
    for b in range(B):
        c_ = cnt[b].copy(); c_[0] = 0
        if int(cp.count_nonzero(c_)) <= 1: hs_live[b] = 0; continue
        tree[b] = lab[b] == int(cp.argmax(c_))
    dist = None
    while any(hs_live):
        tgt = (lab > 0) & ~tree
        for b in range(B):
            if hs_live[b] and not bool(tgt[b].any()): hs_live[b] = 0
        if not any(hs_live): break
        live = cp.asarray([1 if h_ else 0 for h_ in hs_live], cp.bool_)[:, None, None, None]
        tr = time.time()
        paths, dist = search_batch(pT, cT, pV, cV, tree & live, tgt & live, hs_live, ws, VCOST, dist)
        T['search'] += time.time() - tr
        for b in range(B):
            if not hs_live[b]: continue
            p_ = paths[b]
            if p_ is None: failed.add(nets[b]); hs_live[b] = 0; continue
            fl = tree[b].ravel(); fl[p_] = True
            end = int(p_[0]); lv = int(lab[b].ravel()[end])
            if lv: tree[b] |= lab[b] == lv
            nd = nds[b]; y0, x0 = nd['sl'][0].start, nd['sl'][1].start
            z = p_ // (Hm * Wm); y = (p_ // Wm) % Hm; x = p_ % Wm
            zyx = cp.stack([z, y + y0, x + x0], 1); nd['path'].append(zyx)
            zz = z.get(); yy = (y + y0).get(); xx = (x + x0).get()
            for k in range(len(zz) - 1):
                if zz[k] != zz[k + 1]: nd['vias'].append((int(yy[k]), int(xx[k])))
    for b, nd in enumerate(nds):
        if nets[b] in failed: nd['path'] = []; nd['vias'] = []
        nd['fp'] = footprint(nd); fp_apply(nd, +1)
    return failed

def batches(nets, disjoint=True):
    """greedy first-fit packing of nets into batches under a cell budget; disjoint=True also keeps windows pairwise
    disjoint (exact sequential semantics), disjoint=False lets overlapping windows share a batch (parallel PathFinder:
    every net of a batch sees the occupancy as it was at the start of the batch)."""
    out = []
    for n_ in sorted(nets, key=lambda n_: -((NET[n_]['box'][2] - NET[n_]['box'][0]) * (NET[n_]['box'][3] - NET[n_]['box'][1]))):
        bx = NET[n_]['box']; put = False
        for bt in out:
            if disjoint and any(not (bx[2] <= NET[m]['box'][0] or NET[m]['box'][2] <= bx[0] or bx[3] <= NET[m]['box'][1] or NET[m]['box'][3] <= bx[1]) for m in bt): continue
            hm = max([NET[m]['box'][3] - NET[m]['box'][1] for m in bt] + [bx[3] - bx[1]]); wm = max([NET[m]['box'][2] - NET[m]['box'][0] for m in bt] + [bx[2] - bx[0]])
            if (len(bt) + 1) * NL * hm * wm > CELL_BUDGET: continue
            bt.append(n_); put = True; break
        if not put: out.append([n_])
    return out

# ---------------- main loop ----------------
print('pathfinder: nets', len(order), 'iters', ITERS, 'setup', round(time.time() - t0, 1), 's', flush=True)
pres = PRES0; todo = list(order); unroutable = set(); best = None; stats = []
for it in range(ITERS):
    ti = time.time(); bl = batches(todo, disjoint=os.environ.get('PF_DISJOINT', '0') == '1')
    for bt in bl: unroutable |= route_nets(bt, pres)
    ov = {n_: overlaps(NET[n_]) for n_ in order if NET[n_]['path']}
    bad = [n_ for n_, k in ov.items() if k > 0]
    for n_ in bad:   # history on the cells that still overlap
        c = cp.concatenate(NET[n_]['path']); m = (occW if NET[n_]['wide'] else occ)[c[:, 0], c[:, 1], c[:, 2]] > 1
        cc = c[m]; hist[cc[:, 0], cc[:, 1], cc[:, 2]] += 1.0
        if NET[n_]['vias']:
            vv = cp.asarray(NET[n_]['vias'], cp.int64); mv = vocc[vv[:, 0], vv[:, 1]] > 1; vhist[vv[mv, 0], vv[mv, 1]] += 1.0
    nvia = sum(len(NET[n_]['vias']) for n_ in order)
    st = dict(iter=it + 1, routed_paths=len(todo), batches=len(bl), overlapping_nets=len(bad), overlap_cells=int(sum(ov.values())),
              no_path=len(unroutable), vias=nvia, pres=round(pres, 2), s=round(time.time() - ti, 2)); stats.append(st)
    print('iter', st, flush=True)
    todo = [n_ for n_ in bad if n_ not in unroutable] + [n_ for n_ in order if n_ in unroutable and not NET[n_]['path']]
    # progressive window expansion for nets stuck with no path or persistent overlaps past half-iters
    tiers = [M * 2.5, M * 5.0, max(X1 - X0, Y1 - Y0)]
    for n_ in todo:
        if n_ in unroutable or it >= ITERS // 2:
            cur_m = NET[n_]['margin']
            nxt_m = next((tm for tm in tiers if tm > cur_m + 0.1), None)
            if nxt_m is not None:
                expand_window(NET[n_], nxt_m)
    unroutable = set()
    pres = min(pres * PRES_F, float(os.environ.get("PF_PRES_MAX", 200)))   # cap: huge pres only slows convergence of the sweeps
    if not bad: break

# ---------------- legalise (with progressive expansion + transactional cluster rip-up) ----------------
tl = time.time()
bad = [n_ for n_ in order if (NET[n_]['path'] and overlaps(NET[n_]) > 0) or not NET[n_]['path']]
dropped = []
CLUSTER_MAX = int(os.environ.get('PF_CLUSTER', 6))
FULL_M = max(X1 - X0, Y1 - Y0)

def _box_overlap(a, b):
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])

def _snap(nets_list):
    return {m: (list(NET[m]['path']), list(NET[m]['vias']), NET[m]['fp']) for m in nets_list}

def _restore(snap):
    for m, (p, v, fp) in snap.items():
        fp_apply(NET[m], -1)
        NET[m]['path'] = p; NET[m]['vias'] = v; NET[m]['fp'] = fp
        fp_apply(NET[m], +1)

for n_ in sorted(bad, key=lambda n_: overlaps(NET[n_])):
    if NET[n_]['path'] and overlaps(NET[n_]) == 0: continue
    f = route_nets([n_], 0.0, forbid=True)
    if not f and NET[n_]['path'] and overlaps(NET[n_]) == 0:
        continue
    # 1) Retry with full-board window
    expand_window(NET[n_], FULL_M)
    f = route_nets([n_], 0.0, forbid=True)
    if not f and NET[n_]['path'] and overlaps(NET[n_]) == 0:
        continue
    # 2) Transactional cluster rip-up: rip up nearby routed nets, negotiate, then legalise together
    fp_apply(NET[n_], -1); NET[n_]['fp'] = None; NET[n_]['path'] = []; NET[n_]['vias'] = []
    bx = NET[n_]['box']
    nbrs = [m for m in order if m != n_ and NET[m]['path'] and _box_overlap(bx, NET[m]['box'])]
    nbrs.sort(key=lambda m: (NET[m]['box'][2] - NET[m]['box'][0]) * (NET[m]['box'][3] - NET[m]['box'][1]))
    cluster = nbrs[:CLUSTER_MAX]
    if cluster:
        snap = _snap([n_] + cluster)
        before_ok = sum(1 for m in [n_] + cluster if snap[m][0])
        c_pres = 1.0
        for _ci in range(12):
            for cm in [n_] + cluster:
                route_nets([cm], c_pres, forbid=False)
            c_pres = min(c_pres * 1.6, 200.0)
        for cm in [n_] + cluster:
            if NET[cm]['path'] and overlaps(NET[cm]) > 0:
                cf = route_nets([cm], 0.0, forbid=True)
                if cf or overlaps(NET[cm]) > 0:
                    fp_apply(NET[cm], -1); NET[cm]['fp'] = None; NET[cm]['path'] = []; NET[cm]['vias'] = []
        after_ok = sum(1 for m in [n_] + cluster if NET[m]['path'] and overlaps(NET[m]) == 0)
        if after_ok > before_ok:
            continue
        _restore(snap)
    fp_apply(NET[n_], -1); NET[n_]['fp'] = None; NET[n_]['path'] = []; NET[n_]['vias'] = []; dropped.append(n_)
print('legalise', len(bad), 'overlapping/open ->', len(dropped), 'dropped in', round(time.time() - tl, 1), 's', flush=True)

# ---------------- output ----------------
def mmc(x, y): return (round(X0 + (x + 0.5) * RES, 4), round(Y0 + (y + 0.5) * RES, 4))
tracks = []; vias = []; ok_nets = []; failed = {}
for n_ in order:
    nd = NET[n_]
    lab = nd.get('lab')
    single = lab is not None and int(cp.count_nonzero(cp.bincount(lab.ravel())[1:])) <= 1
    if not nd['path'] and not single:
        failed[n_] = 'dropped (overlap)' if n_ in dropped else 'no path'; continue
    ok_nets.append(n_)
    for seg in nd['path']:
        path = [tuple(r) for r in seg.get().tolist()][::-1]
        i = 0
        while i < len(path) - 1:
            z, y, x = path[i]; z2, y2, x2 = path[i + 1]
            if z2 != z: vias.append(dict(net=n_, at=list(mmc(x, y)), d=VIA_D, drill=VIA_DR)); i += 1; continue
            j = i + 1; ddx, ddy = x2 - x, y2 - y
            while j + 1 < len(path) and path[j + 1][0] == z and (path[j + 1][2] - path[j][2], path[j + 1][1] - path[j][1]) == (ddx, ddy): j += 1
            tracks.append(dict(net=n_, layer=LAY[z], a=list(mmc(x, y)), b=list(mmc(path[j][2], path[j][1])), w=nd['w'])); i = j
exit_t = [dict(net=t['net'], layer=t['layer'], a=t['pts'][0], b=t['pts'][1], w=t['w'], exit=True) for t in G['tracks'] if t.get('exit')]
exit_v = [dict(net=v['net'], at=v['at'], d=v['d'], drill=v['drill'], exit=True) for v in G['vias'] if v.get('exit')]
out = dict(tracks=exit_t + tracks, vias=exit_v + vias, remove_tracks=[], remove_vias=[], failed=failed)
json.dump(out, open(sys.argv[3], 'w'))
wall = round(time.time() - t0, 1)
summ = dict(routed=len(ok_nets), of=len(order), vias_new=len(vias), vias_exit=len(exit_v), tracks=len(out['tracks']), iterations=stats,
            legalise=dict(overlapping=len(bad), dropped=dropped), wall=wall, search=round(T['search'], 1), edt=round(T['edt'], 1),
            sweeps=T['sweeps'], failed=failed)
json.dump(summ, open(sys.argv[3][:-5] + '_summary.json', 'w'), indent=1)
# export congestion heatmap (2 mm tiles) for nudge_parts.py
tile_px = max(1, int(round(2.0 / RES)))
h_tot = (hist.sum(axis=0) + vhist * 2.0).get()
hotspots = []
for ty in range(0, H, tile_px):
    for tx in range(0, W, tile_px):
        score = float(h_tot[ty:ty + tile_px, tx:tx + tile_px].max())
        if score > 0.5:
            hotspots.append(dict(
                bbox=[round(X0 + tx * RES, 3), round(Y0 + ty * RES, 3),
                      round(X0 + min(W, tx + tile_px) * RES, 3), round(Y0 + min(H, ty + tile_px) * RES, 3)],
                score=round(score, 2),
            ))
hotspots.sort(key=lambda r: -r['score'])
hm = dict(hotspots=hotspots[:50], failed={n_: dict(reason=rs, pads=pads_by.get(n_, [])) for n_, rs in failed.items()})
json.dump(hm, open(sys.argv[3][:-5] + '_heatmap.json', 'w'), indent=1)
print('routed', len(ok_nets), 'of', len(order), 'new vias', len(vias), '+ exit vias', len(exit_v), 'wall', wall, 's search', round(T['search'], 1), 's edt', round(T['edt'], 1), 's')
print('failed', sorted(failed))
