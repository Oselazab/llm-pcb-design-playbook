"""grid_astar.py: octilinear multi-layer A* with a price per 45-degree bend and per via. Uses numba when installed."""
from __future__ import annotations

import heapq

import numpy as np

try:
    from numba import njit
except ImportError:                       # slower, same result
    def njit(*_a, **_k):
        return lambda f: f

DX = np.array([1, 1, 0, -1, -1, -1, 0, 1])
DY = np.array([0, 1, 1, 1, 0, -1, -1, -1])


@njit(cache=True)
def _astar(free, viaok, src, tgt, box, bend, via, DX, DY):
    nl, ny, nx = free.shape
    g = np.full((nl, ny, nx, 9), np.float32(1e9), np.float32)
    par = np.full((nl, ny, nx, 9), np.int32(-1), np.int32)
    h = [(0.0, 0.0, 0, 0, 0, 0)]
    h.pop()
    for i in range(src.shape[0]):
        l, y, x = src[i]
        g[l, y, x, 8] = 0
        par[l, y, x, 8] = -2
        heapq.heappush(h, (0.0, 0.0, int(l), int(y), int(x), 8))
    while len(h):
        f, gc, l, y, x, d = heapq.heappop(h)
        if gc > g[l, y, x, d] + 1e-3:
            continue
        if tgt[l, y, x]:
            out = [(l, y, x)]
            while True:
                p = par[l, y, x, d]
                if p == -2:
                    break
                pl, pd = int(p // 9), int(p % 9)
                if pl != l:
                    l = pl
                else:
                    y, x = int(y - DY[d]), int(x - DX[d])
                d = pd
                out.append((l, y, x))
            return out[::-1]
        for nd in range(8):
            turn = 0
            if d != 8:
                turn = (nd - d) % 8
                if turn > 1 and turn < 7:      # nothing sharper than 135 degrees
                    continue
            y2, x2 = int(y + DY[nd]), int(x + DX[nd])
            if y2 < 0 or x2 < 0 or y2 >= ny or x2 >= nx or not free[l, y2, x2]:
                continue
            if nd % 2 and (not free[l, y, x2] or not free[l, y2, x]):
                continue
            ng = gc + (1.41421356 if nd % 2 else 1.0) + (bend if turn else 0.0)
            if ng < g[l, y2, x2, nd] - 1e-3:
                g[l, y2, x2, nd] = ng
                par[l, y2, x2, nd] = l * 9 + d
                dx, dy = max(box[0] - x2, x2 - box[2], 0), max(box[1] - y2, y2 - box[3], 0)
                heapq.heappush(h, (ng + max(dx, dy) + 0.41421356 * min(dx, dy), ng, l, y2, x2, nd))
        if viaok[y, x] == 2 or (viaok[y, x] and d != 8):   # 2 = via-in-pad site: allowed as the first step too
            for l2 in range(nl):
                if l2 == l or not free[l2, y, x]:
                    continue
                ng = gc + via
                if ng < g[l2, y, x, 8] - 1e-3:
                    g[l2, y, x, 8] = ng
                    par[l2, y, x, 8] = l * 9 + d
                    dx, dy = max(box[0] - x, x - box[2], 0), max(box[1] - y, y - box[3], 0)
                    heapq.heappush(h, (ng + max(dx, dy) + 0.41421356 * min(dx, dy), ng, l2, y, x, 8))
    return [(0, 0, 0)][:0]


def search(free, viaok, src, tgt, bend: float, via: float):
    """free[l,y,x], viaok[y,x] and tgt[l,y,x] are uint8; src is an (n,3) list of (l,y,x). Costs are in grid cells.
    Returns the node list from a source to a target, or None."""
    idx = np.argwhere(tgt.any(axis=0))
    if not len(idx) or not len(src):
        return None
    (y0, x0), (y1, x1) = idx.min(0), idx.max(0)
    p = _astar(free, viaok, np.asarray(src, np.int64), tgt, np.array([x0, y0, x1, y1], np.int64), float(bend), float(via), DX, DY)
    return [tuple(int(c) for c in n) for n in p] or None


def corners(nodes):
    """Drop the collinear nodes of a single-layer run of (y, x) nodes."""
    if len(nodes) < 3:
        return list(nodes)
    out = [nodes[0]]
    for a, b, c in zip(nodes, nodes[1:], nodes[2:]):
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
            out.append(b)
    return out + [nodes[-1]]
