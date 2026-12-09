"""Dump board copper geometry to JSON for shapely-based tools. usage: cad run python export_geom.py board out.json"""
import sys,json
from rcfg import CFG   # board-specific constants: config.yaml
from cad import kicad_pcb
b=kicad_pcb.read(sys.argv[1])
D={'pads':[],'tracks':[],'vias':[],'fills':[],'keepouts':[],'parts':[]}
for p in b.pads:
    ref=p.part if isinstance(p.part,str) else getattr(p.part,'ref',str(p.part))
    D['pads'].append(dict(ref=ref,num=p.number,net=p.net or '',side=p.side,poly=[list(q[:2]) for q in p.polygon] if p.polygon and not isinstance(p.polygon[0][0],tuple) else [list(q[:2]) for q in p.polygon[0]],drill=p.drill,at=list(p.at[:2])))
for t in b.tracks:
    D['tracks'].append(dict(net=t.net or '',layer=t.layer,pts=[list(q[:2]) for q in t.points],w=t.width,arc=bool(t.arc)))
for v in b.vias:
    D['vias'].append(dict(net=v.net or '',at=list(v.at[:2]),d=v.diameter,drill=v.drill))
for z in b.zones:
    polys=[]
    for f in (z.fills or ()):
        polys.append([[list(q[:2]) for q in f]] if f and not isinstance(f[0][0],tuple) else [[list(q[:2]) for q in ring] for ring in f])
    D['fills'].append(dict(net=z.net,name=z.name,layer=z.layer,layers=list(z.layers) if z.layers else [z.layer],prio=z.priority,polys=polys,outline=[list(q[:2]) for q in z.outline]))
for r in b.rule_areas:
    D['keepouts'].append(dict(name=r.name,layers=list(r.layers) if r.layers else [r.layer],rule=str(r.rule),outline=[list(q[:2]) for q in r.outline]))
for p in b.parts:
    D['parts'].append(dict(ref=p.ref,at=list(p.at[:2]),side=p.side,rot=p.rotation))
json.dump(D,open(sys.argv[2],'w'))
print({k:len(v) for k,v in D.items()})
