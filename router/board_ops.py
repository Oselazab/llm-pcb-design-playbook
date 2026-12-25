"""board_ops.py: small, checked edits to a .kicad_pcb with KiCad's own pcbnew.

usage: <kicad python> board_ops.py COMMAND in.kicad_pcb out.kicad_pcb [options]
  apply OPS.json                 tracks / vias / remove_tracks / remove_vias / move_vias, as written by the router passes
  dangling DRC.json              delete the tracks and vias the DRC report calls dangling (matched by UUID)
  clear-box NET X0 Y0 X1 Y1      delete the copper of NET that touches the box (mm)
  move-part REF X Y ROT F|B      move one part; copper of its nets that ended on its old pads is deleted
  apply-moves MOVES.json         carry out cap_replace.py moves: old local copper out, parts moved, new vias and stubs in
  strip-moved MOVES.json         only the first step of apply-moves (a base board for a full re-route)
  pin-swap SWAPS.json            [{ref, net, old_pad, new_pad}]: move a net to a free pin and delete its old routing
  widen NET=W [NET=W ...]        widen the segments of these nets; ends on a pad stay within the pad's short side
  class-widths BOARD.kicad_pro REGEX   give the nets that match REGEX their class width (same neck rule at pads)
  merge-vias [MM]                merge same-net vias closer than MM (default 0.15) and move the track ends with them
  chamfer-acute                  cut open-copper corners sharper than 90 degrees
  place-refs DRC.json            move the reference texts named in silkscreen warnings to a clear spot
  refill                         refill the zones only
Options: --islands-always  remove every unconnected copper island when zones are refilled
         --keep UUIDS.json UUIDs that widen / class-widths must leave alone (segments whose change raised a DRC error)
         --log OUT.json    write what was changed (UUID and old value), so a bad change can be taken back

Zones are refilled after every command. The input file is never overwritten. Each command that is given a list fails when an
entry matches nothing. Copy the .kicad_pro and .kicad_dru next to the output before running DRC on it: without them KiCad
checks against default rules and reports a clean board."""
from __future__ import annotations

import fnmatch
import json
import math
import os
import re
import sys
from pathlib import Path

import pcbnew

MM = pcbnew.FromMM
F, B = pcbnew.F_Cu, pcbnew.B_Cu
REMOVED = []      # keeps removed items alive: when python frees them, later pcbnew calls on the board can fail


def vec(x, y):
    return pcbnew.VECTOR2I(MM(float(x)), MM(float(y)))


def is_via(t) -> bool:
    return t.Type() == pcbnew.PCB_VIA_T


def is_track(t) -> bool:
    return t.Type() == pcbnew.PCB_TRACE_T


def via_width(v) -> int:
    try:
        return v.GetWidth(F)          # KiCad 9 and later: width per layer
    except TypeError:
        return v.GetWidth()


def uid(t) -> str:
    return t.m_Uuid.AsString()


def dist(a, b) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def pads(board):
    return [p for f in board.GetFootprints() for p in f.Pads()]


def net_of(board, name):
    n = board.FindNet(name)
    if n is None:
        raise SystemExit(f"net {name!r} is not on the board")
    return n


def add_track(board, net, layer, w, a, b):
    t = pcbnew.PCB_TRACK(board)
    t.SetStart(a)
    t.SetEnd(b)
    t.SetWidth(w)
    t.SetLayer(layer)
    t.SetNet(net)
    board.Add(t)
    return t


def add_via(board, net, at, d, drill):
    v = pcbnew.PCB_VIA(board)
    v.SetPosition(at)
    v.SetLayerPair(F, B)
    v.SetWidth(d)
    v.SetDrill(drill)
    v.SetNet(net)
    board.Add(v)
    return v


def drop(board, items) -> int:
    """Remove items once each. pcbnew hands out a new wrapper per call, so identity is the UUID, not id()."""
    seen = {uid(i): i for i in items}
    for i in seen.values():
        board.Remove(i)
    REMOVED.extend(seen.values())
    return len(seen)


def strict(missing, what) -> None:
    if missing:
        raise SystemExit(f"{len(missing)} {what} matched nothing on the board (wrong base board?): {missing[:5]}")


def cmd_apply(board, args, _opt):
    ops = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    tol = MM(0.002)
    same = lambda p, q: dist(p, q) <= tol
    items, dead, missing = list(board.GetTracks()), [], []
    tracks_by, vias_by = {}, {}
    for t in items:
        if is_track(t):
            tracks_by.setdefault((t.GetNetname(), board.GetStandardLayerName(t.GetLayer())), []).append(t)
        elif is_via(t):
            vias_by.setdefault(t.GetNetname(), []).append(t)
    for r in ops.get("remove_tracks", []):
        a, b = vec(*r["pts"][0]), vec(*r["pts"][-1])
        hit = [t for t in tracks_by.get((r["net"], r["layer"]), [])
               if (same(t.GetStart(), a) and same(t.GetEnd(), b)) or (same(t.GetStart(), b) and same(t.GetEnd(), a))]
        dead += hit
        missing += [] if hit else [r]
    for r in ops.get("remove_vias", []):
        hit = [v for v in vias_by.get(r["net"], []) if same(v.GetPosition(), vec(*r["at"]))]
        dead += hit
        missing += [] if hit else [r]
    moves = []
    for m in ops.get("move_vias", []):
        hit = [v for v in vias_by.get(m["net"], []) if same(v.GetPosition(), vec(*m["old"]))]
        moves += [(v, vec(*m["new"])) for v in hit]
        missing += [] if hit else [m]
    strict(missing, "removals or moves")
    removed = drop(board, dead)
    for v, to in moves:
        v.SetPosition(to)
    for t in ops.get("tracks", []):
        add_track(board, net_of(board, t["net"]), board.GetLayerID(t["layer"]), MM(float(t["w"])), vec(*t["a"]), vec(*t["b"]))
    for v in ops.get("vias", []):
        add_via(board, net_of(board, v["net"]), vec(*v["at"]), MM(float(v["d"])), MM(float(v["drill"])))
    return dict(removed=removed, moved=len(moves), tracks=len(ops.get("tracks", [])), vias=len(ops.get("vias", [])))


def cmd_dangling(board, args, _opt):
    drc = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    ids = {i["uuid"] for v in drc["violations"] if v["type"] in ("track_dangling", "via_dangling") for i in v["items"]}
    return dict(removed=drop(board, [t for t in board.GetTracks() if uid(t) in ids]), flagged=len(ids))


def cmd_clear_box(board, args, _opt):
    net, (x0, y0, x1, y1) = args[0], [MM(float(a)) for a in args[1:5]]
    net_of(board, net)
    box = pcbnew.BOX2I(pcbnew.VECTOR2I(min(x0, x1), min(y0, y1)), pcbnew.VECTOR2I(abs(x1 - x0), abs(y1 - y0)))
    dead = [t for t in board.GetTracks() if t.GetNetname() == net and t.HitTest(box, False)]
    return dict(removed=drop(board, dead))


def cmd_move_part(board, args, _opt):
    ref, x, y, rot, side = args[:5]
    fp = board.FindFootprintByReference(ref)
    if fp is None or side not in ("F", "B"):
        raise SystemExit(f"no part {ref!r}, or side is not F or B")
    dead = []
    for t in board.GetTracks():
        for p in fp.Pads():
            if p.GetNetCode() and p.GetNetCode() == t.GetNetCode() and \
                    (p.HitTest(t.GetPosition()) if is_via(t) else
                     p.IsOnLayer(t.GetLayer()) and (p.HitTest(t.GetStart()) or p.HitTest(t.GetEnd()))):
                dead.append(t)
                break
    removed = drop(board, dead)
    if (side == "B") != fp.IsFlipped():
        try:
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        except (AttributeError, TypeError):
            fp.Flip(fp.GetPosition(), True)
    fp.SetPosition(vec(x, y))
    fp.SetOrientationDegrees(float(rot))
    return dict(moved=ref, copper_removed=removed)


def local_copper(board, moved, reach=2.0):
    """Copper that serves only the moved parts: walk out from their pads, at most `reach` mm, and stop at any other part."""
    ends = lambda t: [t.GetPosition()] if is_via(t) else [t.GetStart(), t.GetEnd()]
    radius = lambda t: (via_width(t) if is_via(t) else t.GetWidth()) / 2
    touches = lambda t, p: (is_via(t) or p.IsOnLayer(t.GetLayer())) and any(p.HitTest(e, MM(0.01)) for e in ends(t))
    by_net, others = {}, {}
    for t in board.GetTracks():
        by_net.setdefault(t.GetNetCode(), []).append(t)
    for f in board.GetFootprints():
        if f.GetReference() not in moved:
            for p in f.Pads():
                others.setdefault(p.GetNetCode(), []).append(p)
    dead = {}
    for f in board.GetFootprints():
        if f.GetReference() not in moved:
            continue
        for pad in f.Pads():
            net = pad.GetNetCode()
            pool = [t for t in by_net.get(net, []) if net > 0 and not any(touches(t, p) for p in others.get(net, []))]
            todo = [t for t in pool if touches(t, pad)]
            seen = {uid(t): t for t in todo}
            while todo:
                a = todo.pop()
                for c in pool:
                    if uid(c) not in seen and (is_via(a) or is_via(c) or a.GetLayer() == c.GetLayer()) \
                            and all(dist(e, pad.GetPosition()) <= MM(reach) for e in ends(c)) \
                            and any(dist(p, q) <= max(radius(a), radius(c)) for p in ends(a) for q in ends(c)):
                        seen[uid(c)] = c
                        todo.append(c)
            dead.update(seen)
    return list(dead.values())


def cmd_strip_moved(board, args, _opt):
    moves = json.loads(Path(args[0]).read_text(encoding="utf-8"))["moves"]
    return dict(removed=drop(board, local_copper(board, {m["ref"] for m in moves})))


def cmd_apply_moves(board, args, _opt):
    plan = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    parts = {f.GetReference(): f for f in board.GetFootprints()}
    strict([m["ref"] for m in plan["moves"] if m["ref"] not in parts], "parts to move")
    removed, vias = cmd_strip_moved(board, args, _opt)["removed"], 0
    stub = MM(float(plan["cfg"].get("stub_w", 0.2)))
    for m in plan["moves"]:
        fp, start = parts[m["ref"]], parts[m["ref"]].GetOrientationDegrees()
        num = {p.GetNumber(): p for p in fp.Pads()}

        def place(sign):
            fp.SetPosition(vec(*m["at"]))
            fp.SetOrientationDegrees((start + sign * m["rot_add"]) % 360)
            return max(dist(num[p["num"]].GetPosition(), vec(*p["at"])) for p in m["pads"])

        # the planner's rotation sense is mirrored on the bottom side: use the one that puts the pads where it said
        if place(+1) > MM(0.01) and place(-1) > MM(0.01):
            raise SystemExit(f"{m['ref']}: pads do not land where the plan says; export the geometry again from this board")
        for p in m["pads"]:
            if p.get("via"):
                net = net_of(board, p["net"])
                add_via(board, net, vec(*p["via"]), MM(plan["cfg"]["via_d"]), MM(plan["cfg"]["via_dr"]))
                add_track(board, net, B if fp.IsFlipped() else F, stub, num[p["num"]].GetPosition(), vec(*p["via"]))
                vias += 1
    return dict(moved=len(plan["moves"]), copper_removed=removed, vias=vias)


def cmd_pin_swap(board, args, _opt):
    log = []
    for s in json.loads(Path(args[0]).read_text(encoding="utf-8")):
        fp = board.FindFootprintByReference(s["ref"])
        by = {p.GetNumber(): p for p in fp.Pads()} if fp else {}
        old, new = by.get(str(s["old_pad"])), by.get(str(s["new_pad"]))
        if old is None or new is None or old.GetNetname() != s["net"]:
            raise SystemExit(f"swap does not fit the board: {s}")
        free = new.GetNetname()
        if free and not free.startswith("unconnected"):
            raise SystemExit(f"pad {s['new_pad']} of {s['ref']} is not free: it is on {free}")
        a, b = net_of(board, s["net"]), new.GetNet()
        new.SetNet(a)
        old.SetNet(b)                  # the freed pad takes over the new pad's no-connect net
        log.append(dict(s, copper_removed=drop(board, [t for t in board.GetTracks() if t.GetNetname() == s["net"]])))
    return dict(swapped=log)


def set_widths(board, want, keep, grow_only):
    """want(netname) -> width or None. A segment that ends on a pad is never set wider than the pad's short side."""
    all_pads, log = pads(board), {}
    for t in board.GetTracks():
        w = want(t.GetNetname()) if is_track(t) and uid(t) not in keep else None
        if w is None:
            continue
        old = t.GetWidth()
        for p in all_pads:
            if p.GetNetCode() == t.GetNetCode() and p.IsOnLayer(t.GetLayer()) and (p.HitTest(t.GetStart()) or p.HitTest(t.GetEnd())):
                if old < w:
                    w = min(w, max(old, min(p.GetSize().x, p.GetSize().y)))
                break
        if w > old or (w < old and not grow_only):
            log[uid(t)] = pcbnew.ToMM(old)
            t.SetWidth(w)
    return log


def cmd_widen(board, args, opt):
    want = {a.rsplit("=", 1)[0]: MM(float(a.rsplit("=", 1)[1])) for a in args}
    for n in want:
        net_of(board, n)
    opt["log_data"] = set_widths(board, want.get, opt["keep"], True)
    return dict(widened=len(opt["log_data"]))


def cmd_class_widths(board, args, opt):
    ns = json.loads(Path(args[0]).read_text(encoding="utf-8"))["net_settings"]
    width = {c["name"]: c.get("track_width") for c in ns["classes"]}

    def want(net):
        if not net or not re.search(args[1], net):
            return None
        name = next((p["netclass"] for p in ns.get("netclass_patterns") or [] if fnmatch.fnmatchcase(net, p["pattern"])), "Default")
        return MM(width[name]) if width.get(name) else None

    opt["log_data"] = set_widths(board, want, opt["keep"], False)
    return dict(changed=len(opt["log_data"]))


def cmd_merge_vias(board, args, _opt):
    limit, n = MM(float(args[0]) if args else 0.15), 0
    vias, gone = [t for t in board.GetTracks() if is_via(t)], set()
    for i, a in enumerate(vias):
        for b in vias[i + 1:]:
            if uid(a) in gone or uid(b) in gone or a.GetNetCode() != b.GetNetCode() or dist(a.GetPosition(), b.GetPosition()) > limit:
                continue
            at, r = b.GetPosition(), via_width(b) / 2
            for t in board.GetTracks():
                if is_track(t) and t.GetNetCode() == b.GetNetCode():
                    if dist(t.GetStart(), at) <= r:
                        t.SetStart(a.GetPosition())
                    if dist(t.GetEnd(), at) <= r:
                        t.SetEnd(a.GetPosition())
            gone.add(uid(b))
            n += 1
    drop(board, [v for v in vias if uid(v) in gone])
    drop(board, [t for t in board.GetTracks() if is_track(t) and dist(t.GetStart(), t.GetEnd()) == 0])
    return dict(merged=n)


def cmd_chamfer_acute(board, _args, _opt):
    all_pads, vias = pads(board), [t for t in board.GetTracks() if is_via(t)]
    arms = {}
    for t in board.GetTracks():
        if is_track(t):
            for end, p in (("s", t.GetStart()), ("e", t.GetEnd())):
                arms.setdefault((t.GetNetCode(), t.GetLayer(), p.x, p.y), []).append((t, end))
    n = 0
    for (net, layer, x, y), joint in arms.items():
        at = pcbnew.VECTOR2I(x, y)
        if len(joint) != 2 or any(p.GetNetCode() == net and p.IsOnLayer(layer) and p.HitTest(at) for p in all_pads) \
                or any(v.GetNetCode() == net and v.HitTest(at) for v in vias):
            continue
        ends = [t.GetEnd() if e == "s" else t.GetStart() for t, e in joint]
        v1, v2 = [(p.x - x, p.y - y) for p in ends]
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        w = min(t.GetWidth() for t, _ in joint)
        if min(l1, l2) < 2 * w or (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2) < 0.01:      # 90 degrees or wider
            continue
        d = min(max(w, MM(0.15)), 0.9 * l1, 0.9 * l2)
        cut = [pcbnew.VECTOR2I(int(x + v[0] / l * d), int(y + v[1] / l * d)) for v, l in ((v1, l1), (v2, l2))]
        for (t, e), p in zip(joint, cut):
            (t.SetStart if e == "s" else t.SetEnd)(p)
        add_track(board, joint[0][0].GetNet(), layer, w, *cut)
        n += 1
    return dict(chamfered=n)


def cmd_place_refs(board, args, _opt):
    drc = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    names = {m.group(1) for v in drc["violations"] if v["type"].startswith("silk") for i in v["items"]
             if (m := re.match(r"Reference field of (\S+)", i["description"]))}
    silk = {F: pcbnew.F_SilkS, B: pcbnew.B_SilkS}
    obstacles = {F: [], B: []}

    def box(item, grow):
        bb = item.GetBoundingBox()
        r = pcbnew.BOX2I(bb.GetPosition(), bb.GetSize())
        r.Inflate(MM(grow))
        return r

    for fp in board.GetFootprints():
        for side in (F, B):
            obstacles[side] += [box(p, 0.15) for p in fp.Pads() if p.IsOnLayer(side)]
            obstacles[side] += [box(g, 0.1) for g in fp.GraphicalItems() if g.GetLayer() == silk[side] and "TEXT" not in g.GetClass().upper()]
        if fp.GetReference() not in names and fp.Reference().IsVisible():
            obstacles[B if fp.IsFlipped() else F].append(box(fp.Reference(), 0.1))
    for d in board.GetDrawings():
        for side in (F, B):
            if d.GetLayer() == silk[side]:
                obstacles[side].append(box(d, 0.1))
    edge = board.GetBoardEdgesBoundingBox()
    edge.Inflate(-MM(0.35))
    moved, stuck = [], []
    for fp in sorted((f for f in board.GetFootprints() if f.GetReference() in names), key=lambda f: f.GetReference()):
        side, text = (B if fp.IsFlipped() else F), fp.Reference()
        old, old_angle = text.GetPosition(), text.GetTextAngleDegrees()
        c = fp.GetBoundingBox(False, False)
        spot = None
        for angle in (0, 90):
            text.SetTextAngleDegrees(angle)
            tb = text.GetBoundingBox()
            hw, hh = tb.GetWidth() / 2, tb.GetHeight() / 2
            cx, cy = c.GetCenter().x, c.GetCenter().y
            for gap in (MM(0.1 + 0.6 * k) for k in range(4)):
                for x, y in ((cx, c.GetTop() - hh - gap), (cx, c.GetBottom() + hh + gap), (c.GetLeft() - hw - gap, cy), (c.GetRight() + hw + gap, cy)):
                    text.SetPosition(pcbnew.VECTOR2I(int(x), int(y)))
                    bb = text.GetBoundingBox()
                    if edge.Contains(bb) and not any(o.Intersects(bb) for o in obstacles[side]):
                        spot = bb
                        break
                if spot:
                    break
            if spot:
                break
        if spot:
            moved.append(fp.GetReference())
            obstacles[side].append(box(text, 0.1))
        else:                                          # never hide a reference silently: put it back and say so
            text.SetTextAngleDegrees(old_angle)
            text.SetPosition(old)
            stuck.append(fp.GetReference())
    return dict(moved=len(moved), no_room=stuck)


COMMANDS = {
    "apply": cmd_apply, "apply-moves": cmd_apply_moves, "strip-moved": cmd_strip_moved, "dangling": cmd_dangling,
    "clear-box": cmd_clear_box, "move-part": cmd_move_part, "pin-swap": cmd_pin_swap, "widen": cmd_widen,
    "class-widths": cmd_class_widths, "merge-vias": cmd_merge_vias, "chamfer-acute": cmd_chamfer_acute,
    "place-refs": cmd_place_refs, "refill": lambda *_: {},
}


def main() -> None:
    argv, opt = sys.argv[1:], dict(keep=set(), log=None, log_data={}, islands=False)
    if "--islands-always" in argv:
        argv.remove("--islands-always")
        opt["islands"] = True
    for name in ("--keep", "--log"):
        if name in argv:
            i = argv.index(name)
            value = argv[i + 1]
            del argv[i:i + 2]
            opt[name[2:]] = set(json.loads(Path(value).read_text(encoding="utf-8"))) if name == "--keep" else value
    if len(argv) < 3 or argv[0] not in COMMANDS:
        raise SystemExit(__doc__)
    cmd, src, dst = argv[:3]
    if os.path.abspath(src) == os.path.abspath(dst):
        raise SystemExit("write to a new file: the input board is the only way back")
    board = pcbnew.LoadBoard(src)
    result = COMMANDS[cmd](board, argv[3:], opt)
    if opt["islands"]:
        for z in board.Zones():
            if not z.GetIsRuleArea():
                z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(dst, board)
    if opt["log"]:
        Path(opt["log"]).write_text(json.dumps(opt["log_data"], indent=1), encoding="utf-8")
    print(cmd, json.dumps(result))


if __name__ == "__main__":
    main()
