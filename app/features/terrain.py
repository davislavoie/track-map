"""Terrain: slope, aspect, cast shadows, sun hours and wind shelter from a 10 m bare-earth elevation model.

  GET /api/terrain/info                       what is built, attribution
  GET /api/terrain/{slope|aspect}/{z}/{x}/{y}.png
  GET /api/terrain/sun/{date}/{z}/{x}/{y}     bit planes: is this pixel in the sun, every 10 minutes of the day
  GET /api/terrain/sun/{date}?lat&lon         that day's time steps, sunrise and sunset
  GET /api/terrain/point?lat&lon&date         everything about one spot
  GET /api/terrain/horizon?lat&lon            skyline around one spot, bare and with trees
  GET /api/terrain/view/{az}/{z}/{x}/{y}.png  how low the skyline is toward compass az, trees included: sunrise and sunset spots
  GET /api/terrain/viewpoints?az&w&s&e&n      the best of those spots in a box

Data comes from pipeline/terrain.py. Other features can import:

  sample(layers, lats, lons)                  {layer: values} at points
  sample_line(layers, coords, step)           the same along a [[lon, lat], ...] line, with true distance in metres
  read_window(layer, bounds)                  a grid/*.tif window as an array (NaN = no data) and its affine transform
  sun_hours(bounds, day)                      hours of direct sun per 10 m pixel
  solar_energy(bounds, start, end)            mean clear-sky direct beam on the slope, kWh/m2 per day
  sun_position(when, lat, lon)                altitude and azimuth

bounds are EPSG:3857 (west, south, east, north). All of it is bare ground: trees are not included, and in a forest
they shade far more than the terrain does.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import math
import logging
import os
import shutil
import threading
import time
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import rasterio
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.windows import Window

from .. import pictures

log = logging.getLogger("track-map")
router = APIRouter()
GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
TILES = Path(os.getenv("CACHE_DIR", "./cache")) / "terrain"
TZ = ZoneInfo("America/New_York")
R = 6378137.0
ORIGIN = math.pi * R
ATTRIBUTION = "Elevation: USGS 3DEP (public domain); Canada: NRCan MRDEM (OGL-Canada)"

# ---------------------------------------------------------------- horizon encoding (shared with the pipeline)
AZ0, AZ_STEP, AZ_N = 50.0, 4.0, 66            # sun azimuths seen at 43-46 N: 50 to 310 degrees
H_MIN, H_RES = -3.0, 0.25                     # uint8 horizon angle: H_MIN + v * H_RES, up to 60.75
WINDS = (0, 45, 90, 135, 180, 225, 270, 315)  # sx_<deg>.tif: wind FROM this direction
STEP = 10                                     # minutes between sun samples


# ---------------------------------------------------------------- sun
def sun_position(when, lat, lon):
    """(altitude, azimuth) in degrees; altitude includes standard refraction. when: aware datetime or unix seconds
    (arrays welcome). NOAA / Meeus low-precision formulas, good to about 0.01 degrees."""
    ts = when.timestamp() if isinstance(when, datetime) else np.asarray(when, dtype=float)
    jd = ts / 86400 + 2440587.5
    t = (jd + 69 / 86400 - 2451545) / 36525   # 69 s: clock time to dynamical time
    rad = np.radians
    l0 = 280.46646 + t * (36000.76983 + t * 0.0003032)
    m = rad(357.52911 + t * (35999.05029 - 0.0001537 * t))
    c = (np.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t)) + np.sin(2 * m) * (0.019993 - 0.000101 * t) + np.sin(3 * m) * 0.000289)
    om = rad(125.04 - 1934.136 * t)
    lam = rad(l0 + c - 0.00569 - 0.00478 * np.sin(om))
    eps = rad(23.4392911 - 0.0130042 * t + 0.00256 * np.cos(om))
    dec = np.arcsin(np.sin(eps) * np.sin(lam))
    ra = np.arctan2(np.cos(eps) * np.sin(lam), np.cos(lam))
    d = jd - 2451545
    gmst = 280.46061837 + 360.98564736629 * d + 0.000387933 * (d / 36525) ** 2
    ha = rad(gmst + lon) - ra
    phi = rad(lat)
    alt = np.degrees(np.arcsin(np.sin(phi) * np.sin(dec) + np.cos(phi) * np.cos(dec) * np.cos(ha)))
    az = np.degrees(np.arctan2(np.sin(ha), np.cos(ha) * np.sin(phi) - np.tan(dec) * np.cos(phi))) + 180
    refr = np.where(alt > -1, 1.02 / np.tan(rad(np.maximum(alt, -1) + 10.3 / (np.maximum(alt, -1) + 5.11))) / 60, 0)
    return alt + refr, az % 360


def day_steps(day: date, lat: float, lon: float):
    """Every STEP minutes while the centre of the sun is above a flat horizon: unix times, altitudes, azimuths.
    Steps are on round local clock times. The half width of a step at either end is missed at most."""
    t0 = datetime(day.year, day.month, day.day, tzinfo=TZ).timestamp()
    ts = t0 + np.arange(0, 24 * 60, STEP) * 60.0
    alt, az = sun_position(ts, lat, lon)
    up = alt > 0
    return ts[up], alt[up], az[up]


def sunrise_sunset(day: date, lat: float, lon: float):
    """Upper edge of the sun on a flat horizon, as published in almanacs. Unix seconds."""
    t0 = datetime(day.year, day.month, day.day, tzinfo=TZ).timestamp()
    ts = t0 + np.arange(0, 86400, 30)
    up = np.flatnonzero(sun_position(ts, lat, lon)[0] > -0.2667)   # refraction is already in the altitude
    return float(ts[up[0]]), float(ts[up[-1]])


# ---------------------------------------------------------------- rasters
_local = threading.local()  # rasterio datasets must not be shared between threads
_open_guard = threading.Lock()


def _path(layer: str) -> Path:
    return GEO / ("terrain" if layer == "horizon" else "grid") / f"{layer}.tif"


def _ds(layer: str):
    cache = _local.__dict__.setdefault("ds", {})
    p = _path(layer)
    try:
        stamp = p.stat().st_mtime
    except OSError:
        raise FileNotFoundError(f"{p.name} is not built yet (run pipeline/terrain.py)")
    old = cache.get(layer)
    if old and old[0] == stamp:
        return old[1]
    if old:
        old[1].close()
    with _open_guard:
        ds = rasterio.open(p)
    cache[layer] = (stamp, ds)
    return ds


@lru_cache(1)
def _to_merc():
    return Transformer.from_crs(4326, 3857, always_xy=True)


def merc(lon, lat):
    return _to_merc().transform(lon, lat)


def lonlat(x, y):
    return math.degrees(x / R), math.degrees(math.atan(math.sinh(y / R)))


def cos_lat(y):
    """True ground metres per EPSG:3857 metre."""
    return 1 / np.cosh(np.asarray(y) / R)


def _read(layer, bounds, shape=None, resampling=Resampling.nearest, bands=1):
    """Boundless read; missing = the file's nodata value."""
    ds = _ds(layer)
    w, s, e, n = bounds
    win = Window((w - ds.transform.c) / ds.res[0], (ds.transform.f - n) / ds.res[1], (e - w) / ds.res[0], (n - s) / ds.res[1])
    if shape is None:
        shape = (max(1, round(win.height)), max(1, round(win.width)))
    if win.col_off >= 0 and win.row_off >= 0 and win.col_off + win.width <= ds.width and win.row_off + win.height <= ds.height:
        return ds.read(bands, window=win, out_shape=shape if bands == 1 else (ds.count, *shape), resampling=resampling)
    # GDAL's boundless reads ignore overviews, so read the part inside and paste it
    H, W = shape
    out = np.full(shape if bands == 1 else (ds.count, H, W), ds.nodata if ds.nodata is not None else 0, dtype=ds.dtypes[0])
    sx, sy = win.width / W, win.height / H
    c0, c1 = max(0, math.ceil(-win.col_off / sx)), min(W, math.floor((ds.width - win.col_off) / sx))
    r0, r1 = max(0, math.ceil(-win.row_off / sy)), min(H, math.floor((ds.height - win.row_off) / sy))
    if c1 > c0 and r1 > r0:
        sub = Window(win.col_off + c0 * sx, win.row_off + r0 * sy, (c1 - c0) * sx, (r1 - r0) * sy)
        inner = (r1 - r0, c1 - c0)
        out[..., r0:r1, c0:c1] = ds.read(bands, window=sub, out_shape=inner if bands == 1 else (ds.count, *inner), resampling=resampling)
    return out


def read_window(layer: str, bounds):
    """(array, transform) of a grid/*.tif over bounds snapped outward to whole pixels. NaN where there is no data."""
    ds = _ds(layer)
    a, c, f = ds.res[0], ds.transform.c, ds.transform.f
    w, n = c + math.floor((bounds[0] - c) / a) * a, f - math.floor((f - bounds[3]) / a) * a
    e, s = c + math.ceil((bounds[2] - c) / a) * a, f - math.ceil((f - bounds[1]) / a) * a
    z = _read(layer, (w, s, e, n)).astype("float32")
    if ds.nodata is not None:
        z[z == ds.nodata] = np.nan
    return z, rasterio.Affine(a, 0, w, 0, -a, n)


def sample(layers, lats, lons, bilinear=("dem", "slope")) -> dict[str, np.ndarray]:
    """Values of grid layers at points, NaN where there is no data. Reads by block, so clustered points are quick."""
    if isinstance(layers, str):
        layers = [layers]
    x, y = (np.atleast_1d(v) for v in merc(np.atleast_1d(lons), np.atleast_1d(lats)))
    out = {}
    for layer in layers:
        ds = _ds(layer)
        vals = np.full(len(x), np.nan)
        col, row = (x - ds.transform.c) / ds.res[0], (ds.transform.f - y) / ds.res[1]
        inside = (col >= 0) & (col < ds.width) & (row >= 0) & (row < ds.height)
        key = (row // 512).astype(int) * 100000 + (col // 512).astype(int)
        for k in np.unique(key[inside]):
            i = np.flatnonzero(inside & (key == k))
            r0, c0 = max(0, int(row[i].min()) - 1), max(0, int(col[i].min()) - 1)
            r1, c1 = min(ds.height, int(row[i].max()) + 3), min(ds.width, int(col[i].max()) + 3)
            z = ds.read(1, window=Window(c0, r0, c1 - c0, r1 - r0)).astype(float)
            if ds.nodata is not None:
                z[z == ds.nodata] = np.nan
            if layer in bilinear:
                fr, fc = np.clip(row[i] - .5 - r0, 0, z.shape[0] - 1), np.clip(col[i] - .5 - c0, 0, z.shape[1] - 1)
                a, b = fr.astype(int), fc.astype(int)
                a1, b1 = np.minimum(a + 1, z.shape[0] - 1), np.minimum(b + 1, z.shape[1] - 1)
                u, v = fr - a, fc - b
                vals[i] = (z[a, b] * (1 - v) + z[a, b1] * v) * (1 - u) + (z[a1, b] * (1 - v) + z[a1, b1] * v) * u
            else:
                vals[i] = z[row[i].astype(int) - r0, col[i].astype(int) - c0]
        out[layer] = vals
    return out


def sample_line(layers, coords, step: float = 10):
    """Sample every `step` true metres along [[lon, lat], ...]. Adds 'dist' (m along the ground), 'lat' and 'lon'."""
    lon, lat = np.asarray(coords, dtype=float)[:, :2].T
    x, y = merc(lon, lat)
    d = np.hypot(np.diff(x), np.diff(y)) * cos_lat((y[1:] + y[:-1]) / 2)
    cum = np.r_[0, np.cumsum(d)]
    at = np.linspace(0, cum[-1], max(2, round(cum[-1] / step) + 1))
    la, lo = np.interp(at, cum, lat), np.interp(at, cum, lon)
    return {"dist": at, "lat": la, "lon": lo, **sample(layers, la, lo)}


# ---------------------------------------------------------------- sun on the ground
def _sun_masks(bounds, shape, ts, alt, az):
    """For each time step, a bool array: direct sun on bare ground. Also returns cos(incidence) as a function."""
    need = np.unique(np.clip(np.floor((az - AZ0) / AZ_STEP).astype(int)[:, None] + [0, 1], 0, AZ_N - 1))
    hz = _horizon(bounds, shape, need)
    z_bounds = bounds
    slope = _read("slope", z_bounds, shape).astype("float32")
    asp = _read("aspect", z_bounds, shape).astype("float32")
    nod = slope < 0
    slope, asp = np.radians(np.where(nod, 0, slope)), np.radians(np.where(asp < 0, 0, asp))
    cs, ss_cos, ss_sin = np.cos(slope), np.sin(slope) * np.cos(asp), np.sin(slope) * np.sin(asp)
    where = {int(b): i for i, b in enumerate(need)}

    def at(i):
        f = min(max((az[i] - AZ0) / AZ_STEP, 0), AZ_N - 1.001)
        b, u = int(f), f - int(f)
        h = hz[where[b]] * (1 - u) + hz[where[b + 1]] * u
        a, z = math.radians(alt[i]), math.radians(az[i])
        cosi = math.sin(a) * cs + math.cos(a) * (math.cos(z) * ss_cos + math.sin(z) * ss_sin)
        return (h < alt[i]) & (cosi > 0) & ~nod, cosi
    return at


def _sun_at(x, y, alt, az):
    """The same for one spot and all time steps at once: bool per step."""
    b = (x - 5, y - 5, x + 5, y + 5)
    f = np.clip((az - AZ0) / AZ_STEP, 0, AZ_N - 1.001)
    i, u = f.astype(int), f - f.astype(int)
    hz = _horizon(b, (1, 1), np.arange(AZ_N))[:, 0, 0]
    slope, asp = float(_read("slope", b, (1, 1))[0, 0]), float(_read("aspect", b, (1, 1))[0, 0])
    if slope < 0:
        return np.zeros(len(alt), bool)
    s, d, a, z = math.radians(slope), math.radians(max(asp, 0)), np.radians(alt), np.radians(az)
    return (hz[i] * (1 - u) + hz[i + 1] * u < alt) & (np.sin(a) * math.cos(s) + np.cos(a) * np.cos(z - d) * math.sin(s) > 0)


def _horizon(bounds, shape, bands):
    """Horizon angles in degrees, float32 [band, row, col], smoothly resampled."""
    ds = _ds("horizon")
    a = ds.res[0]
    px = (bounds[2] - bounds[0]) / shape[1]
    # take whole source pixels around the window (at a matching overview), then interpolate ourselves
    f = max(1, 2 ** math.floor(math.log2(max(px / a, 1))))
    res = a * f
    c, t = ds.transform.c, ds.transform.f
    w, e = math.floor((bounds[0] - c) / res) - 1, math.ceil((bounds[2] - c) / res) + 1
    n, s = math.floor((t - bounds[3]) / res) - 1, math.ceil((t - bounds[1]) / res) + 1
    src = _read("horizon", (c + w * res, t - s * res, c + e * res, t - n * res), (s - n, e - w), bands=None)[bands].astype("float32")
    rows = np.clip((t - bounds[3] + (np.arange(shape[0]) + .5) * (bounds[3] - bounds[1]) / shape[0]) / res - n - .5, 0, s - n - 1.001)
    cols = np.clip((bounds[0] - c + (np.arange(shape[1]) + .5) * px) / res - w - .5, 0, e - w - 1.001)
    i, j = rows.astype(int), cols.astype(int)
    u, v = (rows - i).astype("float32")[None, :, None], (cols - j).astype("float32")[None, None, :]
    top = src[:, i] * (1 - u) + src[:, i + 1] * u
    return (top[:, :, j] * (1 - v) + top[:, :, j + 1] * v) * H_RES + H_MIN


def _shape(bounds):
    return round((bounds[3] - bounds[1]) / 10), round((bounds[2] - bounds[0]) / 10)


def _centre(bounds):
    lon, lat = lonlat((bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2)
    return lat, lon


def sun_hours(bounds, day: date, shape=None) -> np.ndarray:
    """Hours of direct sun on bare ground per 10 m pixel. Keep bounds under ~30 km: one sun position is used for all of it."""
    steps = day_steps(day, *_centre(bounds))

    def piece(b, shp):
        at = _sun_masks(b, shp, *steps)
        n = np.zeros(shp, "float32")
        for i in range(len(steps[0])):
            n += at(i)[0]
        return n * STEP / 60
    return _pieces(bounds, shape, piece)


def _pieces(bounds, shape, fn, n=256):
    """Run fn(bounds, shape) on small pieces, which stay in the CPU cache and keep memory flat."""
    shape = shape or _shape(bounds)
    out = np.empty(shape, "float32")
    w, t = bounds[0], bounds[3]
    px, py = (bounds[2] - w) / shape[1], (t - bounds[1]) / shape[0]
    for r in range(0, shape[0], n):
        for c in range(0, shape[1], n):
            h, k = min(n, shape[0] - r), min(n, shape[1] - c)
            out[r:r + h, c:c + k] = fn((w + c * px, t - (r + h) * py, w + (c + k) * px, t - r * py), (h, k))
    return out


def beam(alt):
    """Clear-sky direct beam facing the sun, kW/m2 (Meinel & Meinel with Kasten-Young air mass)."""
    alt = np.maximum(np.asarray(alt, float), 0.01)
    am = 1 / (np.sin(np.radians(alt)) + 0.50572 * (alt + 6.07995) ** -1.6364)
    return 1.353 * 0.7 ** (am ** 0.678)


def solar_energy(bounds, start: date, end: date, shape=None, samples=6, every=2) -> np.ndarray:
    """Mean clear-sky direct beam on the sloping ground, kWh/m2 per day, over start..end (inclusive), from `samples`
    evenly spaced days and every `every`-th time step. No clouds, no diffuse light, no trees: for comparing slopes."""
    span = (end - start).days
    days = sorted({start + timedelta(days=round((k + .5) * span / samples)) for k in range(samples)})
    ts, alt, az = (np.concatenate(v) for v in zip(*([x[::every] for x in day_steps(d, *_centre(bounds))] for d in days)))
    power = beam(alt)

    def piece(b, shp):
        at = _sun_masks(b, shp, ts, alt, az)
        out = np.zeros(shp, "float32")
        for i in range(len(ts)):
            lit, cosi = at(i)
            out += np.where(lit, cosi, 0) * np.float32(power[i])
        return out * np.float32(STEP * every / 60 / len(days))
    return _pieces(bounds, shape, piece)


# ---------------------------------------------------------------- tiles
SLOPE_CLASSES = [(20, "#f7e463"), (25, "#f5b335"), (30, "#ee6c2a"), (35, "#d7263d"), (40, "#8e2a8b"), (45, "#2b2b6b")]
ASPECTS = ["#3b6fd4", "#39b6c8", "#3fae6a", "#b5c934", "#f0b429", "#e8662f", "#c23b6e", "#7d4fc0"]  # N, NE, ... NW
ALPHA = 165


def _lut(colors):
    """Row 0 is see-through, then one row per class."""
    return np.array([[0, 0, 0, 0]] + [[int(c[i:i + 2], 16) for i in (1, 3, 5)] + [ALPHA] for c in colors], dtype="u1")


SLOPE_LUT, ASPECT_LUT = _lut([c for _, c in SLOPE_CLASSES]), _lut(ASPECTS)


def slope_class(deg):
    deg = np.asarray(deg)
    out = np.zeros(deg.shape, "u1")
    for c, _ in SLOPE_CLASSES:      # quicker than np.digitize
        out += deg >= c
    return out


def tile_bounds(z, x, y):
    s = 2 * ORIGIN / 2 ** z
    return x * s - ORIGIN, ORIGIN - (y + 1) * s, (x + 1) * s - ORIGIN, ORIGIN - y * s


def _check(z, x, y):
    if not (8 <= z <= 16 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404, "No such tile")


def _overlaps(b):
    g = _ds("slope").bounds
    return b[0] < g.right and b[2] > g.left and b[1] < g.top and b[3] > g.bottom


def _save(p: Path, data: bytes):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(p)


STYLE = "b"     # bump when the same data should give different tiles


def _stamp():  # rebuilt rasters get a new tile cache and new URLs
    return STYLE + str(max(int(_path(x).stat().st_mtime) for x in ("slope", "aspect", "horizon", "dem", "canopy_height", "forest_type") if _path(x).exists()))


def _average(cls, table, k):
    """Mean colour of every k x k classes. Each class weighs 1 and see-through ones 0, so colours don't darken at their edges.
    The three colours and the count are added up together, 16 bits each in one 64-bit number."""
    t = table.astype("u8")
    packed = (t[:, 0] | t[:, 1] << np.uint64(16) | t[:, 2] << np.uint64(32) | (t[:, 3] > 0).astype("u8") << np.uint64(48))[cls]
    n = cls.shape[0] // k
    total = packed.reshape(n, k, -1).sum(1).reshape(n, n, k).sum(2)
    parts = total.astype("<u8").view("<u2").reshape(n, n, 4)
    count = np.maximum(parts[..., 3:], 1)
    out = ((parts + count // 2) // count).astype("u1")
    out[..., 3] = (parts[..., 3] * np.float32(ALPHA / k ** 2) + .5).astype("u1")
    return out


def _colour_tile(kind, z, x, y):
    """Classes are coloured at full detail and the colours averaged, so zooming out doesn't flatten steep ground."""
    b = tile_bounds(z, x, y)
    k = 4 if z <= 12 else 2 if z == 13 else 1
    n = 256 * k
    slope = _read("slope", b, (n, n), Resampling.bilinear if z >= 14 else Resampling.nearest)    # at or above native resolution: smooth edges
    if kind == "slope":
        cls, table = slope_class(slope), SLOPE_LUT
    else:
        asp = _read("aspect", b, (n, n))
        cls, table = (((np.maximum(asp, 0) + 22.5) * np.float32(1 / 45)).astype("u1") & 7) + np.uint8(1), ASPECT_LUT
        cls[(slope < 10) | (asp < 0)] = 0
    return pictures.indexed(cls, table) if k == 1 else pictures.quantised(_average(cls, table, k))


def _keep(v):
    """The page puts the version of the data in the URL, so those answers never change."""
    return "public, max-age=2592000, immutable" if v else "public, max-age=604800"


def _missing(e):
    return HTTPException(503, str(e))


@router.get("/terrain/info")
def info():
    built = {n: _path(n).exists() for n in ["dem", "slope", "aspect", "horizon"]}
    g = json.loads((GEO / "grid" / "grid.json").read_text()) if (GEO / "grid" / "grid.json").exists() else None
    b = [round(v, 4) for v in (*lonlat(*g["bounds"][:2]), *lonlat(*g["bounds"][2:]))] if g else None
    return {"ready": all(built.values()), "built": built, "bounds": b, "version": _stamp() if built["slope"] else None,
            "attribution": ATTRIBUTION, "step_minutes": STEP, "slope_classes": SLOPE_CLASSES, "aspect_colors": ASPECTS}


@router.get("/terrain/{kind}/{z}/{x}/{y}.png")
def colour_tile(kind: str, z: int, x: int, y: int, v: str | None = None):
    if kind not in ("slope", "aspect"):
        raise HTTPException(404, "No such layer")
    _check(z, x, y)
    head = {"Cache-Control": _keep(v)}
    try:
        p = TILES / _stamp() / kind / f"{z}-{x}-{y}.png"
        if p.exists():
            return Response(p.read_bytes(), media_type="image/png", headers=head)
        if not _overlaps(tile_bounds(z, x, y)):
            return Response(status_code=204, headers=head)
        data = _colour_tile(kind, z, x, y)
    except (FileNotFoundError, ValueError) as e:
        raise _missing(e)
    _save(p, data)
    return Response(data, media_type="image/png", headers=head)


# ---------------------------------------------------------------- where you can see the sun or moon rise and set
EYE = 1.7                                    # metres above the ground
# Leaf-on, Vermont's leaf-off lidar heights are too low for hardwoods. Against NASA CMS 1 m leaf-on canopy height (zenodo 17049009, lidar
# 2013-17 with leaf-on imagery), Lamoille county, same 10 m cells, tallest return: fitted around Mansfield (720k cells: hardwoods 14.0 -> 17.6 m,
# mixed 13.0 -> 13.9, softwoods equal), checked on the rest of the county (1.9M cells, medians off from NASA after scaling: hardwood -0.7 m,
# mixed -0.9 m with 1.07, softwood -0.5 m). NH and NY heights already come from leaf-on imagery (Meta/WRI): only lidar cells (openness_src = 1).
SUMMER_HEIGHT = {1: 1.25, 2: 1.10}            # forest_type: factor
SEE_THROUGH_M = 100                           # leaf-off: you see through this much bare hardwood; further out the branches add up to a wall
LEDGE_M, LEDGE_DROP = 30, 6.0                 # ground this much lower within this far ahead: an edge you can step to, so your own trees don't block
TREE_FAR = 1500                              # true metres; beyond that a 25 m tree is under a degree, and the horizon model has the terrain
WALK_COST = 0.25                              # degrees of skyline a km of walk is worth when ranking viewpoints
VIEW_CLASSES = [(0.5, "#c2185b"), (1.5, "#ef5a28"), (3, "#f79c33"), (5, "#f8d64e")]   # skyline at or below this many degrees
VIEW_LUT = _lut([c for _, c in VIEW_CLASSES])


def _surface(bounds, n, leaf_on: bool = True):
    """Ground and tree tops around bounds, in cells of at least the 10 m grid and at most n across, padded by TREE_FAR.
    (surf, eye, pad, true metres per cell, no-data-or-water mask over bounds, bare ground with the same padding, near) where near is
    the surface for the first SEE_THROUGH_M: leaf-off, hardwood stands are bare ground there; leaf-on it is surf."""
    a = _ds("dem").res[0]
    m = max(a, max(bounds[2] - bounds[0], bounds[3] - bounds[1]) / n)      # EPSG:3857 metres per cell
    rows, cols = max(1, round((bounds[3] - bounds[1]) / m)), max(1, round((bounds[2] - bounds[0]) / m))
    res = m * float(cos_lat((bounds[1] + bounds[3]) / 2))
    pad = math.ceil(TREE_FAR / res)
    ib = (bounds[0], bounds[3] - rows * m, bounds[0] + cols * m, bounds[3])
    wide = (ib[0] - pad * m, ib[1] - pad * m, ib[2] + pad * m, ib[3] + pad * m)
    shape, inner = (rows + 2 * pad, cols + 2 * pad), (slice(pad, pad + rows), slice(pad, pad + cols))
    how = Resampling.average if m > 1.5 * a else Resampling.nearest
    dem = _read("dem", wide, shape, how).astype("float32")
    tree = _read("canopy_height", wide, shape, how).astype("float32")
    bad = dem < -1000
    kind = _read("forest_type", wide, shape)
    tree = np.where(tree > 250, 0, tree)
    if leaf_on:   # hardwoods in leaf are taller than the leaf-off lidar saw them (see SUMMER_HEIGHT)
        lidar = _read("openness_src", wide, shape) == 1
        for k, f in SUMMER_HEIGHT.items():
            tree = np.where(lidar & (kind == k), tree * f, tree)
    surf = np.where(bad, -9999, dem + tree)       # no data never blocks the view
    near = surf if leaf_on else np.where(bad, -9999, np.where(kind == 1, dem, surf))   # 1 = hardwood; mixed and softwood block all year
    return surf, dem[inner] + EYE, pad, res, bad[inner] | (kind[inner] == 7), np.where(bad, np.nan, dem), near


def _drop_ahead(ground, eye, pad, az, res):
    """How far the ground falls within LEDGE_M toward compass az, from every cell of eye. Metres (0 or more)."""
    h, w = eye.shape
    east, south = math.sin(math.radians(az)), -math.cos(math.radians(az))
    low = np.full(eye.shape, np.inf, "float32")
    for k in range(1, max(1, round(LEDGE_M / res)) + 1):
        dr, dc = round(south * k), round(east * k)
        np.fmin(low, ground[pad + dr:pad + dr + h, pad + dc:pad + dc + w], out=low)
    return np.maximum(np.nan_to_num(eye - EYE - low, nan=0, posinf=0), 0)


def _trees(surf, eye, pad, az, res, ground=None, near=None):
    """Steepest angle up to the ground and tree tops toward compass az, within TREE_FAR, from every cell of eye. Degrees.
    With ground: your own cell's trees don't count at an edge (the ground drops LEDGE_DROP within LEDGE_M ahead), because you step to the
    lip and look out over the trees below; trees further out that rise into the line of sight still do.
    With near: that surface is used for your own cell and the first SEE_THROUGH_M (leaf-off: bare hardwoods you see through)."""
    h, w = eye.shape
    near = surf if near is None else near
    out = np.degrees(np.arctan2(near[pad:pad + h, pad:pad + w] - eye, res / 2)).astype("float32")   # your own cell: standing in the trees
    if ground is not None:
        out[_drop_ahead(ground, eye, pad, az, res) >= LEDGE_DROP] = -90
    east, south = math.sin(math.radians(az)) / res, -math.cos(math.radians(az)) / res
    seen = {(0, 0)}
    for d in np.r_[np.arange(1, 41), np.geomspace(40, pad, 24)] * res:   # every cell for the first 40, so a line of trees is not skipped
        dr, dc = round(south * d), round(east * d)
        if (dr, dc) in seen or max(abs(dr), abs(dc)) > pad:
            continue
        seen.add((dr, dc))
        dist = math.hypot(dr, dc) * res
        rise = (near if dist <= SEE_THROUGH_M else surf)[pad + dr:pad + dr + h, pad + dc:pad + dc + w] - eye
        np.maximum(out, np.degrees(np.arctan2(rise, dist)), out=out)
    return out


def _terrain_skyline(bounds, shape, az):
    f = min(max((az - AZ0) / AZ_STEP, 0), AZ_N - 1.001)   # the model stops at 50 and 310 degrees: past that, the edge is used
    b, u = int(f), f - int(f)
    hz = _horizon(bounds, shape, [b, b + 1])
    return hz[0] * (1 - u) + hz[1] * u


def view(bounds, az: float, n: int = 256, detail: bool = False, leaf_on: bool = True):
    """How high the skyline is toward compass az from each cell of bounds, trees included: the sun or moon on that bearing is in sight
    from there once it is higher than this. Degrees, NaN on water and outside the data. About n cells across, never finer than 10 m.
    detail: also (trees where you stand in metres, drop ahead in metres), to say whether a spot is open ground or a ledge.
    leaf_on False: winter, when you see through the first SEE_THROUGH_M of bare hardwoods."""
    surf, eye, pad, res, bad, ground, near = _surface(bounds, n, leaf_on)
    out = np.maximum(_trees(surf, eye, pad, az, res, ground, near), _terrain_skyline(bounds, eye.shape, az))
    out[bad] = np.nan
    if not detail:
        return out
    h, w = eye.shape
    return out, near[pad:pad + h, pad:pad + w] - (eye - EYE), _drop_ahead(ground, eye, pad, az, res)


def view_class(deg):
    """0 = blocked or no data, 1 = skyline at or under VIEW_CLASSES[0], ..."""
    deg = np.asarray(deg)
    worse = sum((deg > lim).astype("u1") for lim, _ in VIEW_CLASSES)
    return np.where(np.isnan(deg) | (worse == len(VIEW_CLASSES)), 0, worse + 1).astype("u1")


@router.get("/terrain/view/{az}/{z}/{x}/{y}.png")
def view_tile(az: int, z: int, x: int, y: int, v: str | None = None, leaf: Literal["on", "off"] = "on"):
    if not 0 <= az < 360:
        raise HTTPException(422, "Bearing must be 0-359 degrees")   # 422 like the other bearing parameter (viewpoints' az)
    _check(z, x, y)
    head = {"Cache-Control": _keep(v)}
    try:
        p = TILES / _stamp() / "view" / f"{az}{'' if leaf == 'on' else '-off'}" / f"{z}-{x}-{y}.png"
        if p.exists():
            return Response(p.read_bytes(), media_type="image/png", headers=head)
        b = tile_bounds(z, x, y)
        if not _overlaps(b):
            return Response(status_code=204, headers=head)
        cls = view_class(view(b, az, leaf_on=leaf == "on"))
    except (FileNotFoundError, ValueError) as e:
        raise _missing(e)
    i = np.arange(256) * cls.shape[0] // 256
    data = pictures.indexed(cls[i][:, np.arange(256) * cls.shape[1] // 256], VIEW_LUT)
    _save(p, data)
    return Response(data, media_type="image/png", headers=head)


@router.get("/terrain/viewpoints")
def viewpoints(az: float = Query(ge=0, lt=360), w: float = Query(ge=-180, le=180), s: float = Query(ge=-85, le=85),
               e: float = Query(ge=-180, le=180), n: float = Query(ge=-85, le=85), limit: int = Query(8, ge=1, le=20), leaf: Literal["on", "off"] = "on"):
    """Where to watch a sunrise, sunset, moonrise or moonset in a box: a low skyline toward az, spread out. A long walk costs a little:
    WALK_COST degrees per km from likely parking, so a view by the road beats a slightly lower one far in."""
    (x0, x1), (y0, y1) = merc([w, e], [s, n])
    if not (x1 > x0 and y1 > y0) or max(x1 - x0, y1 - y0) > 80000:
        raise HTTPException(400, "Zoom in: look in a box under about 50 km across")
    try:
        deg, tree, drop = view((x0, y0, x1, y1), az, 320, detail=True, leaf_on=leaf == "on")
        walk = _read("parking_distance", (x0, y0, x1, y1), deg.shape).astype("float32")
    except FileNotFoundError as e:
        raise _missing(e)
    walk = np.where((walk >= 0) & (walk < 1e6), walk, np.nan)
    rank = deg + WALK_COST * np.where(np.isnan(walk), 8, np.minimum(walk / 1000, 8))
    good = np.flatnonzero(np.nan_to_num(deg, nan=99).ravel() <= VIEW_CLASSES[-1][0])
    sep2 = (max(deg.shape) / 10) ** 2
    picks = []
    for i in good[np.argsort(rank.ravel()[good], kind="stable")]:
        r, c = divmod(int(i), deg.shape[1])
        if all((r - a) ** 2 + (c - b) ** 2 >= sep2 for a, b in picks):
            picks.append((r, c))
            if len(picks) == limit:
                break
    cell = (x1 - x0) / deg.shape[1], (y1 - y0) / deg.shape[0]
    pts = [lonlat(x0 + (c + .5) * cell[0], y1 - (r + .5) * cell[1]) for r, c in picks]
    lats, lons = [p[1] for p in pts], [p[0] for p in pts]
    from . import land   # land imports this module
    near = land.sample_points(lats, lons, ["parking_distance"])["parking_distance"] if pts else []
    elev = sample(["dem"], lats, lons)["dem"] if pts else []
    kind = lambda r, c: "ledge" if tree[r, c] > 3 and drop[r, c] >= LEDGE_DROP else "trees" if tree[r, c] > 3 else "open"
    spots = [{"lat": round(la, 5), "lon": round(lo, 5), "skyline_deg": round(float(deg[r, c]), 1), "elevation_m": round(float(z)),
              "parking_m": None if math.isnan(p) else round(float(p), -1), "kind": kind(r, c), "drop_m": round(float(drop[r, c]))}
             for (r, c), la, lo, z, p in zip(picks, lats, lons, elev, near)]
    return {"az": az, "spots": spots}


def _day(s: str | None) -> date:
    if not s:
        return datetime.now(TZ).date()
    try:
        d = date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, "Date must be YYYY-MM-DD")
    if not 1950 <= d.year <= 2100:
        raise HTTPException(400, "Date out of range")
    return d


def _clock(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M")


# Every tile of a day uses the same list of time steps (from the middle of the region); each tile still uses the sun's
# position at its own centre for those times.
MID = (44.3, -72.3)


@router.get("/terrain/sun/{day}")
def sun_day(day: str, lat: float = Query(MID[0], ge=40, le=50), lon: float = Query(MID[1], ge=-80, le=-65)):
    d = _day(day)
    ts, alt, az = day_steps(d, *MID)
    up, down = sunrise_sunset(d, lat, lon)
    return {"date": d.isoformat(), "times": [_clock(t) for t in ts], "altitude": np.round(alt, 1).tolist(),
            "azimuth": np.round(az, 1).tolist(), "sunrise": _clock(up), "sunset": _clock(down), "step_minutes": STEP}


@router.get("/terrain/sun/{day}/{z}/{x}/{y}")
def sun_tile(day: str, z: int, x: int, y: int, v: str | None = None):
    """256 x 256 bits per time step (8192 bytes each, most significant bit first), 1 = direct sun, then one more plane:
    1 = has data. The browser draws any time of day, or the sum, from this one download."""
    d = _day(day)
    _check(z, x, y)
    head = {"Cache-Control": _keep(v), "Content-Encoding": "gzip"}
    b = tile_bounds(z, x, y)
    try:
        p = TILES / _stamp() / "sun" / d.isoformat() / f"{z}-{x}-{y}.gz"
        if p.exists():
            return Response(p.read_bytes(), media_type="application/octet-stream", headers=head)
        if not _overlaps(b):
            return Response(status_code=204)
        ts, _, _ = day_steps(d, *MID)
        alt, az = sun_position(ts, *_centre(b))
        at = _sun_masks(b, (256, 256), ts, alt, az)
        planes = [np.packbits(at(i)[0]).tobytes() for i in range(len(ts))]
        planes.append(np.packbits(_read("slope", b, (256, 256)) >= 0).tobytes())
    except (FileNotFoundError, ValueError) as e:
        raise _missing(e)
    data = gzip.compress(b"".join(planes), 5)
    _save(p, data)
    return Response(data, media_type="application/octet-stream", headers=head)


# ---------------------------------------------------------------- one spot
COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def describe(lat: float, lon: float, day: date | None = None) -> dict | None:
    """Everything about one spot, or None outside the data. Sun times are for bare ground."""
    day = day or datetime.now(TZ).date()
    v = {k: float(a[0]) for k, a in sample(["dem", "slope", "aspect", "tpi", *(f"sx_{w:03d}" for w in WINDS)], [lat], [lon]).items()}
    if math.isnan(v["dem"]):
        return None
    x, y = merc(lon, lat)
    t0 = datetime(day.year, day.month, day.day, tzinfo=TZ).timestamp()
    ts = t0 + np.arange(0, 1440, 2) * 60.0   # finer than the map: every 2 minutes
    alt, az = sun_position(ts, lat, lon)
    keep = alt > -1                          # a summit sees the sun a little below the flat horizon
    ts, alt, az = ts[keep], alt[keep], az[keep]
    lit = _sun_at(x, y, alt, az)
    edges = np.flatnonzero(np.diff(np.r_[0, lit.astype(int), 0]))
    spans = [[_clock(ts[a]), _clock(ts[b - 1])] for a, b in zip(edges[::2], edges[1::2])]
    up, down = sunrise_sunset(day, lat, lon)
    a = v["aspect"]
    shelter = {COMPASS[i]: round(v[f"sx_{w:03d}"], 1) for i, w in enumerate(WINDS)}
    return {"lat": lat, "lon": lon, "elevation_m": round(v["dem"], 1), "slope_deg": round(v["slope"], 1),
            "aspect_deg": None if a < 0 else round(a), "aspect": None if a < 0 else COMPASS[int((a + 22.5) // 45) % 8],
            "tpi_m": round(v["tpi"], 1), "date": day.isoformat(), "sun_hours": round(float(lit.sum()) * 2 / 60, 1),
            "sun_spans": spans, "sunrise_flat": _clock(up), "sunset_flat": _clock(down), "shelter_deg": shelter,
            "note": "Bare ground from a 10 m elevation model: no trees, and cliffs smaller than about 10 m are smoothed out."}


@router.get("/terrain/horizon")
def horizon(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180), leaf: Literal["on", "off"] = "on"):
    """How high the skyline is from one spot, every AZ_STEP degrees of compass from AZ0: for sunrise over the ridge."""
    try:
        if math.isnan(float(sample(["dem"], [lat], [lon])["dem"][0])):
            raise HTTPException(404, "Outside the terrain data")
        x, y = merc(lon, lat)
        b = (x - 5, y - 5, x + 5, y + 5)
        hz = _horizon(b, (1, 1), np.arange(AZ_N))[:, 0, 0]
        surf, eye, pad, res, _, ground, near = _surface(b, 1, leaf == "on")
        trees = [float(_trees(surf, eye, pad, AZ0 + i * AZ_STEP, res, ground, near)[0, 0]) for i in range(AZ_N)]
    except FileNotFoundError as e:
        raise _missing(e)
    return JSONResponse({"az0": AZ0, "step": AZ_STEP, "deg": [round(float(h), 2) for h in hz],
                         "trees": [round(max(float(h), t), 2) for h, t in zip(hz, trees)]}, headers={"Cache-Control": "max-age=86400"})


@router.get("/terrain/point")
def point(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180), date: str | None = None):
    try:
        d = describe(lat, lon, _day(date))
    except FileNotFoundError as e:
        raise _missing(e)
    if d is None:
        raise HTTPException(404, "Outside the terrain data")
    return JSONResponse(d, headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- tile cache upkeep
def prune(keep_days: float = 30):
    """Drop tiles made from older rasters, and sun tiles nobody has needed for a while (they take a moment to remake)."""
    if not TILES.exists():
        return
    current = _stamp() if _path("slope").exists() else None
    for d in TILES.iterdir():
        if d.name != current:
            shutil.rmtree(d, ignore_errors=True)
            continue
        for day in [*(d / "sun").glob("*"), *(d / "view").glob("*")]:   # a day's sun, a bearing's view
            if time.time() - day.stat().st_mtime > keep_days * 86400:
                shutil.rmtree(day, ignore_errors=True)


async def background():
    while True:
        try:
            await asyncio.to_thread(prune)
        except Exception as e:
            log.warning("terrain cache: %s", e)
        await asyncio.sleep(86400)
