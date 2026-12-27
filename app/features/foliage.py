"""Fall foliage: when the leaves usually turn, for every forested 30 m cell. A layer with a date slider.

  GET /api/foliage/info                      {ready, first, last, stages}   days of the year the slider covers
  GET /api/foliage/point?lat=&lon=           {peak, group, elevation_m}     the usual peak day there, 404 where no leaves turn
  GET /api/foliage/{day}/{z}/{x}/{y}.png     the stage each cell is usually in on that day of the year

The dates come from Mount Mansfield, where Vermont's foresters have recorded the peak colour of marked trees since 1991
("Forest Insect and Disease Conditions in Vermont 2023", table 1, long-term averages): day 287 for sugar maple at 1,400 ft and 278 at
2,200 ft; yellow birch 285, 276, and 276 at 2,600 ft; paper birch 269 at 2,600 ft; red maple 282-284 at 1,400 ft. A straight line through
them is 3.6 days earlier per 100 m. The same mountain has one latitude, so for north and south Hopkins' rule of thumb is used: 4 days per
degree, later in the south. Beech was not recorded: taken 5 days after maple. The 95% leaf drop came 16 days after the peak.
An average year; a real one can be a week or two off. Tree groups are TreeMap's (trees.py). Not checked against other mountains yet.
"""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from .. import pictures
from . import terrain, trees

router = APIRouter(prefix="/foliage")
FIRST, LAST = 250, 312                  # 7 Sep - 8 Nov
AT_M, AT_LAT = 427, 44.53               # the 1,400 ft plots in Underhill
PER_100M, PER_DEGREE = -3.6, -4.0
LOWEST = 100                            # nothing here grows much lower than the lake (29 m); keeps the line from running on
PEAK = {"maple": 286.0, "birch": 284.0, "beech": 291.0, "mixed": 286.0}      # at AT_M, AT_LAT. Conifers stay green
STAGES = [("Green", -99, -14, (70, 130, 70, 120)), ("First color", -14, -7, (170, 190, 60, 180)), ("Good color", -7, -3, (240, 185, 40, 200)),
          ("Usual peak", -3, 5, (225, 75, 30, 215)), ("Past peak", 5, 16, (150, 95, 50, 185)), ("Leaves down", 16, 199, (140, 135, 130, 120))]
LUT = np.zeros((256, 4), "u1")
LUT[1:len(STAGES) + 1] = [s[3] for s in STAGES]
_BASE = np.array([np.nan] + [PEAK.get(c, np.nan) for c in trees.CLASSES])


def peak_day(group: np.ndarray, elev: np.ndarray, lat) -> np.ndarray:
    """Usual day of the year with the most colour; group = groups.tif value. NaN where nothing turns."""
    return _BASE[group] + (np.maximum(elev, LOWEST) - AT_M) / 100 * PER_100M + (lat - AT_LAT) * PER_DEGREE


@lru_cache(512)
def _peaks(z: int, x: int, y: int, _stamp: float) -> np.ndarray | None:
    g = trees.cells(z, x, y)
    if g is None:
        return None
    size = 2 * trees.HALF / 2 ** z
    w, n = -trees.HALF + x * size, trees.HALF - y * size
    ds = terrain._ds("dem")
    from rasterio.enums import Resampling
    from rasterio.windows import from_bounds
    # one height per 2 x 2 pixels is plenty: 100 m of height is 4 days
    e = ds.read(1, window=from_bounds(w, n - size, w + size, n, ds.transform), out_shape=(128, 128), boundless=True, fill_value=ds.nodata, resampling=Resampling.average).astype("f4")
    e[e == ds.nodata] = np.nan
    lat = np.degrees(np.arctan(np.sinh((n - (np.arange(256) + .5) / 256 * size) / 6378137)))[:, None]
    return peak_day(np.minimum(g, len(_BASE) - 1), np.repeat(np.repeat(e, 2, 0), 2, 1), lat).astype("f4")


def stage(diff: np.ndarray) -> np.ndarray:
    """Days since the usual peak -> index in STAGES + 1, 0 where NaN."""
    out = np.zeros(np.shape(diff), "u1")
    for i, (_, a, b, _c) in enumerate(STAGES):
        out[(diff >= a) & (diff < b)] = i + 1
    return out


def _ready() -> float | None:
    try:
        return trees.GROUPS.stat().st_mtime if (trees.GROUPS.parents[1] / "grid/dem.tif").exists() else None
    except OSError:
        return None


@router.get("/info")
def info():
    return {"ready": _ready() is not None, "first": FIRST, "last": LAST, "stages": [[n, "rgb(%d,%d,%d)" % c[:3]] for n, _, _, c in STAGES]}


@router.get("/point")
def point(lat: float, lon: float):
    m = trees.point_mix(lat, lon)
    elev = float(terrain.sample("dem", lat, lon)["dem"][0]) if m else math.nan
    if not m or m["main"] not in PEAK or math.isnan(elev):
        raise HTTPException(404, "no trees that turn here")
    p = float(peak_day(np.array(trees.CLASSES.index(m["main"]) + 1), np.array(elev), lat))
    return {"peak": round(p), "group": m["main"], "elevation_m": round(elev)}


@router.get("/{day}/{z}/{x}/{y}.png")
def tile(day: int, z: int, x: int, y: int):
    stamp = _ready()
    if not FIRST <= day <= LAST or not 8 <= z <= 14 or not (0 <= x < 2 ** z and 0 <= y < 2 ** z) or stamp is None:
        raise HTTPException(404)
    p, head = _peaks(z, x, y, stamp), {"Cache-Control": "max-age=86400"}
    a = None if p is None else stage(day - p)
    return Response(pictures.indexed(a, LUT), media_type="image/png", headers=head) if a is not None and a.any() else Response(status_code=204, headers=head)
