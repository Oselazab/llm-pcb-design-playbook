"""Build a clean-raster plan: strip signal copper (keep fixed nets: hard band, power, planes, pairs), list nets to route.
usage: python3 strip_plan.py geom.json pro.json dru out_geom.json out_plan.json"""
import sys, json, re, fnmatch
from rcfg import CFG   # board-specific constants: config.yaml
G = json.load(open(sys.argv[1])); PROJECT = json.load(open(sys.argv[2])); PRO = PROJECT['net_settings']; DRU = open(sys.argv[3]).read()
CLS = {c['name']: c for c in PRO['classes']}
def cls(n):
    for p in (PRO.get('netclass_patterns') or []):
        if fnmatch.fnmatchcase(n, p['pattern']): return p['netclass']
    return 'Default'
WRULE = set(re.findall(r"[AB]\.NetName\s*==\s*'([^']*)'", DRU))
FIX = re.compile(CFG['nets']['fixed_regex'])
mains = set(); AX = 1 if CFG['domains']['hard_band_axis'] == 'y' else 0; BAND = CFG['domains']['hard_band_below']   # nets with copper in the hard band stay fixed
for t in G['tracks']:
    if any(p[AX] < BAND for p in t['pts']): mains.add(t['net'])
for v in G['vias']:
    if v['at'][AX] < BAND: mains.add(v['net'])
def strip(n):
    return n and not FIX.search(n) and cls(n) in CFG['classes']['routable'] and n not in WRULE and n not in mains
npads = {}
for p in G['pads']:
    if p['net']: npads[p['net']] = npads.get(p['net'], 0) + 1
S = {n for n in npads if strip(n)}
rt = [t for t in G['tracks'] if t['net'] in S]; rv = [v for v in G['vias'] if v['net'] in S]
G['tracks'] = [t for t in G['tracks'] if t['net'] not in S]; G['vias'] = [v for v in G['vias'] if v['net'] not in S]
json.dump(G, open(sys.argv[4], 'w'))
# track width: the net class, or classes.default_width_mm for the Default class; never below the board's own minimum
WMIN = max(0.1, PROJECT.get('board', {}).get('design_settings', {}).get('rules', {}).get('min_track_width') or 0)
RULES = PROJECT.get('board', {}).get('design_settings', {}).get('rules', {})
CMIN = max(0.1, RULES.get('min_clearance') or 0)   # DRC holds every net to the board's own minimum, also when its class asks for less
DEFW = CFG['classes'].get('default_width_mm')
def width(n):
    if cls(n) == 'Default' and DEFW: return max(WMIN, DEFW)
    return max(WMIN, CLS[cls(n)].get('track_width') or 0)
nets = []
for n in S:
    if npads[n] < 2: continue
    c = CLS[cls(n)]; nets.append(dict(net=n, w=width(n), clr=max(CMIN, c.get('clearance', 0.1))))
# shortest nets first (pad bbox half-perimeter)
at = {}
for p in G['pads']: at.setdefault(p['net'], []).append(p['at'])
def hp(n): xs = [a[0] for a in at[n]]; ys = [a[1] for a in at[n]]; return max(xs) - min(xs) + max(ys) - min(ys)
nets.sort(key=lambda s: hp(s['net']))
json.dump(dict(nets=nets, strip_tracks=rt, strip_vias=rv), open(sys.argv[5], 'w'))
print('strip nets', len(S), 'route nets', len(nets), 'removed tracks', len(rt), 'vias', len(rv), 'kept tracks', len(G['tracks']))
