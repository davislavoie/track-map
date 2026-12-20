"""Tree types map overlay: the main tree group of every forested 30 m cell, from the Forest Service's TreeMap 2022 (pipeline/tree_species.py).

  GET /api/trees/info               {ready, classes}
  GET /api/trees/{z}/{x}/{y}.png    maple / birch / beech / conifer / mixed, see-through where there are no trees
"""
from __future__ import annotations

import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from .. import pictures

router = APIRouter(prefix="/trees")
GROUPS = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data")) / "trees" / "groups.tif"
HALF = 20037508.342789244
CLASSES = ["maple", "birch", "beech", "conifer", "mixed"]   # groups.tif value = index + 1
LUT = np.zeros((256, 4), "u1")
LUT[1:6] = [(232, 120, 40, 170), (245, 215, 80, 170), (170, 120, 210, 170), (30, 110, 60, 170), (150, 170, 120, 130)]
_tl = threading.local()


def _vrt():
    """This thread's 3857 view of the file, reopened when it is rebuilt. None until it is built."""
    try:
        stamp = GROUPS.stat().st_mtime
    except OSError:
        return None
    old = getattr(_tl, "v", None)
    if old and old[0] == stamp:
        return old[1]
    import rasterio
    from rasterio.vrt import WarpedVRT
    _tl.v = (stamp, WarpedVRT(rasterio.open(GROUPS), crs="EPSG:3857", resampling=rasterio.enums.Resampling.nearest, nodata=0))
    return _tl.v[1]


@lru_cache(2048)
def render(z: int, x: int, y: int, _stamp: float) -> bytes | None:
    from rasterio.errors import WindowError
    from rasterio.windows import Window, from_bounds
    v = _vrt()
    size = 2 * HALF / 2 ** z
    w, n = -HALF + x * size, HALF - y * size
    win = from_bounds(w, n - size, w + size, n, v.transform)
    try:
        full = win.intersection(Window(0, 0, v.width, v.height))
    except WindowError:   # tile entirely off the data
        return None
    a = np.zeros((256, 256), "u1")   # WarpedVRT can't read past its edge: read the part inside and place it in the tile
    sx, sy = 256 / win.width, 256 / win.height
    c0, r0 = round((full.col_off - win.col_off) * sx), round((full.row_off - win.row_off) * sy)
    c1, r1 = round((full.col_off + full.width - win.col_off) * sx), round((full.row_off + full.height - win.row_off) * sy)
    if c1 > c0 and r1 > r0:
        a[r0:r1, c0:c1] = v.read(1, window=full, out_shape=(r1 - r0, c1 - c0))
    return pictures.indexed(a, LUT) if a.any() else None


@router.get("/info")
def info():
    return {"ready": _vrt() is not None, "classes": CLASSES}


@router.get("/{z}/{x}/{y}.png")
def tile(z: int, x: int, y: int):
    if not 8 <= z <= 18 or not (0 <= x < 2 ** z and 0 <= y < 2 ** z) or _vrt() is None:
        raise HTTPException(404)
    png = render(z, x, y, GROUPS.stat().st_mtime)
    head = {"Cache-Control": "max-age=86400"}
    return Response(png, media_type="image/png", headers=head) if png else Response(status_code=204, headers=head)
