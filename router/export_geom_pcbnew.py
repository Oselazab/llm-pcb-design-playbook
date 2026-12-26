"""Dump board copper geometry to JSON (same format as export_geom.py) with KiCad's own pcbnew.
usage: <kicad python> export_geom_pcbnew.py board.kicad_pcb out.json [base_clr=0.1]
Extra over export_geom.py:
 - pads carry "clr" when the pad or its footprint has a local clearance override;
 - every override pad WITHOUT a net (fiducials, holes) also becomes a keepout "PADCLR_<ref>.<num>": the pad grown by
   (override - base_clr), so every router/checker that adds the routed net's own clearance (>= base_clr) to a keepout
   keeps the full override gap. Override pads WITH a net are listed in "pad_clr_overrides" for the gate.
Always export from the exact board that the result will be written back to."""
import sys, json
from rcfg import CFG   # board-specific constants: config.yaml
import pcbnew

src, dst = sys.argv[1], sys.argv[2]
BASE = float(sys.argv[3]) if len(sys.argv) > 3 else CFG['clearance']['base_mm']
b = pcbnew.LoadBoard(src)
mm = pcbnew.ToMM
CU = list(CFG['board']['copper_layers'])
LID = {n: b.GetLayerID(n) for n in CU}
STD = lambda lid: b.GetStandardLayerName(lid)   # "F.Cu" also when the board renames the layer; config.yaml and pads use these

def ring(chain):
    return [[round(mm(chain.CPoint(i).x), 6), round(mm(chain.CPoint(i).y), 6)] for i in range(chain.PointCount())]

def polys(sps):
    out = []
    for i in range(sps.OutlineCount()):
        rings = [ring(sps.Outline(i))] + [ring(sps.Hole(i, h)) for h in range(sps.HoleCount(i))]
        out.append(rings)
    return out

def opt(v):
    try:
        if v is None: return 0.0
        if hasattr(v, 'has_value'): return mm(v.value()) if v.has_value() else 0.0
        return mm(v)
    except Exception:
        return 0.0

D = {'pads': [], 'tracks': [], 'vias': [], 'fills': [], 'keepouts': [], 'parts': [], 'pad_clr_overrides': [],
     'layer_names': {b.GetLayerName(i): n for n, i in LID.items()}}   # DRC reports use the board's own names
for fp in b.GetFootprints():
    ref = fp.GetReference(); q = fp.GetPosition()
    D['parts'].append(dict(ref=ref, at=[mm(q.x), mm(q.y)], side='bottom' if fp.IsFlipped() else 'top', rot=fp.GetOrientationDegrees()))
    fclr = opt(fp.GetLocalClearance())
    for p in fp.Pads():
        on = [n for n in CU if p.IsOnLayer(LID[n])]
        if not on: continue
        th = p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH)
        side = 'both' if th or ('F.Cu' in on and 'B.Cu' in on) else ('top' if 'F.Cu' in on else 'bottom')
        lay = LID['F.Cu'] if 'F.Cu' in on else LID[on[0]]
        sp = p.GetEffectivePolygon(lay, pcbnew.ERROR_OUTSIDE)   # a round pad must not look smaller than it is
        pl = polys(sp)
        pts = pl[0][0] if pl else []
        at = p.GetPosition(); dr = p.GetDrillSize()
        d = dict(ref=ref, num=p.GetNumber(), net=p.GetNetname() or '', side=side, poly=pts,
                 drill=mm(min(dr.x, dr.y)) if th and dr.x > 0 else 0, at=[mm(at.x), mm(at.y)])
        c = max(opt(p.GetLocalClearance()), fclr)
        if c > BASE + 1e-6:
            d['clr'] = c
            if d['net']:
                D['pad_clr_overrides'].append(dict(ref=ref, num=d['num'], net=d['net'], clr=c))
            else:
                g = pcbnew.SHAPE_POLY_SET(sp); g.Inflate(pcbnew.FromMM(c - BASE), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, pcbnew.FromMM(0.005))
                for pp in polys(g):
                    D['keepouts'].append(dict(name=f'PADCLR_{ref}.{d["num"]}', layers=CU if side == 'both' else on, rule='pad clearance', outline=pp[0]))
        D['pads'].append(d)
for t in b.GetTracks():
    if t.Type() == pcbnew.PCB_VIA_T:
        q = t.GetPosition()
        D['vias'].append(dict(net=t.GetNetname() or '', at=[mm(q.x), mm(q.y)], d=mm(t.GetWidth(LID['F.Cu'])), drill=mm(t.GetDrillValue())))
    else:
        s, e = t.GetStart(), t.GetEnd()
        D['tracks'].append(dict(net=t.GetNetname() or '', layer=STD(t.GetLayer()), pts=[[mm(s.x), mm(s.y)], [mm(e.x), mm(e.y)]],
                                w=mm(t.GetWidth()), arc=t.Type() == pcbnew.PCB_ARC_T))
allz = list(b.Zones()) + [z for fp in b.GetFootprints() for z in fp.Zones()]
for z in allz:
    if z.IsTeardropArea(): continue                # drawn from its track by KiCad, not a pour
    zl = [n for n in CU if z.IsOnLayer(LID[n])]
    ol = polys(z.Outline()); outline = ol[0][0] if ol else []
    if z.GetIsRuleArea():
        no_track, no_via = z.GetDoNotAllowTracks(), z.GetDoNotAllowVias()
        # an area that only keeps pours or parts out, or marks a room of a multichannel layout, does not stop a track
        if no_track or no_via or (z.GetZoneName() or '').startswith(CFG['domains']['area_prefix']):
            D['keepouts'].append(dict(name=z.GetZoneName() or None, layers=zl or CU, rule=str(no_track), outline=outline, **({} if no_track else {'vias_only': True})))
        continue
    for n in zl:
        D['fills'].append(dict(net=z.GetNetname(), name=z.GetZoneName(), layer=n, layers=[n], prio=z.GetAssignedPriority(),
                               polys=polys(z.GetFilledPolysList(LID[n])) if z.HasFilledPolysForLayer(LID[n]) else [], outline=outline))
# copper that belongs to no net (texts, lines, logos): a keepout, or the router goes straight through it. Footprint graphics
# that touch a pad of their own part are left out: they are part of that pad, and DRC judges them.
def netless(d): return not (hasattr(d, 'GetNetCode') and d.GetNetCode() > 0)
loose = [(d, None) for d in b.GetDrawings()] + [(d, fp) for fp in b.GetFootprints() for d in [*fp.GraphicalItems(), fp.Reference(), fp.Value()]]
for d, fp in loose:
    if not netless(d) or (fp and not getattr(d, 'IsVisible', lambda: True)()): continue
    for n in CU:
        if not d.IsOnLayer(LID[n]): continue
        s = pcbnew.SHAPE_POLY_SET(); d.TransformShapeToPolygon(s, LID[n], 0, pcbnew.FromMM(0.005), pcbnew.ERROR_OUTSIDE)
        if fp and any(p.IsOnLayer(LID[n]) and s.Collide(p.GetEffectivePolygon(LID[n], pcbnew.ERROR_INSIDE).Outline(0), 0) for p in fp.Pads() if p.GetEffectivePolygon(LID[n], pcbnew.ERROR_INSIDE).OutlineCount()): continue
        for pp in polys(s): D['keepouts'].append(dict(name='COPPER_GRAPHIC', layers=[n], rule='netless copper', outline=pp[0]))
# the board edge, with its slots and cut-outs: a keepout, or a track passes every check here and fails DRC at the end
edge = pcbnew.SHAPE_POLY_SET()
if b.GetBoardPolygonOutlines(edge, True):
    grow = max(mm(b.GetDesignSettings().m_CopperEdgeClearance) - BASE, 0.001)
    for rings in polys(edge):
        for r in rings:
            for p, q in zip(r, r[1:] + r[:1]):
                s = pcbnew.SHAPE_POLY_SET()
                line = pcbnew.PCB_SHAPE(b, pcbnew.SHAPE_T_SEGMENT)
                line.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(p[0]), pcbnew.FromMM(p[1]))); line.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(q[0]), pcbnew.FromMM(q[1])))
                line.SetWidth(pcbnew.FromMM(2 * grow)); line.TransformShapeToPolygon(s, LID[CU[0]], 0, pcbnew.FromMM(0.005), pcbnew.ERROR_OUTSIDE)
                for pp in polys(s): D['keepouts'].append(dict(name='BOARD_EDGE', layers=CU, rule='edge clearance', outline=pp[0]))
json.dump(D, open(dst, 'w'))
print({k: len(v) for k, v in D.items()})
