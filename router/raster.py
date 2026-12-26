"""raster.py: what the grid routers share about clearance halos on their rasters.

The routers draw the copper of every net grown by (clearance of its class - raster base), so that other nets keep the larger
clearance. That halo is room, not copper: a track that stops in the halo of its own pad is open. Islands, sources and targets
are therefore taken from net_copper(), which draws the real shapes only."""
import numpy as np
import shapely
from PIL import Image, ImageDraw


def raster_base(base: float, geom: dict, nclr) -> float:
    """Largest base every net satisfies. A base below the lowest net clearance only makes the halos larger than needed."""
    nets = {i["net"] for k in ("pads", "tracks", "vias") for i in geom[k] if i.get("net")}
    return max(base, min((nclr(n) for n in nets), default=base))


def net_copper(items, net: str, layers, window, res: float, x0: float, y0: float):
    """Real copper of one net in a raster window (row slice, column slice).
    Returns (mask[layer, row, column], through[row, column]); through marks copper that joins all layers.
    A pad cell counts only when its centre lies on the pad, so a track that ends in the cell touches the pad on any grid."""
    rows, cols = window
    out = np.zeros((len(layers) + 1, rows.stop - rows.start, cols.stop - cols.start), dtype=bool)
    ox, oy = x0 + cols.start * res, y0 + rows.start * res
    for it in items:
        if it["net"] != net or not it["alive"] or it["g"].is_empty:
            continue
        ls = it["ls"]
        hit = [i for i, l in enumerate(layers) if l in ls or (l.startswith("In") and "In" in ls and len(ls) > 1)]
        if "In" in ls or len(ls & set(layers)) == 2:
            hit.append(len(layers))
        bx0, by0, bx1, by1 = it["g"].bounds
        c0, r0 = max(0, int((bx0 - ox) / res) - 1), max(0, int((by0 - oy) / res) - 1)
        c1, r1 = min(out.shape[2], int((bx1 - ox) / res) + 2), min(out.shape[1], int((by1 - oy) / res) + 2)
        if c1 <= c0 or r1 <= r0:
            continue
        image = Image.new("L", (c1 - c0, r1 - r0), 0)
        for p in getattr(it["g"], "geoms", [it["g"]]):
            ImageDraw.Draw(image).polygon([((x - ox) / res - c0, (y - oy) / res - r0) for x, y in p.exterior.coords], fill=1)
            for hole in p.interiors:
                ImageDraw.Draw(image).polygon([((x - ox) / res - c0, (y - oy) / res - r0) for x, y in hole.coords], fill=0)
        cells = np.array(image, dtype=bool)
        if it["kind"] == "pad":
            r, c = np.nonzero(cells)
            on = shapely.contains_xy(it["g"].buffer(1e-6), ox + (c + c0 + 0.5) * res, oy + (r + r0 + 0.5) * res)
            if on.any():                      # a pad smaller than a cell keeps the cells it touches
                cells[r[~on], c[~on]] = False
        for i in hit:
            out[i, r0:r1, c0:c1] |= cells
    return out[:-1], out[-1]
