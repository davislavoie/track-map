"""Tree types map overlay: the main tree group of every forested 30 m cell, from the Forest Service's TreeMap 2022 (pipeline/tree_species.py).

  GET /api/trees/info               {ready, classes}
  GET /api/trees/point?lat=&lon=    {top: [[name, share, group], ...], groups: {group: share}, main} for the 30 m cell there, 404 off the map
  GET /api/trees/{z}/{x}/{y}.png    maple / birch / beech / conifer / mixed, see-through where there are no trees
"""
from __future__ import annotations

import json
import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from .. import pictures

router = APIRouter(prefix="/trees")
TREES = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data")) / "trees"
GROUPS, PLOTS = TREES / "groups.tif", TREES / "plots.tif"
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


def cells(z: int, x: int, y: int) -> np.ndarray | None:
    """The tile's 256 x 256 cells as groups.tif values (index in CLASSES + 1, 0 = no trees), or None off the data."""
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
    return a if a.any() else None


@lru_cache(2048)
def render(z: int, x: int, y: int, _stamp: float) -> bytes | None:
    a = cells(z, x, y)
    return None if a is None else pictures.indexed(a, LUT)


@router.get("/info")
def info():
    return {"ready": _vrt() is not None, "classes": CLASSES}


@lru_cache(2)
def _plots(_stamp: float):
    """plots.json (names, groups, plot species shares) and an open plots.tif with a lon/lat -> its CRS transformer."""
    import rasterio
    from pyproj import Transformer
    d = json.loads((TREES / "plots.json").read_text())
    ds = rasterio.open(PLOTS)
    return d, ds, Transformer.from_crs("EPSG:4326", ds.crs, always_xy=True)


def point_mix(lat: float, lon: float) -> dict | None:
    """The species mix of the plot matched to the 30 m cell at lat/lon, or None where there are no trees or no data."""
    try:
        d, ds, to = _plots(PLOTS.stat().st_mtime)
    except OSError:
        return None
    x, y = to.transform(lon, lat)
    r, c = ds.index(x, y)
    if not (0 <= r < ds.height and 0 <= c < ds.width):
        return None
    from rasterio.windows import Window
    with _lock:   # one rasterio dataset shared by the threads
        pid = int(ds.read(1, window=Window(c, r, 1, 1))[0, 0])
    p = d["plots"].get(str(pid)) if pid > 0 else None
    if not p:
        return None
    share = {int(k): v for k, v in p["share"].items()}
    group_of = {sp: g for g, codes in d["groups"].items() for sp in codes}
    top = [[d["names"].get(str(sp), f"species {sp}"), round(v, 2), group_of.get(sp, "mixed")]
           for sp, v in sorted(share.items(), key=lambda kv: -kv[1])[:5] if v >= .05]
    groups = {g: round(sum(share.get(sp, 0) for sp in codes), 2) for g, codes in d["groups"].items()}
    k, v = max(groups.items(), key=lambda kv: kv[1])
    return {"top": top, "groups": groups, "main": k if v >= 1 / 3 else "mixed"}


_lock = threading.Lock()


@router.get("/point")
def point(lat: float, lon: float):
    m = point_mix(lat, lon)
    if m is None:
        raise HTTPException(404, "no tree data here")
    return m


@router.get("/{z}/{x}/{y}.png")
def tile(z: int, x: int, y: int):
    if not 8 <= z <= 18 or not (0 <= x < 2 ** z and 0 <= y < 2 ** z) or _vrt() is None:
        raise HTTPException(404)
    png = render(z, x, y, GROUPS.stat().st_mtime)
    head = {"Cache-Control": "max-age=86400"}
    return Response(png, media_type="image/png", headers=head) if png else Response(status_code=204, headers=head)
