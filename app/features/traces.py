"""GPS traces: where people have actually walked, skied and ridden, from the public GPS tracks uploaded to OpenStreetMap.

  GET /api/traces/{z}/{x}/{y}.png          256 px tiles, zoom 8-18, this map's region only (Vermont and the edge of NH)
  GET /api/traces/winter/info              whether the winter heat is built, and from how many traces
  GET /api/traces/winter/{z}/{x}/{y}.png   winter heat: December-April traces off plowed roads and outside ski areas
                                           (pipeline/winter_traces.py -> grid/winter_traces.tif), as a heatmap

The tiles come from OpenStreetMap's GPS layer (gps.tile.openstreetmap.org, "lines" style), which colours each trace by its
direction. Here every line gets one colour instead, so it reads as "people go here" next to your own coloured tracks.
Each tile is kept on disk for 30 days (app/fetch.py), so OpenStreetMap's volunteer servers see each tile about once a month.
The traces are not split by sport and are much sparser than Strava's: mappers upload them, not everyone.
"""
from __future__ import annotations

import io
import logging
import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from PIL import Image

from .. import fetch, pictures
from . import winter

log = logging.getLogger("track-map")
router = APIRouter(prefix="/traces")
SOURCE = "https://gps.tile.openstreetmap.org/lines/{z}/{x}/{y}.png"
MIN_ZOOM, MAX_ZOOM = 8, 18
TTL = 30 * 86400
COLOR = (255, 46, 136)          # hot pink: stands out on snow, satellite and topo, and from the activity colours
EMPTY = Response(status_code=204, headers={"Cache-Control": "max-age=86400"})


def recolor(png: bytes) -> bytes:
    """Same lines, one colour. Overlapping traces stay stronger (the source's alpha is kept, lifted a little)."""
    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))[..., 3].astype("f4") / 255
    if not a.any():
        return b""
    out = np.zeros(a.shape + (4,), "u1")
    out[..., :3] = COLOR
    out[..., 3] = (np.sqrt(a) * 235).round()
    buf = io.BytesIO()
    Image.fromarray(out, "RGBA").save(buf, "PNG", optimize=True)
    return buf.getvalue()


@router.get("/{z}/{x}/{y}.png")
def tile(z: int, x: int, y: int):
    if not MIN_ZOOM <= z <= MAX_ZOOM or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404)
    if not winter.touches(winter.lonlat_box(winter.tile_box(z, x, y)), winter.REGION):
        return EMPTY
    try:
        png = recolor(fetch.get(SOURCE.format(z=z, x=x, y=y), TTL, timeout=20))
    except Exception as e:      # OpenStreetMap down and nothing cached yet: an empty tile, try again later
        log.warning("traces %s/%s/%s: %s", z, x, y, e)
        return Response(status_code=204, headers={"Cache-Control": "max-age=300"})
    if not png:
        return EMPTY
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=604800"})


# ---------------------------------------------------------------- winter heat (pipeline/winter_traces.py)
WINTER = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data")) / "grid" / "winter_traces.tif"
HALF = 20037508.342789244
_wl = threading.local()


def _winter():
    """This thread's copy of the file, reopened when it is rebuilt. None until it is built."""
    try:
        stamp = WINTER.stat().st_mtime
    except OSError:
        return None
    old = getattr(_wl, "ds", None)
    if old and old[0] == stamp:
        return old[1]
    import rasterio
    _wl.ds = (stamp, rasterio.open(WINTER))
    return _wl.ds[1]


def heat_lut():
    """256 colours: see-through, then faint blue, cyan, and white where many went."""
    stops = [(0, (40, 90, 230, 0)), (.08, (40, 90, 230, 120)), (.35, (40, 160, 255, 190)), (.7, (120, 230, 255, 230)), (1, (255, 255, 255, 250))]
    v = np.linspace(0, 1, 256)
    lut = np.stack([np.interp(v, [a for a, _ in stops], [c[k] for _, c in stops]) for k in range(4)], 1).round().astype("u1")
    lut[0, 3] = 0
    return lut


LUT = heat_lut()


@lru_cache(2048)
def winter_tile(z: int, x: int, y: int, _stamp: float) -> bytes | None:
    from rasterio.windows import from_bounds
    from scipy.ndimage import gaussian_filter
    ds = _winter()
    size, pad = 2 * HALF / 2 ** z, 16
    w, n = -HALF + x * size, HALF - y * size
    px = size / 256
    win = from_bounds(w - pad * px, n - size - pad * px, w + size + pad * px, n + pad * px, ds.transform)
    a = ds.read(1, window=win, boundless=True, fill_value=0).astype("f4")   # full detail, then the busiest cell per pixel
    k = max(1, round(a.shape[0] / (256 + 2 * pad)))
    a = a[:a.shape[0] // k * k, :a.shape[1] // k * k].reshape(a.shape[0] // k, k, a.shape[1] // k, k).max((1, 3))
    if not a.any():
        return None
    if a.shape[0] != 256 + 2 * pad:   # zoomed in past the 20 m cells: blow them up to the tile
        from PIL import Image as _I
        a = np.asarray(_I.fromarray(a).resize((256 + 2 * pad, 256 + 2 * pad), _I.BILINEAR))
    blur = max(.8, 20 / px * .9)                                  # about one 20 m cell, at least a pixel
    v = gaussian_filter(np.log1p(a), blur)[pad:-pad, pad:-pad] / np.log1p(25)
    i = np.clip(v * 255, 0, 255).astype("u1")
    i[v < .02] = 0
    return pictures.indexed(i, LUT) if i.any() else None


@router.get("/winter/info")
def winter_info():
    ds = _winter()
    return {"ready": ds is not None, **({"traces": int(ds.tags().get("traces", 0)), "built": ds.tags().get("built")} if ds else {})}


@router.get("/winter/{z}/{x}/{y}.png")
def winter_heat(z: int, x: int, y: int, v: str | None = None):
    if not 10 <= z <= 18 or not (0 <= x < 2 ** z and 0 <= y < 2 ** z) or _winter() is None:
        raise HTTPException(404)
    png = winter_tile(z, x, y, WINTER.stat().st_mtime)
    head = {"Cache-Control": "public, max-age=2592000, immutable" if v else "max-age=86400"}
    return Response(png, media_type="image/png", headers=head) if png else Response(status_code=204, headers=head)
