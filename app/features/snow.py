"""Snow: depth, snowfall, wind and radar layers, a report for any spot, and conditions on the main mountains.

  GET /api/snow/layers                      layers with valid times, colour scales and the largest value in the region
  GET /api/snow/layer/{id}.png?units=       one layer as a picture (place it with "corners" from /layers)
  GET /api/snow/wind/{id}                   wind arrows (GeoJSON points) for a wind layer
  GET /api/snow/radar, /radar/{t}.png       the last two hours: green rain, blue snow
  GET /api/snow/stations                    measured depth and daily snowfall, last 10 days
  GET /api/snow/point?lat&lon&elev          history, forecast and snowpack analysis for a spot
  GET /api/snow/ski                         mountains, stake, storm outlook, warnings, avalanche forecast
  GET /api/snow/status                      age and errors of every source

For other features: fields(), fields_grid(), field_info() and transport_wind(s)(). Sources: _snow_grids, _snow_point, _snow_obs.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import numpy as np
import requests
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from PIL import Image
from rasterio.enums import Resampling

from .. import fetch
from . import _snow_grids as grids
from . import _snow_obs as obs
from . import _snow_point as point

log = logging.getLogger("track-map")
router = APIRouter(prefix="/snow")
IN = 2.54

# ------------------------------------------------------------ layers and their colours
# Binned scales: light to dark, one direction of lightness, so more snow always looks heavier. Steps are chosen per unit.
BLUES = ["#d3e6fb", "#a9cdf6", "#7db1ee", "#5292e2", "#2f72cc", "#2453a8", "#3d3a97", "#572b85", "#641c69", "#4a0f45", "#2c0829"]
# Snowfall, like the weather apps: blues for a little, then yellow, orange and red for a lot, so the big totals on the ridges stand out
# from across the state (Davis, after OpenSnow's map). Lightness turns at 8", on purpose.
SNOWFALL = ["#cfe2f7", "#9ec5ee", "#6aa2e2", "#3a76cf", "#1f4aa6", "#ffe45c", "#ffb02e", "#f26b21", "#d62f2f", "#a3238f"]
# temperature: blues below freezing, warm colours above, a sharp change at 32 F / 0 C (the rain/snow line)
TEMPS = ["#4b2a7f", "#3a4ea6", "#3478bf", "#5aa3d6", "#a9d3ee", "#fde8a8", "#f9c06a", "#ef8a47", "#d9533a", "#a82a3a"]
WINDS = ["#fde7c8", "#fbcb95", "#f5a65f", "#e67d39", "#cb5526", "#a1341f", "#74201f", "#4a1420"]
FALL = {"imperial": [.1, 1, 2, 4, 6, 8, 12, 18, 24, 36], "metric": [.25, 2, 5, 10, 15, 20, 30, 45, 60, 90]}
SCALES = {
    "fall": FALL,
    "season": {"imperial": [1, 6, 12, 24, 48, 72, 100, 150, 200, 300], "metric": [2, 15, 30, 60, 120, 180, 250, 380, 500, 750]},
    "depth": {"imperial": [1, 3, 6, 12, 18, 24, 36, 48, 72, 100], "metric": [2, 8, 15, 30, 45, 60, 90, 120, 180, 250]},
    "swe": {"imperial": [.1, .5, 1, 2, 4, 6, 8, 12, 18, 24], "metric": [2, 12, 25, 50, 100, 150, 200, 300, 450, 600]},
    "wind": {"imperial": [10, 20, 30, 40, 50, 60, 80, 100], "metric": [15, 30, 50, 65, 80, 100, 130, 160]},
    "temp": {"imperial": [-40, 0, 10, 20, 28, 32, 36, 45, 55, 65], "metric": [-40, -18, -12, -7, -2, 0, 2, 7, 13, 18]},
}
UNITS = {"fall": ("in", "cm", IN), "season": ("in", "cm", IN), "depth": ("in", "cm", IN), "swe": ("in water", "mm water", 25.4), "wind": ("mph", "km/h", None), "temp": ("°F", "°C", None)}
LAYERS = {  # id: (label, scale, hours after which it counts as old)
    "depth_est": ("Snow depth, corrected with stations", "depth", 48), "snodas_depth": ("Snow depth (SNODAS model)", "depth", 48),
    "snodas_swe": ("Water in the snow (SNODAS model)", "swe", 48),
    "obs_24h": ("Snowfall, last 24 h", "fall", 30), "obs_48h": ("Snowfall, last 48 h", "fall", 30), "obs_72h": ("Snowfall, last 72 h", "fall", 30),
    "obs_season": ("Snowfall, season so far", "season", 48),
    "fc_24h": ("Forecast snow, next 24 h", "fall", 12), "fc_48h": ("Forecast snow, next 48 h", "fall", 12), "fc_72h": ("Forecast snow, next 72 h", "fall", 12),
    "hrrr_24h": ("Forecast snow, next 24 h (HRRR)", "fall", 12), "hrrr_48h": ("Forecast snow, up to 48 h (HRRR)", "fall", 12),
    **{f"wind_{lv}_{h:02d}": (("Gusts" if lv == "sfc" else "Ridge wind") + (f", in {h} h" if h else ", now"), "wind", 12)
       for lv, hours in grids.WIND_HOURS.items() for h in hours},
    **{f"temp_{h:02d}": ("Temperature" + (f", in {h} h" if h else ", now"), "temp", 12) for h in grids.TEMP_HOURS},
}


def palette(kind: str) -> list[str]:
    return WINDS if kind == "wind" else TEMPS if kind == "temp" else SNOWFALL if kind in ("fall", "season") else BLUES


def shown(name: str, a: np.ndarray, units: str) -> np.ndarray:
    """The band to colour, in display units."""
    kind = LAYERS[name][1]
    if kind == "wind":
        return a[2] * (2.23694 if units == "imperial" else 3.6)
    if kind == "temp":
        return a[0] * 1.8 + 32 if units == "imperial" else a[0]
    return a[0] / (UNITS[kind][2] if units == "imperial" else 1)


def age_hours(tags: dict, name: str) -> float:
    """Age of what it describes: the end of an observation, the start of a forecast window, the model run for wind."""
    t = tags["issued"] if name.startswith(("wind", "temp")) else tags["valid_from"] if name.startswith(("fc", "hrrr")) else tags["valid_to"]
    return (datetime.now(timezone.utc) - grids.parse(t)).total_seconds() / 3600


def corners():
    w, s, e, n = grids.array_bounds(*grids.SHAPE, grids.TRANSFORM)
    lon = lambda x: math.degrees(x / grids._R)
    lat = lambda y: math.degrees(2 * math.atan(math.exp(y / grids._R)) - math.pi / 2)
    return [[lon(w), lat(n)], [lon(e), lat(n)], [lon(e), lat(s)], [lon(w), lat(s)]]


@router.get("/layers")
def layers(units: str = Query("imperial", pattern="^(imperial|metric)$")):
    out = []
    for name, (label, kind, old) in LAYERS.items():
        r = grids.read(name)
        if r is None:
            out.append({"id": name, "label": label, "missing": True, "error": errors.get(JOB_OF(name))})
            continue
        a, tags = r
        v, pal, steps = shown(name, a, units), palette(kind), SCALES[kind][units]
        out.append({"id": name, "label": label, "kind": kind, "unit": UNITS[kind][units == "metric"], **{k: tags[k] for k in ("valid_from", "valid_to", "issued", "source")},
                    "max": round(float(np.nanmax(v)), 1), **({"min": round(float(np.nanmin(v)), 1)} if kind == "temp" else {}), "scale": [{"from": s, "color": c} for s, c in zip(steps, pal)],
                    "old": age_hours(tags, name) > old, "age_hours": round(age_hours(tags, name), 1)})
    for model in FALL_MODELS:
        out += fall_layers(model, units)
    return JSONResponse({"corners": corners(), "layers": out}, headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------ the running snowfall total on the time slider
# One fixed start (SLICE_HOURS before the last 6 h boundary) and an end that moves in 6 h steps through the measured past into the
# forecast, like the weather apps: the total only grows, so nothing jumps back to zero at "now". Measured 6 h slices where the
# analysis has them, forecast slices after. Layer ids fall_<model>_<i>.
FALL_MODELS = {"nbm": ("fc6_", "NWS blend"), "hrrr": ("hrrr6_", "HRRR")}
_six = timedelta(hours=6)


def _slices(prefix: str) -> dict[datetime, str]:
    out = {}
    for p in grids.DIR.glob(f"{prefix}*.tif"):
        try:
            out[datetime.strptime(p.stem[len(prefix):], "%Y%m%d%H").replace(tzinfo=timezone.utc)] = p.stem
        except ValueError:
            pass
    return out


def fall_steps(model: str, now: datetime | None = None) -> tuple[datetime, datetime, list[tuple[datetime, tuple[str, ...], int]]]:
    """(start, last 6 h boundary, [(end, slice names start..end, slices missing so far)])."""
    obs, fc = _slices("obs6_"), _slices(FALL_MODELS[model][0])
    now = (now or datetime.now(timezone.utc)).replace(minute=0, second=0, microsecond=0)
    b = now - timedelta(hours=now.hour % 6)
    start = b - timedelta(hours=grids.SLICE_HOURS)
    out, names, miss, t = [], [], 0, start + _six
    while t <= max([*obs, *fc, b]):
        n = obs.get(t) or fc.get(t)
        if n:
            names.append(n)
        else:
            miss += 1
        out.append((t, tuple(names), miss))
        t += _six
    while out and (not out[-1][1] or (out[-1][0] > b and len(out) > 1 and len(out[-1][1]) == len(out[-2][1]))):
        out.pop()   # forecast hours with no data at the end (HRRR stops at 48 h)
    return start, b, out


def _mtimes(names) -> tuple:
    return (*(stamp(n) for n in names), stamp("obs_72h"))   # the scaling below follows the 72 h analysis too


@lru_cache(maxsize=2)
def _obs_scale(_key: tuple):
    """NOHRSC's 6 h analyses don't add up to its own 72 h one (often ~2" under on the ridges). Per pixel, scale the 6 h slices inside the
    72 h window so their sum is the 72 h total: the running total then agrees with the 72 h map at its end. (window start, end, factor)."""
    six = _slices("obs6_")
    for name in ["obs_72h", *sorted((p.stem for p in grids.DIR.glob("obs72prev_*.tif")), reverse=True)]:   # the newest with all 12 slices here
        r = grids.read(name)
        if r is None:
            continue
        a72, tags = r[0][0], r[1]
        vf, vt = grids.parse(tags["valid_from"]), grids.parse(tags["valid_to"])
        names = [n for t, n in six.items() if vf < t <= vt]
        if len(names) == 12:
            break
    else:
        return None
    s6 = _sum(names, None)
    f = np.where((s6 > .25) & np.isfinite(a72), a72 / np.maximum(s6, 1e-6), 1.0)
    return vf, vt, np.clip(f, 0, 6).astype("float32")   # wide: the two analyses differ a lot place by place (5-95%: 0.2-2.1x); the 72 h one has the late reports


def _scale():
    key = (stamp("obs_72h"), tuple(sorted(p.name for p in grids.DIR.glob("obs72prev_*.tif"))), tuple(sorted((n, stamp(n)) for n in _slices("obs6_").values())))
    return _obs_scale(key)


def _part(n: str, sc) -> np.ndarray | None:
    r = grids.read(n)
    if r is None:
        return None
    a = r[0][0]
    if sc and n.startswith("obs6_") and sc[0] < datetime.strptime(n[5:], "%Y%m%d%H").replace(tzinfo=timezone.utc) <= sc[1]:
        a = a * sc[2]
    return a


def _sum(names, sc="auto") -> np.ndarray | None:
    sc = _scale() if sc == "auto" else sc
    total = None
    for n in names:
        a = _part(n, sc)
        if a is None:
            continue
        total = a.copy() if total is None else np.where(np.isnan(total), a, np.where(np.isnan(a), total, total + a))
    return total


@lru_cache(maxsize=8)
def _fall_meta(model: str, units: str, _key: tuple) -> list[dict]:
    start, b, steps = fall_steps(model)
    out, total, done = [], None, 0
    div = IN if units == "imperial" else 1
    sc = _scale()
    for i, (end, names, miss) in enumerate(steps):
        for n in names[done:]:
            a = _part(n, sc)
            if a is not None:
                total = a.copy() if total is None else np.where(np.isnan(total), a, np.where(np.isnan(a), total, total + a))
        done = len(names)
        kinds = {n.split("_")[0] for n in names}
        fc = [grids.tags(n) for n in names if not n.startswith("obs6_")]
        what = "Measured" if kinds <= {"obs6"} else f"Forecast ({FALL_MODELS[model][1]})" if "obs6" not in kinds else f"Measured, then forecast ({FALL_MODELS[model][1]})"
        out.append({"id": f"fall_{model}_{i:02d}", "label": what + (f", {miss * 6} h missing" if miss else ""), "kind": "fall", "unit": UNITS["fall"][units == "metric"],
                    "valid_from": grids.iso(start), "valid_to": grids.iso(end), "issued": (fc[-1] or {}).get("issued", "") if fc else "", "past": end <= b,
                    "source": "NWS NOHRSC National Gridded Snowfall Analysis v2" + (f", then {fc[-1]['source']}" if fc and fc[-1] else ""),
                    "max": round(float(np.nanmax(total / div)), 1) if total is not None and np.isfinite(total).any() else 0,
                    "scale": [{"from": x, "color": c} for x, c in zip(SCALES["fall"][units], palette("fall"))], "old": False, "timeline": model})
    return out


def _fall_key(model: str) -> tuple:
    start, b, steps = fall_steps(model)
    names = steps[-1][1] if steps else ()
    return (b, names, _mtimes(names))


def fall_layers(model: str, units: str) -> list[dict]:
    return _fall_meta(model, units, _fall_key(model))


@lru_cache(maxsize=80)
def fall_picture(names: tuple, units: str, _stamp: tuple) -> bytes:
    a = _sum(names)
    if a is None:
        a = np.full(grids.SHAPE, np.nan, "float32")
    return png(colorize(finer(a / (IN if units == "imperial" else 1)), SCALES["fall"][units], palette("fall")))


def colorize(v: np.ndarray, steps, palette) -> np.ndarray:
    """RGBA: transparent below the first step and where there is no data."""
    lut = np.array([[0, 0, 0, 0]] + [[int(c[i:i + 2], 16) for i in (1, 3, 5)] + [255] for c in palette[:len(steps)]], "uint8")
    return lut[np.digitize(np.nan_to_num(v, nan=-1), steps)]


def png(rgba: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG")
    return buf.getvalue()


def picture(body: bytes, cache="max-age=600") -> Response:
    return Response(body, media_type="image/png", headers={"Cache-Control": cache})


def stamp(name: str) -> int:
    """Changes when a layer's file does: part of the key of everything worked out from it."""
    try:
        return (grids.DIR / f"{name}.tif").stat().st_mtime_ns
    except OSError:
        return 0


# ------------------------------------------------------------ snowfall spread by height when zoomed in (an estimate)
# The snowfall data comes in 2.5-4 km squares, so a summit and its valley share one number. Zoomed in, each square's snow is moved
# uphill over the 10 m terrain: x exp(K * height above the terrain smoothed over ~2 km), divided by that factor's own local mean so a
# square's total stays the same, held to half..double. K from 65 snow stations, 21-30 Dec 2026: 0.8-1.6 per km (r 0.3, mostly valley
# stations), the cautious end taken: about +8% per 100 m. Snow depth (depth_est only; SNODAS already has height in it) the same: 103
# stations reporting depth gave 1.0 per km (r 0.2) against it.
OROGRAPHY_K = 0.8 / 1000      # per m
OROGRAPHY_SIGMA = 4           # 500 m cells: ~2 km
FINE_KINDS = ("fall", "season")


@lru_cache(maxsize=2)
def _orography(_stamp: int):
    """(smoothed height, local mean of the factor) on the snow grid, from the 500 m ground heights."""
    from scipy.ndimage import gaussian_filter
    ground = grids.read("ground")[0][0]
    g = np.nan_to_num(ground, nan=float(np.nanmean(ground)))
    zc = gaussian_filter(g, OROGRAPHY_SIGMA)
    norm = gaussian_filter(np.exp(OROGRAPHY_K * (g - zc)), OROGRAPHY_SIGMA)
    return zc.astype("float32"), norm.astype("float32")


def _at(a: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Bilinear values of a snow-grid array at web-mercator points (NaN outside)."""
    from scipy.ndimage import map_coordinates
    col = (xs - grids.TRANSFORM.c) / grids.RES - .5
    row = (grids.TRANSFORM.f - ys) / grids.RES - .5
    return map_coordinates(a, [row, col], order=1, mode="constant", cval=np.nan)


def _fine_source(name: str):
    """(array in cm, cache key) for a snowfall layer or a step of the running total."""
    if m := re.fullmatch(r"fall_(nbm|hrrr)_(\d\d)", name):
        steps = fall_steps(m[1])[2]
        if int(m[2]) >= len(steps):
            return None, None
        names = steps[int(m[2])][1]
        return _sum(names), ("sum", names, _mtimes(names))
    if (LAYERS.get(name, ("", ""))[1] in FINE_KINDS or name == "depth_est") and (at := stamp(name)):   # depth: the station-corrected one
        return grids.read(name)[0][0], (name, at)
    return None, None


@router.get("/fine/{name}/{z}/{x}/{y}.png")
def fine_tile(name: str, z: int, x: int, y: int, units: str = Query("imperial", pattern="^(imperial|metric)$")):
    if not (9 <= z <= 16 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404, "No such tile")
    a, key = _fine_source(name)
    if a is None or not stamp("ground"):
        raise HTTPException(404, "No such snowfall layer, or not downloaded yet")
    return picture(_fine_png(name, units, z, x, y, key, stamp("ground")), "max-age=600")


@lru_cache(maxsize=3000)
def _fine_png(name: str, units: str, z: int, x: int, y: int, key, ground_stamp: int) -> bytes:
    from . import terrain
    a, _ = _fine_source(name)
    kind = LAYERS.get(name, ("", "fall"))[1] if name in LAYERS else "fall"   # fall, season or depth: its own colours
    n = 256
    w, s_, e, nn = terrain.tile_bounds(z, x, y)
    px = (e - w) / n
    xs, ys = np.meshgrid(w + (np.arange(n) + .5) * px, nn - (np.arange(n) + .5) * px)
    zc, norm = _orography(ground_stamp)
    base, zs, nm = _at(a, xs, ys), _at(zc, xs, ys), _at(norm, xs, ys)
    try:
        dem = terrain._read("dem", (w, s_, e, nn), (n, n), Resampling.bilinear).astype("float32")
        dem[(dem < -100) | (dem > 3000)] = np.nan
    except Exception:
        dem = np.full((n, n), np.nan, "float32")
    f = np.clip(np.exp(OROGRAPHY_K * (dem - zs)) / nm, .5, 2.0)
    v = base * np.where(np.isfinite(f), f, 1.0)   # no terrain here (outside the lidar): the plain value
    v = v / (IN if units == "imperial" else 1)
    return png(colorize(v, SCALES[kind][units], palette(kind)))


@router.get("/layer/{name}.png")
def layer_png(name: str, units: str = Query("imperial", pattern="^(imperial|metric)$")):
    if m := re.fullmatch(r"fall_(nbm|hrrr)_(\d\d)", name):
        steps = fall_steps(m[1])[2]
        if int(m[2]) >= len(steps):
            raise HTTPException(404, "No such step")
        names = steps[int(m[2])][1]
        return picture(fall_picture(names, units, _mtimes(names)))
    at = name in LAYERS and stamp(name)
    if not at:
        raise HTTPException(404, "No such layer, or not downloaded yet")
    return picture(layer_picture(name, units, at))


@lru_cache(maxsize=80)
def layer_picture(name: str, units: str, _stamp: int) -> bytes:
    r, kind = grids.read(name), LAYERS[name][1]
    return png(colorize(finer(shown(name, r[0], units)), SCALES[kind][units], palette(kind)))


FINE = 3   # the picture is drawn at 500 m / FINE so the edges between colour steps are smooth curves, not 500 m stairs when zoomed in


def finer(v: np.ndarray) -> np.ndarray:
    """Bilinear upsampling that keeps no-data out: the filled field and its mask are blown up together."""
    from scipy.ndimage import zoom
    ok = np.isfinite(v)
    up = zoom(np.where(ok, v, 0).astype("float32"), FINE, order=1, grid_mode=True, mode="nearest")
    w = zoom(ok.astype("float32"), FINE, order=1, grid_mode=True, mode="nearest")
    return np.where(w > .5, up / np.maximum(w, 1e-6), np.nan)


@router.get("/freezing/{name}")
def freezing_line(name: str):
    """The 0 C line of a temperature layer as GeoJSON lines: snow above it, rain (or a mix) below."""
    at = LAYERS.get(name, ("", ""))[1] == "temp" and stamp(name)
    if not at:
        raise HTTPException(404, "No such temperature layer, or not downloaded yet")
    return Response(freezing(name, at), media_type="application/geo+json", headers={"Cache-Control": "max-age=600"})


@lru_cache(maxsize=20)
def freezing(name: str, _stamp: int) -> bytes:
    """Edges of the below-freezing area (no data filled from the nearest cell), minus the grid's own border, smoothed."""
    import shapely
    from rasterio.features import shapes
    from scipy.ndimage import distance_transform_edt
    a = grids.read(name)[0][0]
    bad = ~np.isfinite(a)
    if bad.all():
        return b'{"type":"Feature","properties":{},"geometry":null}'
    if bad.any():
        a = a[tuple(distance_transform_edt(bad, return_distances=False, return_indices=True))]
    rings = [shapely.geometry.shape(g).boundary for g, v in shapes((a < 0).astype("uint8"), transform=grids.TRANSFORM) if v == 1]
    w, s_, e, n = grids.array_bounds(*grids.SHAPE, grids.TRANSFORM)
    border = shapely.box(w, s_, e, n).exterior.buffer(grids.RES * 1.5)
    lines = shapely.unary_union(rings).difference(border).simplify(grids.RES * .6)
    out = []
    for ln in getattr(lines, "geoms", [lines]):
        if ln.is_empty or ln.length < grids.RES * 4:
            continue
        xy = np.asarray(ln.coords)
        k = min(5, len(xy))   # a light running mean: the 500 m stair steps become a smooth line
        sm = np.column_stack([np.convolve(np.pad(xy[:, i], (k // 2, k // 2), mode="edge"), np.ones(k) / k, mode="valid") for i in (0, 1)])
        out.append([[round(math.degrees(x / grids._R), 4), round(math.degrees(2 * math.atan(math.exp(y / grids._R)) - math.pi / 2), 4)] for x, y in sm])
    return json.dumps({"type": "Feature", "properties": {}, "geometry": {"type": "MultiLineString", "coordinates": out}}, separators=(",", ":")).encode()


@router.get("/wind/{name}")
def wind_arrows(name: str, step: int = Query(14, ge=6, le=60)):
    at = LAYERS.get(name, ("", ""))[1] == "wind" and stamp(name)
    if not at:
        raise HTTPException(404, "No such wind layer, or not downloaded yet")
    return Response(arrows(name, step, at), media_type="application/json", headers={"Cache-Control": "max-age=600"})


@lru_cache(maxsize=40)
def arrows(name: str, step: int, _stamp: int) -> bytes:
    (u, v, gust), tags = grids.read(name)
    feats = []
    for i in range(step // 2, grids.SHAPE[0], step):
        for j in range(step // 2, grids.SHAPE[1], step):
            if not np.isfinite(u[i, j]):
                continue
            x, y = grids.TRANSFORM * (j + .5, i + .5)
            feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [
                round(math.degrees(x / grids._R), 4), round(math.degrees(2 * math.atan(math.exp(y / grids._R)) - math.pi / 2), 4)]},
                "properties": {"ms": round(float(np.hypot(u[i, j], v[i, j])), 1), "gust": round(float(gust[i, j]), 1),
                               "from": round(float(point.direction(u[i, j], v[i, j])))}})
    return json.dumps({"type": "FeatureCollection", "features": feats, **{k: tags[k] for k in ("valid_to", "issued", "source")}}, separators=(",", ":")).encode()


# ------------------------------------------------------------ radar
RATES = [.1, .5, 1, 2.5, 5, 10]   # mm of water per hour
SNOW_COLORS = ["#b5d4f7", "#7fb2ee", "#4a8ae0", "#2a62bd", "#2b3f92", "#3b1f6b"]
RAIN_COLORS = ["#bfe8b6", "#84d07a", "#48b04c", "#1f8a38", "#0f652c", "#0a4020"]
_radar = {"at": 0.0, "frames": [], "error": None, "forecast": [], "fc_at": 0.0, "fc_error": None}
_radar_lock = threading.Lock()


def _update_radar():
    with _radar_lock:
        if time.time() - _radar["at"] <= 110:
            return
        try:
            _radar.update(frames=grids.radar_frames(), error=None)
        except Exception as e:
            _radar["error"] = str(e)
            log.warning("radar: %s", e)
        _radar["at"] = time.time()


def warm_up(_store):
    """Read the snow layers and draw their pictures, so nobody waits for them."""
    layers("imperial")
    for name in LAYERS:
        if at := stamp(name):
            layer_picture(name, "imperial", at)
            if LAYERS[name][1] == "wind":
                arrows(name, 14, at)
    for end, names, _ in fall_steps("nbm")[2]:
        fall_picture(names, "imperial", _mtimes(names))


async def keep_radar():
    """Radar is ready before anybody asks: a frame is wanted every ten minutes, and those already here are not downloaded again."""
    _radar["frames"] = await asyncio.to_thread(grids.radar_on_disk)      # after a restart: what is here already, then the newest
    while True:
        await asyncio.to_thread(_update_radar)
        if time.time() - _radar["fc_at"] > 900:   # forecast radar: a new HRRR run every 6 h, the window moves every hour
            try:
                _radar["forecast"] = (await asyncio.to_thread(grids.update_radar_forecast))["frames"]
                _radar["fc_error"] = None
            except Exception as e:
                _radar["fc_error"] = str(e)
                log.warning("forecast radar: %s", e)
            _radar["fc_at"] = time.time()
            for f in _radar["forecast"]:
                try:
                    await asyncio.to_thread(radar_picture, f["id"])
                except Exception as e:
                    log.warning("forecast radar picture %s: %s", f["id"], e)
        for t in list(_radar["frames"]):
            try:
                await asyncio.to_thread(radar_picture, t)
            except Exception as e:
                log.warning("radar picture %s: %s", t, e)
        await asyncio.sleep(300)


@router.get("/radar")
def radar(hours: int = Query(6, ge=1, le=72)):
    # keep_radar() looks for new frames every five minutes; while somebody is watching, this does so sooner. Never waits once there are frames.
    if not _radar["frames"]:
        _update_radar()
    elif time.time() - _radar["at"] > 110 and not _radar_lock.locked():
        threading.Thread(target=_update_radar, daemon=True, name="radar").start()
    step = next(m for h, m in grids.RADAR_STEPS if hours <= h)
    have = _radar["frames"]
    last = grids.radar_time(have[-1]) if have else None
    frames = [{"id": t, "time": grids.iso(grids.radar_time(t))} for t in have
              if t == have[-1] or ((last - grids.radar_time(t)).total_seconds() <= hours * 3600 and grids.radar_time(t).minute % step == 0)]
    if not frames:
        raise HTTPException(503, f"No radar: {_radar['error']}")
    flag, _ = grids.radar_read(frames[-1]["id"])
    n = flag.size
    return JSONResponse({"frames": frames, "corners": corners(), "error": _radar["error"], "source": "NOAA MRMS",
                         "forecast": _radar["forecast"], "forecast_error": _radar["fc_error"],
                         "latest": {"snow_pct": round(100 * float((flag == 3).sum()) / n), "rain_pct": round(100 * float(np.isin(flag, grids.RAIN_FLAGS).sum()) / n),
                                    "no_coverage_pct": round(100 * float((flag < 0).sum()) / n)},
                         "rates_mm_h": RATES, "snow": SNOW_COLORS, "rain": RAIN_COLORS}, headers={"Cache-Control": "no-cache"})


@router.get("/radar/{t}.png")
def radar_png(t: str):
    if t not in _radar["frames"] and not any(f["id"] == t for f in _radar["forecast"]):
        raise HTTPException(404, "No such frame")
    return picture(radar_picture(t), "max-age=86400")


@lru_cache(maxsize=200)
def radar_picture(t: str) -> bytes:
    flag, rate = grids.radar_read(t)
    out = np.zeros((*flag.shape, 4), "uint8")
    for flags, colors in (((3,), SNOW_COLORS), (grids.RAIN_FLAGS, RAIN_COLORS)):
        m = np.isin(flag, flags)
        out[m] = colorize(rate, RATES, colors)[m]
    return png(out)


# ------------------------------------------------------------ for other features (the spot finder)
FIELDS = {"depth_cm": "snodas_depth", "swe_mm": "snodas_swe", "snow24_cm": "obs_24h", "snow48_cm": "obs_48h", "snow72_cm": "obs_72h", "season_cm": "obs_season",
          "fc24_cm": "fc_24h", "fc48_cm": "fc_48h", "fc72_cm": "fc_72h", "hrrr24_cm": "hrrr_24h", "hrrr48_cm": "hrrr_48h", "depth_est_cm": "depth_est"}


def fields(points, names=None) -> dict[str, np.ndarray]:
    """Values at many spots at once, no network. points: [(lat, lon)] or [(lat, lon, elev_m)]; names: from FIELDS (default all).
    NaN = no data. With elev, depth_est_cm is worked out for that height; otherwise it comes from the 500 m grid.
    Prefer depth_est_cm to depth_cm: SNODAS misses thin summit snow. field_info() has the valid times."""
    pts = [tuple(p) for p in points]
    lat, lon = (np.array([p[i] for p in pts], float) for i in (0, 1))
    out = {n: grids.sample(FIELDS[n], lat, lon) for n in names or FIELDS}
    if "depth_est_cm" in out and pts and all(len(p) > 2 and p[2] is not None for p in pts):
        st = _station_arrays()
        if st:
            out["depth_est_cm"] = obs.correct(lat, lon, [p[2] for p in pts], grids.sample("snodas_depth", lat, lon), *st)
    return out


def fields_grid(names, transform, shape) -> dict[str, np.ndarray | None]:
    """The same layers on any EPSG:3857 window, e.g. a block of GEO_DIR/grid/*.tif (transform, (rows, cols))."""
    return {n: grids.on_grid(FIELDS[n], transform, shape) for n in names}


def field_info() -> dict[str, dict | None]:
    """{name: {valid_from, valid_to, issued, source, age_hours, old}}, None when never downloaded."""
    out = {}
    for n, f in FIELDS.items():
        t = grids.tags(f)
        out[n] = t and {**{k: t[k] for k in ("valid_from", "valid_to", "issued", "source")}, "age_hours": round(age_hours(t, f), 1), "old": age_hours(t, f) > LAYERS[f][2]}
    return out


transport_winds = point.transport_winds


def transport_wind(lat: float, lon: float, elev: float, hours: int = 72) -> dict | None:
    """Snow-drifting wind at one spot; for many, transport_winds([(lat, lon, elev), ...], hours) shares the downloads."""
    return transport_winds([(lat, lon, elev)], hours)[0]


_stations = {"at": 0.0, "rows": []}
_stations_lock = threading.Lock()


def stations_now() -> list[dict]:
    """Waits only the first time; after that an old list is answered while a new one is fetched."""
    if not _stations["rows"]:
        with _stations_lock:
            if not _stations["rows"]:
                _update_stations()
    elif time.time() - _stations["at"] > 1800 and _stations_lock.acquire(blocking=False):
        def go():
            try:
                _update_stations()
            except Exception as e:
                log.warning("stations: %s", e)
                _stations["at"] = time.time() - 1500     # try again in five minutes
            finally:
                _stations_lock.release()
        threading.Thread(target=go, daemon=True, name="stations").start()
    return _stations["rows"]


def _update_stations():
    _stations.update(rows=obs.stations(local_today(), 10), at=time.time())


def local_today():
    """Today in Vermont, near enough without a time zone database."""
    return (datetime.now(timezone.utc) - timedelta(hours=5)).date()


def _station_arrays():
    """Depths measured in the last 3 days, with SNODAS at the same place."""
    try:
        rows = stations_now()
    except Exception as e:
        log.warning("stations: %s", e)
        return None
    oldest = (local_today() - timedelta(days=2)).isoformat()
    rows = [s for s in rows if s["depth_cm"] is not None and s["elev"] is not None and s["depth_date"] >= oldest]
    if not rows:
        return None
    a = np.array([(s["lat"], s["lon"], s["elev"], s["depth_cm"]) for s in rows], float)
    back = grids.sample("snodas_depth", a[:, 0], a[:, 1])
    ok = np.isfinite(back)
    return (*a[ok].T, back[ok]) if ok.any() else None


# ------------------------------------------------------------ height of the ground (AWS terrain tiles, as the 3D view uses)
TILE = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{}/{}/{}.png"


def _tile(z, x, y) -> np.ndarray:
    a = np.asarray(Image.open(io.BytesIO(fetch.get(TILE.format(z, x, y), 365 * 86400))).convert("RGB"), float)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768


def ground(lat: float, lon: float) -> float:
    """Height from our own terrain files; outside them, or without them, from the public tiles (a download for every new area)."""
    try:
        from . import terrain
        d = terrain.describe(lat, lon)
        if d and np.isfinite(d["elevation_m"]):
            return float(d["elevation_m"])
    except Exception as e:
        log.warning("ground height: %s", e)
    z = 12
    x, y = (float(v) for v in grids.merc(lon, lat))
    n, half = 2 ** z * 256, math.pi * grids._R
    px, py = int((x + half) / (2 * half) * n), int((half - y) / (2 * half) * n)
    return float(_tile(z, px // 256, py // 256)[py % 256, px % 256])


def update_terrain():
    """500 m mean ground height, once."""
    if grids.read("ground"):
        return
    z, half = 9, math.pi * grids._R
    w, s, e, n = grids.array_bounds(*grids.SHAPE, grids.TRANSFORM)
    size = 2 * half / 2 ** z
    xs, ys = range(int((w + half) / size), int((e + half) / size) + 1), range(int((half - n) / size), int((half - s) / size) + 1)
    mosaic = np.block([[_tile(z, x, y) for x in xs] for y in ys])
    tr = grids.from_origin(xs[0] * size - half, half - ys[0] * size, size / 256, size / 256)
    now = grids.iso(datetime.now(timezone.utc))
    grids.write("ground", grids._to_grid(mosaic, tr, "EPSG:3857", grids.Resampling.average), valid_from=now, valid_to=now, issued=now, source="AWS Terrain Tiles")


def update_depth():
    """SNODAS nudged by the stations, on the grid."""
    s, g, st = grids.read("snodas_depth"), grids.read("ground"), _station_arrays()
    if not (s and g) or st is None:
        raise RuntimeError("needs SNODAS, terrain and station data")
    rows, cols = np.mgrid[:grids.SHAPE[0], :grids.SHAPE[1]]
    x, y = grids.TRANSFORM * (cols.ravel() + .5, rows.ravel() + .5)
    lon, lat = np.degrees(x / grids._R), np.degrees(2 * np.arctan(np.exp(y / grids._R)) - np.pi / 2)
    est = obs.correct(lat, lon, g[0][0].ravel(), s[0][0].ravel(), *st).reshape(grids.SHAPE)
    t = s[1]
    grids.write("depth_est", est, valid_from=t["valid_from"], valid_to=t["valid_to"], issued=grids.iso(datetime.now(timezone.utc)),
                source=f"SNODAS corrected with {len(st[0])} stations (ACIS)")


# ------------------------------------------------------------ one spot
def weather_at(lat, lon, elev, at_once=False):
    c = point.cell_of(lat, lon)
    d, near = point.at_once(c) if at_once else (point.cells([c]).get(c), False)
    if d is None:
        return None
    w = point.at_height(d, elev)
    n = point.now_index(w)
    while n > 1 and not np.isfinite(w["temp"][n - 1]):
        n -= 1
    return ({**d, "near": True} if near else d), w, n


@router.get("/days")
def days(lat: float = Query(ge=40, le=48), lon: float = Query(ge=-77, le=-66), elev: float | None = Query(None, ge=0, le=2000)):
    """The next 10 days at one place: daily snow, rain, chance, low/high, gusts (Open-Meteo). Resorts outside our grid are allowed."""
    if elev is None:
        try:
            elev = ground(lat, lon)
        except Exception:
            elev = 500
    try:
        return JSONResponse(point.days_ahead(lat, lon, elev), headers={"Cache-Control": "max-age=1800"})
    except Exception as e:
        raise HTTPException(503, f"No 10-day forecast right now ({e})") from e


@router.get("/point")
def spot(lat: float = Query(ge=grids.REGION[1], le=grids.REGION[3]), lon: float = Query(ge=grids.REGION[0], le=grids.REGION[2]),
         elev: float | None = Query(None, ge=0, le=2000)):
    if elev is None:
        try:
            elev = ground(lat, lon)
        except Exception as e:
            raise HTTPException(503, f"Ground height unavailable ({e}); pass elev") from e
    f = {k: _round(v[0]) for k, v in fields([(lat, lon, elev)]).items()}
    out = {"lat": lat, "lon": lon, "elev": round(elev), "now": f, "info": field_info(), "observed_days": observed_days(lat, lon)}
    got = weather_at(lat, lon, elev, at_once=True)
    if got is None:
        out["weather"] = None   # say so in the page; don't fill in
        return out
    d, w, n = got
    out["weather"] = {"source": "Open-Meteo (HRRR, then GFS)", "fetched": d["fetched"], "model_elev": d["elev"], "offset": d["offset"], "now_index": n,
                      "near": d.get("near", False),      # a neighbour's weather while this cell's own is being fetched
                      "hourly": {k: [_round(x, 2 if k in ("rain", "snow") else 1) for x in w[k]] for k in ("temp", "snow", "rain", "wind", "gust", "dir")} | {"time": w["time"].astype(int).tolist()},
                      "daily": point.daily(w, d["offset"], n)}
    out["analysis"] = point.analyze(w, n, f["depth_est_cm"] if f["depth_est_cm"] is not None else f["depth_cm"], depth_time())
    return JSONResponse(out, headers={"Cache-Control": "no-cache"})


def depth_time() -> float | None:
    t = grids.tags("snodas_depth")
    return t and grids.parse(t["valid_to"]).timestamp()


def _round(x, d=1):
    return None if x is None or not np.isfinite(x) else round(float(x), d)


def observed_days(lat, lon) -> list[dict]:
    """Snowfall per day from the NOHRSC analysis; each 'day' ends at 12Z (7 am EST) on that date."""
    return [{"date": f"{p.stem[8:12]}-{p.stem[12:14]}-{p.stem[14:]}", "snow_cm": _round(grids.sample(p.stem, lat, lon)[0])} for p in sorted(grids.DIR.glob("obs_day_*.tif"))]


# ------------------------------------------------------------ the mountains
MOUNTAINS = [  # summit from public terrain data; "mid" is a typical height for lower slopes
    ("Mount Mansfield", 44.5439, -72.8142, 1339, 750), ("Sterling / Smugglers", 44.5615, -72.7586, 1110, 700),
    ("Bolton Mountain", 44.4493, -72.8395, 1123, 650), ("Camels Hump", 44.3196, -72.8865, 1244, 700), ("Jay Peak", 44.9242, -72.5256, 1176, 700),
    ("Burke / Willoughby", 44.5707, -71.8929, 995, 600), ("Killington / Pico", 43.6046, -72.8200, 1289, 800),
    ("Okemo", 43.4041, -72.7516, 1019, 650), ("Stratton", 43.0860, -72.9250, 1201, 800), ("Mount Snow", 42.9600, -72.9206, 1097, 750),
    ("Mount Washington", 44.2706, -71.3031, 1917, 1150)]
_ski: dict = {"body": None}
_ski_lock = threading.Lock()


def _try(what: str, fn, *a):
    """One source failing must not hide the others; the page shows what failed."""
    try:
        return fn(*a), None
    except Exception as e:
        log.warning("%s: %s", what, e)
        return None, f"{what}: {e}"


def _twice(fn, *a):
    """api.weather.gov often answers 502 once and then works."""
    try:
        return fn(*a)
    except requests.RequestException:
        time.sleep(3)
        return fn(*a)


def stake_now() -> dict:
    """The stake, plus how much it rose over the last days against what the snowfall analysis says fell there."""
    s = obs.stake(local_today())
    days = observed_days(s["lat"], s["lon"])
    r = [x["depth_cm"] for x in s["recent"] if days and x["date"] >= days[0]["date"] and x["depth_cm"] is not None]
    if len(r) > 1 and all(d["snow_cm"] is not None for d in days):
        s["rose_cm"], s["analysis_cm"] = round(sum(max(0, b - a) for a, b in zip(r, r[1:])), 1), round(sum(d["snow_cm"] for d in days), 1)
        s["since"] = days[0]["date"]
    return s


def build_ski() -> dict:
    point.cells([point.cell_of(m[1], m[2]) for m in MOUNTAINS])   # one request for all of them
    errs = []

    def need(what, fn, *a):
        v, e = _try(what, fn, *a)
        if e:
            errs.append(e)
        return v
    info = field_info()
    start = grids.parse(info["fc24_cm"]["valid_from"]) if info["fc24_cm"] else datetime.now(timezone.utc)
    stations = need("Snow stations", stations_now) or []
    with ThreadPoolExecutor(3) as pool:
        official = list(pool.map(lambda m: _try(f"NWS forecast, {m[0]}", _twice, obs.nws_snow, m[1], m[2], start), MOUNTAINS))
    errs += [e for _, e in official if e]
    out = []
    for (name, lat, lon, top, mid), (nws, _) in zip(MOUNTAINS, official):
        f = {k: _round(v[0]) for k, v in fields([(lat, lon, top)]).items()}
        m = {"name": name, "lat": lat, "lon": lon, "elev": top, "mid_elev": mid, "depth_est_cm": f["depth_est_cm"], "snodas_cm": f["depth_cm"],
             "obs": {"24": f["snow24_cm"], "48": f["snow48_cm"], "72": f["snow72_cm"], "season": f["season_cm"]}}
        fc = {"NBM": {h: f[f"fc{h}_cm"] for h in (24, 48, 72)}, "HRRR": {h: f.get(f"hrrr{h}_cm") for h in (24, 48)}}
        if info["hrrr48_cm"] and (grids.parse(info["hrrr48_cm"]["valid_to"]) - grids.parse(info["hrrr48_cm"]["valid_from"])).total_seconds() < 48 * 3600:
            fc["HRRR"][48] = None   # the run ends before the window does
        if nws:
            fc["NWS"] = {h: nws[f"fc{h}_cm"] for h in (24, 48, 72)}
        for label, e in (("summit", top), ("mid", mid)):
            got = weather_at(lat, lon, e)
            if not got:
                m[label] = None
                continue
            d, w, n = got
            a = point.analyze(w, n, _round(fields([(lat, lon, e)], ["depth_est_cm"])["depth_est_cm"][0]), depth_time())
            i = min(n, len(w["time"]) - 1)
            m[label] = {"now": {k: _round(w[k][i]) for k in ("temp", "wind", "gust", "dir")}, "analysis": a, "fetched": d["fetched"],
                        "days": [x for x in point.daily(w, d["offset"], n) if x["forecast"]][:7]}
            if label == "summit":
                h = (w["time"] - start.timestamp()) / 3600
                fc["Open-Meteo"] = {k: _round(w["snow"][(h > 0) & (h <= k)].sum()) for k in (24, 48, 72)}
        m["forecast"] = fc
        near = [s for s in stations if s["depth_cm"] is not None and s["elev"] and math.hypot((s["lat"] - lat) * 111.2, (s["lon"] - lon) * 79.6) < 12]
        near.sort(key=lambda s: -s["elev"])
        m["stations"] = [{k: s[k] for k in ("name", "elev", "depth_cm", "depth_date", "trace")} for s in near[:3]]
        out.append(m)
    if any(m["summit"] is None for m in out):
        errs.append("Open-Meteo: no hourly weather for some mountains")
    for j, e in errors.items():
        errs.append(f"{j}: {e}")
    high = [s for s in stations if s["depth_cm"] is not None and s["depth_date"] >= (local_today() - timedelta(days=2)).isoformat()]
    return {"updated": time.time(), "window_start": grids.iso(start), "info": info, "mountains": out, "stake": need("Mansfield stake", stake_now),
            "alerts": need("NWS alerts", obs.alerts), "avalanche": need("Avalanche center", obs.avalanche),
            "deepest": max(high, key=lambda s: s["depth_cm"], default=None) and {k: v for k, v in max(high, key=lambda s: s["depth_cm"]).items() if k != "days"},
            "stations_reporting": len(high), "stations_bare": sum(s["depth_cm"] == 0 for s in high), "errors": errs}


@router.get("/ski")
def ski():
    """Built by background() every 15 minutes (5 if something was missing); only the very first visitor may have to wait."""
    if not _ski["body"]:
        rebuild_ski()
    return JSONResponse(_ski["body"], headers={"Cache-Control": "no-cache"})


def rebuild_ski():
    with _ski_lock:
        body = _ski["body"]
        if not body or time.time() - body["updated"] > (290 if body["errors"] else 890):
            _ski["body"] = build_ski()


@router.get("/stations")
def stations():
    rows, e = _try("Snow stations", stations_now)
    if rows is None:
        raise HTTPException(503, e)
    return JSONResponse({"stations": rows, "source": "NWS co-op, airports and CoCoRaHS, via ACIS (NOAA Regional Climate Centers)"}, headers={"Cache-Control": "max-age=600"})


# ------------------------------------------------------------ keeping it fresh
JOBS = {  # name: (function, seconds between runs, a layer whose file age tells when it last ran - shared by every server using this GEO_DIR)
    "terrain": (update_terrain, 30 * 86400, "ground"), "SNODAS": (grids.update_snodas, 3600, None), "snowfall analysis": (grids.update_snowfall, 3 * 3600, "obs_season"),
    "NBM forecast": (grids.update_nbm, 1800, None), "HRRR forecast": (grids.update_hrrr, 1800, None), "depth": (update_depth, 3 * 3600, "depth_est")}
errors: dict[str, str] = {}
_ran: dict[str, float] = {}


def JOB_OF(name: str) -> str:
    return ("depth" if name == "depth_est" else "SNODAS" if name.startswith("snodas") else "snowfall analysis" if name.startswith("obs")
            else "HRRR forecast" if name.startswith(("hrrr", "wind_ridge")) else "NBM forecast")


def refresh():
    """Run the jobs that are due. Failed ones are tried again after 10 minutes."""
    for name, (fn, every, layer) in JOBS.items():
        last = _ran.get(name, 0)
        if layer and name not in errors:
            try:
                last = max(last, (grids.DIR / f"{layer}.tif").stat().st_mtime)
            except OSError:
                pass
        if time.time() - last < (600 if name in errors else every):
            continue
        _ran[name] = time.time()
        try:
            fn()
            errors.pop(name, None)
        except Exception as e:
            errors[name] = f"{type(e).__name__}: {e}"
            log.warning("snow %s: %s", name, e)


async def background():
    radar_loop = asyncio.create_task(keep_radar())      # kept in a name: a task nobody holds may be thrown away
    try:
        await keep_snow()
    finally:
        radar_loop.cancel()


async def keep_snow():
    while True:
        try:
            await asyncio.to_thread(refresh)
            await asyncio.to_thread(warm_up, None)
            await asyncio.to_thread(rebuild_ski)
        except Exception as e:
            log.warning("snow: %s", e)
        await asyncio.sleep(300)


@router.get("/status")
def status():
    return {"errors": errors, "fields": field_info(), "open_meteo_calls_today": round(sum(w for _, w in point._calls))}
