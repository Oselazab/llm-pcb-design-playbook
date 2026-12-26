"""Write router output back with KiCad's own pcbnew (no running KiCad needed).
usage: <kicad python> apply_pcbnew.py base.kicad_pcb plan.json out.json result.kicad_pcb [removed.json]
  plan.json    : strip_tracks / strip_vias (removed: net + both endpoints / position, 0.01 mm)
  out.json     : tracks / vias to add (exit stubs included); remove_tracks/remove_vias also honoured
  removed.json : optional extra removal list (same format as plan.json strip_*)
"""
import sys, json, time, re
from rcfg import CFG   # board-specific constants: config.yaml
import pcbnew

TOL = 0.01
t0 = time.time()
WHOLE = '--whole-nets' in sys.argv   # strip ALL track/via copper of every stripped net
args = [a for a in sys.argv[1:] if not a.startswith('--')]
base, plan_f, out_f, dst = args[:4]
extra_f = args[4] if len(args) > 4 else None

def q(v):  # quantise to tolerance grid
    return round(v / TOL)

def keyp(x, y):
    return (q(x), q(y))

def near(tbl, net, p):
    """look up p with +-1 cell slack so 0.01 mm rounding edges still match"""
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            k = (net, p[0] + dx, p[1] + dy)
            if k in tbl:
                return k
    return None

def realnet(n):
    return re.sub(r'_x$', '', n)

plan = json.load(open(plan_f))
out = json.load(open(out_f))
rm_t = list(plan.get('strip_tracks', [])) + list(out.get('remove_tracks', []))
rm_v = list(plan.get('strip_vias', [])) + list(out.get('remove_vias', []))
if extra_f:
    ex = json.load(open(extra_f))
    rm_t += ex.get('strip_tracks', ex.get('remove_tracks', []))
    rm_v += ex.get('strip_vias', ex.get('remove_vias', []))

seg_want = {}
for t in rm_t:
    a, b = keyp(*t['pts'][0]), keyp(*t['pts'][-1])
    seg_want[(t['net'], a, b)] = seg_want[(t['net'], b, a)] = False
via_want = {(v['net'],) + keyp(*v['at']): False for v in rm_v}

board = pcbnew.LoadBoard(base)
mm = pcbnew.ToMM
dele = []
strip_nets = ({t['net'] for t in plan.get('strip_tracks', [])} | {v['net'] for v in plan.get('strip_vias', [])} |
              {n['net'] for n in plan.get('nets', [])}) if WHOLE else set()
strip_nets -= set(plan.get('keep_copper', []))   # nets routed as additions only: their existing copper stays
# removals listed in out.json / removed.json (e.g. exit_plan's moved plane fan-out) are literal, never whole-net
extra_whole = 0
for t in board.GetTracks():
    net = t.GetNetname()
    if net in strip_nets:
        # matched-or-not, the net is re-routed from scratch: drop all its copper
        if t.Type() == pcbnew.PCB_VIA_T:
            p = t.GetPosition(); k = near(via_want, net, keyp(mm(p.x), mm(p.y)))
            if k: via_want[k] = True
            else: extra_whole += 1
        else:
            s, e = t.GetStart(), t.GetEnd()
            a, b = keyp(mm(s.x), mm(s.y)), keyp(mm(e.x), mm(e.y))
            if (net, a, b) in seg_want: seg_want[(net, a, b)] = seg_want[(net, b, a)] = True
            else: extra_whole += 1
        dele.append(t); continue
    if t.Type() == pcbnew.PCB_VIA_T:
        p = t.GetPosition(); k = near(via_want, net, keyp(mm(p.x), mm(p.y)))
        if k: via_want[k] = True; dele.append(t)
    else:
        s, e = t.GetStart(), t.GetEnd()
        a, b = keyp(mm(s.x), mm(s.y)), keyp(mm(e.x), mm(e.y))
        hit = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for ex_ in (-1, 0, 1):
                    for ey in (-1, 0, 1):
                        k = (net, (a[0] + dx, a[1] + dy), (b[0] + ex_, b[1] + ey))
                        if k in seg_want: hit = k; break
                    if hit: break
                if hit: break
            if hit: break
        if hit:
            seg_want[hit] = True
            seg_want[(hit[0], hit[2], hit[1])] = True
            dele.append(t)
dele += [z for z in board.Zones() if z.IsTeardropArea() and z.GetNetname() in strip_nets]   # they belong to the old tracks
for d in dele:
    board.Remove(d)
miss_t = sum(1 for k, v in seg_want.items() if not v) // 2
miss_v = sum(1 for v in via_want.values() if not v)
print(f'removed {len(dele)} items (asked {len(rm_t)} tracks + {len(rm_v)} vias); '
      f'not found: {miss_t} tracks, {miss_v} vias; whole-net extras removed: {extra_whole}')

LAY = {n: board.GetLayerID(n) for n in CFG['board']['copper_layers']}
nets = board.GetNetsByName()
def net_of(n):
    n = realnet(n)
    if not nets.has_key(n):
        raise SystemExit(f'net not on board: {n}')
    return nets[n]

V = lambda x, y: pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))
nt = nv = 0
for t in out['tracks']:
    o = pcbnew.PCB_TRACK(board)
    o.SetStart(V(*t['a'])); o.SetEnd(V(*t['b']))
    o.SetWidth(pcbnew.FromMM(t['w'])); o.SetLayer(LAY[t['layer']])
    o.SetNet(net_of(t['net'])); board.Add(o); nt += 1
for v in out['vias']:
    o = pcbnew.PCB_VIA(board)
    o.SetViaType(pcbnew.VIATYPE_THROUGH)
    o.SetPosition(V(*v['at']))
    o.SetLayerPair(LAY['F.Cu'], LAY['B.Cu'])
    o.SetWidth(pcbnew.FromMM(v.get('d', CFG['via']['d'])))
    o.SetDrill(pcbnew.FromMM(v.get('drill', CFG['via']['drill'])))
    o.SetNet(net_of(v['net'])); board.Add(o); nv += 1
print(f'added {nt} tracks, {nv} vias ({time.time() - t0:.1f} s)')

t1 = time.time()
board.BuildConnectivity()
pcbnew.ZONE_FILLER(board).Fill(board.Zones())
print(f'refilled {len(board.Zones())} zones ({time.time() - t1:.1f} s)')
board.Save(dst)
print(f'saved {dst} total {time.time() - t0:.1f} s')
