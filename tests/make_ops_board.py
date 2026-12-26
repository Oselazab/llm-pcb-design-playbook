"""Build the small 4-layer board used by test_finish.py. usage: <kicad python> make_ops_board.py out.kicad_pcb"""
import sys

import pcbnew

V = lambda x, y: pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))
b = pcbnew.BOARD()
b.SetCopperLayerCount(4)
b.SetLayerName(pcbnew.F_Cu, "top side")        # renamed layers: the tools must still work with F.Cu and B.Cu
b.SetLayerName(pcbnew.B_Cu, "back")
corners = [(0, 0), (40, 0), (40, 30), (0, 30), (0, 0)]
for p, q in zip(corners, corners[1:]):
    s = pcbnew.PCB_SHAPE(b)
    s.SetShape(pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(V(*p))
    s.SetEnd(V(*q))
    s.SetLayer(pcbnew.Edge_Cuts)
    b.Add(s)
NET = {}
for n in ("GND", "SIG", "CAP", "unconnected-(U1-Pad3)"):
    NET[n] = pcbnew.NETINFO_ITEM(b, n)
    b.Add(NET[n])


def part(ref, x, y, pads, bottom=False):
    f = pcbnew.FOOTPRINT(b)
    f.SetReference(ref)
    for num, dx, net in pads:
        p = pcbnew.PAD(f)
        p.SetNumber(num)
        p.SetShape(getattr(pcbnew, "PAD_SHAPE_RECTANGLE", None) or pcbnew.PAD_SHAPE_RECT)
        p.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        p.SetLayerSet(p.SMDMask())
        p.SetSize(V(0.6, 0.4))
        p.SetPosition(V(dx, 0))
        if hasattr(p, "SetLocalCoord"):            # KiCad 7 keeps the pad's own offset separately
            p.SetLocalCoord()
        p.SetNet(NET[net])
        f.Add(p)
    b.Add(f)
    f.SetPosition(V(x, y))
    if bottom:
        try:
            f.Flip(V(x, y), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
        except (AttributeError, TypeError):
            f.Flip(V(x, y), False)


def track(net, layer, w, p, q):
    t = pcbnew.PCB_TRACK(b)
    t.SetStart(V(*p))
    t.SetEnd(V(*q))
    t.SetLayer(layer)
    t.SetWidth(pcbnew.FromMM(w))
    t.SetNet(NET[net])
    b.Add(t)


def via(net, p):
    v = pcbnew.PCB_VIA(b)
    v.SetPosition(V(*p))
    v.SetWidth(pcbnew.FromMM(0.6))
    v.SetDrill(pcbnew.FromMM(0.3))
    v.SetNet(NET[net])
    b.Add(v)


F, B = pcbnew.F_Cu, pcbnew.B_Cu
part("U1", 10, 10, [("1", -1, "SIG"), ("2", 0, "GND"), ("3", 1, "unconnected-(U1-Pad3)")])
part("R1", 25, 10, [("1", -1, "SIG"), ("2", 1, "GND")])
part("C1", 10, 20, [("1", -1, "CAP"), ("2", 1, "GND")], bottom=True)
part("C2", 30, 20, [("1", -1, "CAP"), ("2", 1, "GND")])
track("SIG", F, 0.15, (9, 10), (9, 8))
track("SIG", F, 0.15, (9, 8), (24, 8))
track("SIG", F, 0.15, (24, 8), (24, 10))
track("CAP", F, 0.1, (29, 20), (27, 20))
track("CAP", F, 0.1, (27, 20), (28.5, 18.5))
track("CAP", B, 0.1, (28.6, 18.5), (28.6, 17))
via("CAP", (28.5, 18.5))
via("CAP", (28.6, 18.5))
gnd = next(p for f in b.GetFootprints() if f.GetReference() == "C1" for p in f.Pads() if p.GetNumber() == "2").GetPosition()
track("GND", B, 0.2, (pcbnew.ToMM(gnd.x), 20), (11, 21))
via("GND", (11, 21))
text = pcbnew.PCB_TEXT(b)
text.SetText("TOP")
text.SetPosition(V(30, 26))
text.SetLayer(F)
b.Add(text)
z = pcbnew.ZONE(b)
z.SetLayer(pcbnew.In1_Cu)
z.SetNet(NET["GND"])
z.Outline().NewOutline()
for p in ((1, 1), (39, 1), (39, 29), (1, 29)):
    z.Outline().Append(V(*p))
b.Add(z)
for name, x, tracks, vias in (("NO_TRACKS", 32, True, True), ("NO_VIAS", 34, False, True), ("NO_POUR", 36, False, False)):
    area = pcbnew.ZONE(b)
    area.SetIsRuleArea(True)
    area.SetZoneName(name)
    area.SetLayer(F)
    area.SetDoNotAllowTracks(tracks)
    area.SetDoNotAllowVias(vias)
    for allow in ("SetDoNotAllowPads", "SetDoNotAllowFootprints"):
        getattr(area, allow)(False)
    area.Outline().NewOutline()
    for p in ((x, 3), (x + 1, 3), (x + 1, 5), (x, 5)):
        area.Outline().Append(V(*p))
    b.Add(area)
pcbnew.SaveBoard(sys.argv[1], b)
