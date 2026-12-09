"""Apply fastroute2 output in one KiCad edit: remove ripped tracks/vias, add new ones, refill once.
usage: cad run apply_fastroute.py out.json"""
import sys, json, time
from rcfg import CFG   # board-specific constants: config.yaml
from cad import kicad_pcb
from kicode.board_types import Via, Track
from kicode.geometry import Vector2
from kicode.proto.board.board_types_pb2 import BoardLayer
from kicode.util.units import from_mm
F = json.load(open(sys.argv[1])); t0 = time.time()
L = {'F.Cu': BoardLayer.BL_F_Cu, 'B.Cu': BoardLayer.BL_B_Cu, 'In1.Cu': BoardLayer.BL_In1_Cu, 'In2.Cu': BoardLayer.BL_In2_Cu}
def k2(x, y): return (round(x, 2), round(y, 2))
rt = set()
for t in F['remove_tracks']:
    a, b = k2(*t['pts'][0]), k2(*t['pts'][-1]); rt.add((t['net'], a, b)); rt.add((t['net'], b, a))
rv = {(v['net'], k2(*v['at'])) for v in F['remove_vias']}
with kicad_pcb.edit(CFG['paths']['board']) as b:
    nets = {n.name: n for n in b.get_nets()}
    dele = []
    for t in b.get_tracks():
        s, e = t.start, t.end
        key = (t.net.name, k2(s.x / 1e6, s.y / 1e6), k2(e.x / 1e6, e.y / 1e6))
        if key in rt: dele.append(t)
    for v in b.get_vias():
        if (v.net.name, k2(v.position.x / 1e6, v.position.y / 1e6)) in rv: dele.append(v)
    print('remove', len(dele), 'of', len(F['remove_tracks']) + len(F['remove_vias']))
    if dele: b.remove_items(dele)
    items = []
    for v in F['vias']:
        o = Via(); o.position = Vector2.from_xy_mm(*v['at']); o.diameter = from_mm(v['d']); o.drill_diameter = from_mm(v['drill']); o.net = nets[v['net']]; items.append(o)
    for t in F['tracks']:
        o = Track(); o.start = Vector2.from_xy_mm(*t['a']); o.end = Vector2.from_xy_mm(*t['b']); o.width = from_mm(t['w']); o.layer = L[t['layer']]; o.net = nets[t['net']]; items.append(o)
    b.create_items(items); b.refill_zones(); print('created', len(items), 'in', round(time.time() - t0, 1), 's')
