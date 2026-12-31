"""Route planner: snap points to trails and roads with a local BRouter, measure the line, save and export it.

  POST   /api/routes/plan             {profile, points:[{lat,lon,straight,name?}]} -> the line, its profile and stats
  POST   /api/routes/import           {gpx} -> {name, profile, points}, not saved
  GET    /api/routes                  saved routes, newest first, with a simplified line
  POST   /api/routes                  {name, profile, points} -> saved route
  GET    /api/routes/{id}             saved route + its plan
  PUT    /api/routes/{id}             any of {name, profile, points}
  DELETE /api/routes/{id}             kept aside for 30 days
  POST   /api/routes/{id}/restore     undo a delete
  POST   /api/routes/{id}/duplicate
  GET    /api/routes/{id}/export.gpx  (or .tcx)
  GET    /api/routes/status           is BRouter up, is the terrain model there
  POST   /api/routes/export.gpx       {name, profile, points} -> the file, nothing saved (or .tcx)
The public map has only status, plan, import and the unsaved export: its saved routes stay in each visitor's browser.

`straight` on a point means: go straight to it from the point before (off-trail); otherwise follow trails.
Saved routes are user data, the only thing in this app that can't be rebuilt. They live in DATA_DIR/routes.sqlite.

The map has no login, so requests that change something go through segments.guard: JSON only, this map's own pages only.
"""
from __future__ import annotations

import atexit
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
import uuid
import xml.etree.ElementTree as ET
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from xml.sax.saxutils import escape

import numpy as np
import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, field_validator

from ..data import DATA_DIR, haversine, simplify
from ..mode import NAME, PUBLIC
from .segments import guard

log = logging.getLogger("track-map")
router = APIRouter()

BROUTER_URL = os.getenv("BROUTER_URL", "http://localhost:17777").rstrip("/")
GEO_DIR = Path(os.getenv("GEO_DIR", "./geo"))

MAX_POINTS = 500
MAX_KM = 300            # straight-line sum between the points
MAX_LEG_KM = 100        # one snapped leg
MAX_SNAP_M = 200        # further than this from any trail is a mistake, not a tap that was a bit off
MAX_ROUTES = 2000
TRASH_DAYS = 30
MAX_BODY = 200_000      # 500 points are about 40 kB
MAX_GPX = 15_000_000
IMPORT_POINTS = 300     # points an imported track is reduced to
PLAN_SECONDS = 45
PLAN_VERSION = 1        # bump when the stored plan changes: saved routes are then measured again when opened

# profile: BRouter profile, extra parameters, GPX/TCX sport
PROFILES = {
    "hike": ("trackmap-foot", {"mode": 0}, "hiking"),
    "run": ("trackmap-foot", {"mode": 1}, "running"),
    "ski": ("trackmap-foot", {"mode": 2}, "backcountry_skiing"),
    "road": ("fastbike", {}, "cycling"),
    "gravel": ("gravel", {"StrictNOBicycleaccess": 1}, "cycling"),
    "mtb": ("mtb", {"StrictNOBicycleaccess": 1}, "cycling"),
}
Profile = Literal["hike", "run", "road", "gravel", "mtb", "ski"]


class RouterDown(Exception):
    pass


# ---------------------------------------------------------------- BRouter: one leg at a time, cached

_legs: OrderedDict[tuple, dict] = OrderedDict()
_legs_lock = threading.Lock()
_pool = ThreadPoolExecutor(4, thread_name_prefix="brouter")   # BRouter runs 4 threads and kills the oldest beyond that

PAVED = {"asphalt", "paved", "concrete", "paving_stones", "sett", "cobblestone", "metal", "bricks", "chipseal"}
GRAVEL = {"gravel", "fine_gravel", "compacted", "unpaved", "pebblestone"}
SURFACES = {   # key: label, in display order
    "paved": "Paved", "gravel": "Gravel or packed dirt", "natural": "Natural: dirt, rock, grass",
    "trail": "Trail, surface not mapped", "track": "Woods road, surface not mapped", "road": "Road, surface not mapped",
    "ferry": "Ferry", "off": "Off-trail",
}


def classify(tags: dict) -> str:
    s, h = tags.get("surface"), tags.get("highway", "")
    if s in PAVED:
        return "paved"
    if s in GRAVEL:
        return "gravel"
    if s:
        return "natural"
    if tags.get("route") == "ferry":
        return "ferry"
    if h in ("path", "footway", "bridleway", "steps", "cycleway", "pedestrian", ""):
        return "trail"
    return "track" if h == "track" else "road"


def parse_leg(body: dict) -> dict:
    f = body["features"][0]
    msgs = f["properties"].get("messages") or [[]]
    surfaces: dict[str, float] = {}
    if len(msgs) > 1:
        di, ti = msgs[0].index("Distance"), msgs[0].index("WayTags")
        for m in msgs[1:]:
            k = classify(dict(t.split("=", 1) for t in m[ti].split() if "=" in t))
            surfaces[k] = surfaces.get(k, 0) + float(m[di])
    coords = [(c[0], c[1], float(c[2]) if len(c) > 2 else math.nan) for c in f["geometry"]["coordinates"]]
    return {"coords": coords, "surfaces": surfaces, "problem": None}


def explain(msg: str) -> str:
    """BRouter's error text -> something a person can act on."""
    if "datafile" in msg:
        return "outside the area with routing data"
    if "not mapped" in msg or "position" in msg:
        return "no usable trail or road near one of these points"
    if "timeout" in msg or "killed" in msg:
        return "this leg took too long: add a point in between"
    return "no connection between these points on trails or roads this activity can use"


def route_leg(profile: str, a: tuple, b: tuple) -> dict:
    """Follow trails and roads from a to b, both (lon, lat)."""
    key = (profile, a, b)
    with _legs_lock:
        if key in _legs:
            _legs.move_to_end(key)
            return _legs[key]
    if haversine(a[1], a[0], b[1], b[0]) > MAX_LEG_KM * 1000:
        return {"problem": f"longer than {round(MAX_LEG_KM / 1.609)} miles ({MAX_LEG_KM} km): add a point in between"}
    name, extra, _ = PROFILES[profile]
    params = {"lonlats": f"{a[0]:.6f},{a[1]:.6f}|{b[0]:.6f},{b[1]:.6f}", "profile": name, "format": "geojson",
              "alternativeidx": 0, "profile:processUnusedTags": 1, **{f"profile:{k}": v for k, v in extra.items()}}
    try:
        r = requests.get(f"{BROUTER_URL}/brouter", params=params, timeout=30)
    except requests.RequestException as e:
        raise RouterDown(str(e)) from e
    if r.status_code >= 500:
        raise RouterDown(f"HTTP {r.status_code}")
    if r.status_code != 200:
        leg = {"problem": explain(r.text)}
    else:
        leg = parse_leg(r.json())
        c = leg["coords"]
        # BRouter snaps to the nearest way however far off it is
        if max(haversine(a[1], a[0], c[0][1], c[0][0]), haversine(b[1], b[0], c[-1][1], c[-1][0])) > MAX_SNAP_M:
            leg = {"problem": f"no usable trail or road within {round(MAX_SNAP_M * 3.281)} ft ({MAX_SNAP_M} m) of one of these points"}
    with _legs_lock:
        _legs[key] = leg
        while len(_legs) > 4000:
            _legs.popitem(last=False)
    return leg


# ---------------------------------------------------------------- elevation

class Dem:
    """GEO_DIR/grid/dem.tif (EPSG:3857, made by the terrain pipeline). Optional."""

    def __init__(self, path: Path):
        self.path, self.lock, self.ds, self.stamp = path, threading.Lock(), None, None

    def _open(self):
        try:
            st = self.path.stat()
        except OSError:
            self.ds = None
            return None
        if self.ds is None or self.stamp != (st.st_mtime, st.st_size):
            import rasterio   # only when there is something to read
            self.ds, self.stamp = rasterio.open(self.path), (st.st_mtime, st.st_size)
        return self.ds

    def close(self) -> None:
        if self.ds is not None:
            self.ds.close()
            self.ds = None

    def available(self) -> bool:
        with self.lock:
            try:
                return self._open() is not None
            except Exception:
                return False

    def sample(self, lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
        """Elevation (m) and terrain slope (degrees) at each point, or None unless every point is covered."""
        with self.lock:
            try:
                ds = self._open()
                return None if ds is None else self._sample(ds, lon, lat)
            except Exception as e:   # being rewritten, or damaged: BRouter's elevations still work
                log.warning("terrain model unreadable: %s", e)
                self.ds = None
                return None

    @staticmethod
    def _sample(ds, lon, lat):
        from rasterio.windows import Window
        R = 6378137.0
        x = np.radians(lon) * R
        y = np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)) * R
        px, t = ds.transform.a, ds.transform
        col, row = (x - t.c) / px - 0.5, (t.f - y) / px - 0.5     # in pixels, from the centre of the first
        if not (col.min() >= 1 and row.min() >= 1 and col.max() < ds.width - 3 and row.max() < ds.height - 3):
            return None
        B, out = 256, np.full((5, len(lon)), np.nan)
        offsets = ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))      # centre, and the neighbours for the slope
        block = (row // B).astype(int) * 100_000 + (col // B).astype(int)
        for b in np.unique(block):
            i = np.flatnonzero(block == b)
            r0, c0 = max(0, int(b // 100_000) * B - 2), max(0, int(b % 100_000) * B - 2)
            a = ds.read(1, window=Window(c0, r0, min(B + 5, ds.width - c0), min(B + 5, ds.height - r0)), masked=True)
            a = a.astype("float64").filled(np.nan)
            for k, (dc, dr) in enumerate(offsets):
                c, r = col[i] + dc - c0, row[i] + dr - r0
                ci, ri = c.astype(int), r.astype(int)
                fc, fr = c - ci, r - ri
                out[k, i] = ((a[ri, ci] * (1 - fc) + a[ri, ci + 1] * fc) * (1 - fr)
                             + (a[ri + 1, ci] * (1 - fc) + a[ri + 1, ci + 1] * fc) * fr)
        if not np.isfinite(out).all():
            return None
        ground = 2 * px * np.cos(np.radians(lat))                 # web mercator metres are longer than real ones
        slope = np.degrees(np.arctan(np.hypot(out[1] - out[2], out[3] - out[4]) / ground))
        return out[0], slope


dem = Dem(GEO_DIR / "grid" / "dem.tif")
atexit.register(dem.close)   # GDAL complains when Python is already half gone


# ---------------------------------------------------------------- geometry and numbers

def cumdist(lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    """Metres along the line at each point."""
    p, l = np.radians(lat), np.radians(lon)
    a = np.sin(np.diff(p) / 2) ** 2 + np.cos(p[:-1]) * np.cos(p[1:]) * np.sin(np.diff(l) / 2) ** 2
    return np.concatenate([[0.0], np.cumsum(2 * 6371008.8 * np.arcsin(np.minimum(1, np.sqrt(a))))])


def densify(coords: list[tuple], gap: float) -> list[tuple]:
    """Add points so that none are more than `gap` m apart (elevation is read at the points)."""
    out = [coords[0]]
    for a, b in zip(coords, coords[1:]):
        n = math.ceil(haversine(a[1], a[0], b[1], b[0]) / gap)
        out += [tuple(a[k] + (b[k] - a[k]) * j / n for k in range(3)) for j in range(1, n)]
        out.append(b)
    return out


def smooth(d: np.ndarray, e: np.ndarray, window: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Even out elevation noise over `window` m. Returns (even distances, elevation there, elevation at d)."""
    n = max(2, min(30_000, int(d[-1] / 10) + 1))
    u = np.linspace(0, d[-1], n)
    v = np.interp(u, d, e)
    k = max(1, int(round(window / (u[1] - u[0] or 1) / 2)))
    if n > 2 * k + 1:
        c = np.concatenate([[0.0], np.cumsum(v)])
        i = np.arange(n)
        k = np.minimum(k, np.minimum(i, n - 1 - i))   # narrower toward the ends, so they keep their height
        v = (c[i + k + 1] - c[i - k]) / (2 * k + 1)
    return u, v, np.interp(d, u, v)


def climb(v: np.ndarray, threshold: float = 3.0) -> tuple[float, float]:
    """Gain and loss, counting a change of direction only once it is larger than `threshold` m."""
    up = down = 0.0
    lo = hi = ref = v[0]
    direction = 0
    for x in v[1:].tolist():
        lo, hi = min(lo, x), max(hi, x)
        if direction >= 0 and hi - x >= threshold:      # was going up, now clearly down
            up, ref, lo, direction = up + hi - ref, hi, x, -1
            hi = x
        elif direction <= 0 and x - lo >= threshold:
            down, ref, hi, direction = down + ref - lo, lo, x, 1
            lo = x
    if direction >= 0:
        up += hi - ref
    if direction <= 0:
        down += ref - lo
    return float(up), float(down)


def steepest(u: np.ndarray, v: np.ndarray, window: float) -> float:
    """Largest rise over run (0.25 = 25 %) over any `window` m of the route."""
    if u[-1] <= 0:
        return 0.0
    k = min(len(u) - 1, max(1, int(round(window / u[1]))))
    return float(np.max(np.abs(v[k:] - v[:-k])) / (u[k] - u[0]))


# Riding: steady power against gravity, rolling resistance and air. (rolling, drag area m2, top speed m/s)
BIKES = {"road": (0.006, 0.35, 50 / 3.6), "gravel": (0.012, 0.40, 40 / 3.6), "mtb": (0.025, 0.50, 25 / 3.6)}
WATTS, MASS = 150, 88
TIME_METHOD = {
    "hike": "Book time used by hiking clubs: 30 minutes per mile plus 30 minutes per 1,000 ft of climb. No breaks.",
    "run": "10 minutes per mile on the flat, with every 100 m of climb counted as 1 km more. No breaks.",
    "ski": "Munter: kilometers plus hundreds of meters climbed or descended, divided by 4 an hour going up or flat and "
           "by 10 an hour skiing down (steeper than 5%). No breaks, transitions or trail breaking.",
    **{k: f"Steady {WATTS} W with {MASS} kg of rider and bike, against gravity, rolling resistance and air; descents "
          f"capped at {round(v[2] * 3.6 / 1.609344)} mph. No stops." for k, v in BIKES.items()},
}


def timing(profile: str, u: np.ndarray, v: np.ndarray, gain: float) -> tuple[np.ndarray, np.ndarray]:
    """Estimated seconds at points along the route: (distance, seconds)."""
    n = max(1, int(round(u[-1] / 100)))                  # pieces of about 100 m, so noise isn't read as climbing
    x = np.linspace(0, u[-1], n + 1)
    dx, dh = np.diff(x), np.diff(np.interp(x, u, v))
    up = np.maximum(dh, 0)
    if profile in ("hike", "run"):
        # climb from the reported gain, spread over the pieces that go up, so the sum matches the formula
        up = up * (gain / up.sum()) if up.sum() > 0 else up
        per_m, per_up = (1800 / 1609.344, 1800 / 304.8) if profile == "hike" else (600 / 1609.344, 6000 / 1609.344)
        dt = dx * per_m + up * per_up
    elif profile == "ski":
        units = dx / 1000 + np.abs(dh) / 100
        dt = units / np.where(dh < -0.05 * dx, 10, 4) * 3600
    else:
        crr, cda, vmax = BIKES[profile]
        force = MASS * 9.81 * (crr + dh / np.maximum(dx, 1e-6))
        lo, hi = np.full(n, 3 / 3.6), np.full(n, vmax)   # slower than 3 km/h is walking the bike
        for _ in range(30):
            mid = (lo + hi) / 2
            ok = (force + 0.6 * cda * mid ** 2) * mid < WATTS
            lo, hi = np.where(ok, mid, lo), np.where(ok, hi, mid)
        dt = dx / lo
    return x, np.concatenate([[0.0], np.cumsum(dt)])


# ---------------------------------------------------------------- the plan

def make_plan(profile: str, points: list[dict]) -> dict:
    pos = [(round(p["lon"], 6), round(p["lat"], 6)) for p in points]
    n = len(pos)
    total = sum(haversine(a[1], a[0], b[1], b[0]) for a, b in zip(pos, pos[1:]))
    if total > MAX_KM * 1000:
        raise HTTPException(422, f"Routes can be up to {round(MAX_KM / 1.609)} miles ({MAX_KM} km)")
    legs: list[dict | None] = [None] * n                  # legs[i] goes from point i-1 to i
    deadline = time.monotonic() + PLAN_SECONDS
    jobs = {i: _pool.submit(route_leg, profile, pos[i - 1], pos[i])
            for i in range(1, n) if not points[i]["straight"] and pos[i] != pos[i - 1]}
    try:
        for i, j in jobs.items():
            legs[i] = j.result(timeout=max(0.1, deadline - time.monotonic()))
    except RouterDown as e:
        raise HTTPException(503, "The trail router isn't answering. Off-trail segments still work.") from e
    except FutureTimeout:
        raise HTTPException(504, "This took too long. Add the points a few at a time.") from None
    finally:
        for j in jobs.values():
            j.cancel()

    # A point that a trail leg touches sits on the trail; straight legs start and end there too.
    snapped = list(pos)
    for i in range(1, n):
        if legs[i] and not legs[i]["problem"]:
            snapped[i] = legs[i]["coords"][-1][:2]
    for i in range(1, n):
        if legs[i] and not legs[i]["problem"]:
            snapped[i - 1] = legs[i]["coords"][0][:2]

    gap = max(20.0, total / 6000)
    coords: list[tuple] = []
    out_legs, surfaces = [], {}
    for i in range(1, n):
        leg = legs[i]
        followed = leg is not None and not leg["problem"]
        if followed:
            part = leg["coords"]
            for k, m in leg["surfaces"].items():
                surfaces[k] = surfaces.get(k, 0) + m
        else:
            a, b = snapped[i - 1], snapped[i]
            part = [(*a, math.nan), (*b, math.nan)]
            surfaces["off"] = surfaces.get("off", 0) + haversine(a[1], a[0], b[1], b[0])
        part = densify(part, gap)
        if coords and coords[-1][:2] == part[0][:2]:
            part = part[1:]
        start = max(0, len(coords) - 1)
        coords += part
        out_legs.append({"start": start, "end": len(coords) - 1, "straight": not followed,
                         "problem": leg["problem"] if leg else None})
    if len(coords) < 2:
        coords = [(*pos[0], math.nan)] * 2
    lon, lat, e = (np.array([c[k] for c in coords], dtype="float64") for k in range(3))
    d = cumdist(lon, lat)

    source, slope, window = None, None, 100
    got = dem.sample(lon, lat)
    if got:
        (e, slope), source, window = got, "dem", 50
    elif np.isfinite(e).all():
        source = "brouter"
    stats = {"distance": round(float(d[-1]), 1), "gain": None, "loss": None, "min_ele": None, "max_ele": None,
             "steepest": None, "steepest_over": window, "time": None, "terrain_max": None, "terrain_over30": None}
    if source:
        u, v, e = smooth(d, e, 50 if source == "dem" else 100)
        gain, loss = climb(v)
        stats.update(gain=round(gain), loss=round(loss), min_ele=round(float(v.min())), max_ele=round(float(v.max())),
                     steepest=round(steepest(u, v, window), 3), time=round(float(timing(profile, u, v, gain)[1][-1])))
    if slope is not None:
        step = (np.diff(d, prepend=0) + np.diff(d, append=d[-1])) / 2          # metres each point stands for
        stats.update(terrain_max=round(float(slope.max())), terrain_over30=round(float(step[slope >= 30].sum())))
    total_s = sum(surfaces.values()) or 1
    return {
        "v": PLAN_VERSION, "profile": profile,
        "points": [{**p, "at": list(s)} for p, s in zip(points, snapped)],
        "track": {"lon": lon.round(6).tolist(), "lat": lat.round(6).tolist(), "d": d.round(1).tolist(),
                  "e": e.round(1).tolist() if source else None, "slope": slope.round().astype(int).tolist() if slope is not None else None},
        "legs": out_legs, "stats": stats, "elevation": source,
        "time_method": TIME_METHOD[profile],
        "surfaces": [{"key": k, "label": label, "m": round(surfaces[k]), "share": round(surfaces[k] / total_s, 3)}
                     for k, label in SURFACES.items() if surfaces.get(k)],
        "bbox": [float(lon.min()), float(lat.min()), float(lon.max()), float(lat.max())],
    }


# ---------------------------------------------------------------- GPX in, GPX and TCX out

def local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def parse_gpx(text: str) -> dict:
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.I):      # no GPX needs these; they are how XML bombs are made
        raise HTTPException(422, "This isn't a plain GPX file")
    try:
        root = ET.fromstring(text.lstrip("\ufeff \r\n\t"))
    except (ET.ParseError, ValueError):
        raise HTTPException(422, "This file isn't valid XML") from None
    if local(root.tag) != "gpx":
        raise HTTPException(422, "This isn't a GPX file")

    def pts(el, tag):
        out = []
        for x in el.iter():
            if local(x.tag) == tag:
                try:
                    lat, lon = float(x.get("lat")), float(x.get("lon"))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(lat) and math.isfinite(lon) and abs(lat) <= 85 and abs(lon) <= 180:
                    if not out or out[-1] != (lon, lat):
                        out.append((lon, lat))
        return out

    found = [(pts(el, t), el) for kind, t in (("trk", "trkpt"), ("rte", "rtept")) for el in root if local(el.tag) == kind]
    found = [f for f in found if len(f[0]) > 1]
    if not found:
        raise HTTPException(422, "No track or route with at least two points in this file")
    tracks = [f for f in found if local(f[1].tag) == "trk"] or found
    coords, el = max(tracks, key=lambda f: len(f[0]))
    child = {local(c.tag): (c.text or "").strip() for c in el}
    meta = next((c.text for m in root if local(m.tag) == "metadata" for c in m if local(c.tag) == "name"), None)
    points, tol = reduce_track(coords)
    return {"name": clean_name(child.get("name") or meta or "Imported route"), "profile": guess_profile(child.get("type", "")),
            "points": points, "tolerance": tol, "tracks": len(tracks), "original_points": len(coords)}


def reduce_track(coords: list[tuple], limit: int = IMPORT_POINTS) -> tuple[list[dict], float]:
    """A recorded line as straight segments: the fewest points that stay within a few metres of it."""
    if len(coords) > 40_000:
        step = len(coords) / 40_000
        coords = [coords[int(i * step)] for i in range(40_000)] + [coords[-1]]
    tol = 3.0
    kept = [coords[i] for i in simplify(coords, tol)]
    while len(kept) > limit:
        tol *= 1.5
        kept = [kept[i] for i in simplify(kept, tol)]
    return [{"lat": round(c[1], 6), "lon": round(c[0], 6), "straight": i > 0} for i, c in enumerate(kept)], round(tol, 1)


def guess_profile(kind: str) -> str:
    k = kind.lower()
    for words, p in ((("ski", "snow"), "ski"), (("mountain_bik", "mtb"), "mtb"), (("gravel",), "gravel"),
                     (("cycl", "bik", "ride"), "road"), (("run",), "run")):
        if any(w in k for w in words):
            return p
    return "hike"


def clean_name(s: str) -> str:
    """Printable, on one line, at most 100 characters."""
    s = "".join(c if c.isprintable() else " " for c in str(s))
    return " ".join(s.split())[:100]


def export_track(plan: dict) -> list[tuple]:
    """(lon, lat, ele, distance) to write to a file: within 2 m of the line, at most 100 m apart, at most ~5000."""
    t = plan["track"]
    coords = list(zip(t["lon"], t["lat"]))
    tol = 2.0
    while len(keep := simplify(coords, tol)) > 4000:
        tol *= 2
    gap, idx = max(100.0, t["d"][-1] / 1000), [0]
    keep_set = set(keep)
    for i in range(1, len(coords)):
        if i in keep_set or t["d"][i] - t["d"][idx[-1]] >= gap:
            idx.append(i)
    return [(*coords[i], t["e"][i] if t["e"] else None, t["d"][i]) for i in idx]


def high_point(pts: list[tuple]) -> int | None:
    """Index of the top, when there is one worth marking: not at the start or end, 50 m or more above both."""
    if any(p[2] is None for p in pts):
        return None
    i = max(range(len(pts)), key=lambda k: pts[k][2])
    return i if pts[i][2] - max(pts[0][2], pts[-1][2]) >= 50 else None


def to_gpx(name: str, profile: str, plan: dict) -> str:
    pts, n = export_track(plan), escape(name)
    ele = lambda p: "" if p[2] is None else f"<ele>{p[2]:.1f}</ele>"
    marks = [(0, "Start")] + ([(h, "High point")] if (h := high_point(pts)) is not None else []) + [(len(pts) - 1, "Finish")]
    wpts = "".join(f'  <wpt lat="{pts[i][1]:.6f}" lon="{pts[i][0]:.6f}">{ele(pts[i])}<name>{label}</name></wpt>\n' for i, label in marks)
    trk = "".join(f'      <trkpt lat="{p[1]:.6f}" lon="{p[0]:.6f}">{ele(p)}</trkpt>\n' for p in pts)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="{escape(NAME, {chr(34): '&quot;'})}" xmlns="http://www.topografix.com/GPX/1/1" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.topografix.com/GPX/1/1 http://www.topografix.com/GPX/1/1/gpx.xsd">
  <metadata><name>{n}</name><copyright author="OpenStreetMap contributors"><license>https://www.openstreetmap.org/copyright</license></copyright></metadata>
{wpts}  <trk>
    <name>{n}</name>
    <type>{PROFILES[profile][2]}</type>
    <trkseg>
{trk}    </trkseg>
  </trk>
</gpx>
"""


def to_tcx(name: str, profile: str, plan: dict) -> str:
    """A Garmin course. Times are the estimate, counted from an arbitrary date: they set the virtual partner's pace."""
    pts = export_track(plan)
    u = np.array(plan["track"]["d"])
    if plan["track"]["e"]:
        x, t = timing(profile, u, np.array(plan["track"]["e"]), plan["stats"]["gain"])
        secs = np.interp([p[3] for p in pts], x, t)
    else:   # no elevation, so no estimate: a steady 1 m/s
        secs = np.array([p[3] for p in pts])
    stamp = lambda s: datetime.fromtimestamp(1577836800 + round(float(s)), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    where = lambda p: f"<LatitudeDegrees>{p[1]:.6f}</LatitudeDegrees><LongitudeDegrees>{p[0]:.6f}</LongitudeDegrees>"
    alt = lambda p: "" if p[2] is None else f"<AltitudeMeters>{p[2]:.1f}</AltitudeMeters>"
    trk = "".join(f"        <Trackpoint><Time>{stamp(s)}</Time><Position>{where(p)}</Position>{alt(p)}"
                  f"<DistanceMeters>{p[3]:.1f}</DistanceMeters></Trackpoint>\n" for p, s in zip(pts, secs))
    h = high_point(pts)
    top = "" if h is None else (f"      <CoursePoint><Name>High point</Name><Time>{stamp(secs[h])}</Time>"
                                f"<Position>{where(pts[h])}</Position>{alt(pts[h])}<PointType>Summit</PointType></CoursePoint>\n")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
  <Courses>
    <Course>
      <Name>{escape(name[:15].strip())}</Name>
      <Lap>
        <TotalTimeSeconds>{float(secs[-1]):.1f}</TotalTimeSeconds><DistanceMeters>{pts[-1][3]:.1f}</DistanceMeters>
        <BeginPosition>{where(pts[0])}</BeginPosition><EndPosition>{where(pts[-1])}</EndPosition>
        <Intensity>Active</Intensity>
      </Lap>
      <Track>
{trk}      </Track>
{top}    </Course>
  </Courses>
</TrainingCenterDatabase>
"""


# ---------------------------------------------------------------- saved routes

@contextmanager
def db():
    """A short connection per request; commits unless something fails. Plain rollback journal, so that one file is
    the whole database and copying it is a backup."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(DATA_DIR / "routes.sqlite", timeout=10)
    except (OSError, sqlite3.OperationalError) as e:
        log.error("can't open %s: %s", DATA_DIR / "routes.sqlite", e)
        raise HTTPException(503, "The folder for saved routes can't be written to") from e
    try:
        c.row_factory = sqlite3.Row
        columns = ("id TEXT PRIMARY KEY, name TEXT NOT NULL, profile TEXT NOT NULL, points TEXT NOT NULL, plan BLOB NOT NULL, "
                   "line TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL")
        c.execute(f"CREATE TABLE IF NOT EXISTS routes ({columns})")
        c.execute(f"CREATE TABLE IF NOT EXISTS deleted ({columns}, deleted REAL NOT NULL)")
        with c:
            yield c
    finally:
        c.close()


pack = lambda plan: zlib.compress(json.dumps(plan, separators=(",", ":")).encode())
unpack = lambda blob: json.loads(zlib.decompress(blob))


def outline(plan: dict) -> str:
    """What the list needs without opening the plan."""
    t = plan["track"]
    coords = list(zip(t["lon"], t["lat"]))
    s = plan["stats"]
    return json.dumps({"line": [[round(coords[i][0], 5), round(coords[i][1], 5)] for i in simplify(coords, 10)],
                       "stats": {k: s[k] for k in ("distance", "gain", "time")}, "bbox": plan["bbox"]})


def row(c, rid: str) -> sqlite3.Row:
    r = c.execute("SELECT * FROM routes WHERE id = ?", (rid,)).fetchone()
    if r is None:
        raise HTTPException(404, "No such route")
    return r


def entry(r) -> dict:
    return {k: r[k] for k in ("id", "name", "profile", "created", "updated")} | json.loads(r["line"])


def full(r) -> dict:
    return entry(r) | {"points": json.loads(r["points"]), "plan": unpack(r["plan"])}


def insert(name: str, profile: str, points: list[dict], plan: dict) -> dict:
    now = time.time()
    with db() as c:
        if c.execute("SELECT count(*) FROM routes").fetchone()[0] >= MAX_ROUTES:
            raise HTTPException(409, f"There are already {MAX_ROUTES} saved routes: delete some first")
        rid = uuid.uuid4().hex
        c.execute("INSERT INTO routes VALUES (?,?,?,?,?,?,?,?)",
                  (rid, name, profile, json.dumps(points), pack(plan), outline(plan), now, now))
        return full(row(c, rid))


def outdated(plan: dict) -> bool:
    return (plan.get("v") != PLAN_VERSION or any(g["problem"] for g in plan["legs"])
            or (plan["elevation"] != "dem" and dem.available()))


def load(rid: str) -> dict:
    """A saved route. Measured again first if the plan is from an older version or before the terrain model existed."""
    with db() as c:
        got = full(row(c, rid))
    if outdated(got["plan"]):
        try:
            plan = make_plan(got["profile"], got["points"])
        except HTTPException:
            return got
        if plan != got["plan"]:
            with db() as c:   # unless it was edited meanwhile
                c.execute("UPDATE routes SET plan = ?, line = ? WHERE id = ? AND updated = ?",
                          (pack(plan), outline(plan), rid, got["updated"]))
                got = full(row(c, rid))
    return got


# ---------------------------------------------------------------- requests

class Point(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)
    lat: Annotated[float, Field(ge=-85, le=85)]
    lon: Annotated[float, Field(ge=-180, le=180)]
    straight: StrictBool = False
    name: Annotated[str, Field(max_length=400)] | None = None     # from the place search


Points = Annotated[list[Point], Field(min_length=2, max_length=MAX_POINTS)]


class PlanIn(BaseModel):
    profile: Profile
    points: Points


class Named(BaseModel):
    @field_validator("name", check_fields=False)
    @classmethod
    def tidy(cls, v):
        if v is None or not (v := clean_name(v)):
            raise ValueError("needs a name")
        return v


class RouteIn(PlanIn, Named):
    name: Annotated[str, Field(max_length=400)]


class RouteEdit(Named):
    name: Annotated[str, Field(max_length=400)] | None = None
    profile: Profile | None = None
    points: Points | None = None


class GpxIn(BaseModel):
    gpx: str


async def read(req: Request, model: type[BaseModel], limit: int = MAX_BODY):
    guard(req)
    size = req.headers.get("content-length", "0")
    if not size.isdigit() or int(size) > limit:
        raise HTTPException(413, "Too large")
    body = bytearray()
    async for chunk in req.stream():   # counted here too: Content-Length is optional
        body += chunk
        if len(body) > limit:
            raise HTTPException(413, "Too large")
    try:
        return model.model_validate_json(bytes(body))
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(x) for x in first["loc"])
        raise HTTPException(422, f"{where}: {first['msg']}" if where else first["msg"]) from None


def dump(points: list[Point]) -> list[dict]:
    out = []
    for i, p in enumerate(points):
        out.append({"lat": p.lat, "lon": p.lon, "straight": p.straight and i > 0})
        if name := clean_name(p.name or ""):
            out[-1]["name"] = name
    return out


NO_CACHE = {"Cache-Control": "no-cache"}


@router.get("/routes/status")
def route_status():
    try:
        up = requests.get(f"{BROUTER_URL}/robots.txt", timeout=3).status_code == 200
    except requests.RequestException:
        up = False
    return JSONResponse({"router": up, "terrain": dem.available()}, headers=NO_CACHE)


@router.post("/routes/plan")
async def plan_route(req: Request):
    b = await read(req, PlanIn)
    return await run_in_threadpool(make_plan, b.profile, dump(b.points))


@router.post("/routes/import")
async def import_gpx(req: Request):
    b = await read(req, GpxIn, MAX_GPX)
    return await run_in_threadpool(parse_gpx, b.gpx)


@router.get("/routes")
def list_routes():
    with db() as c:
        rows = c.execute("SELECT id, name, profile, line, created, updated FROM routes ORDER BY updated DESC").fetchall()
    return JSONResponse([entry(r) for r in rows], headers=NO_CACHE)


@router.post("/routes", status_code=201)
async def create_route(req: Request):
    b = await read(req, RouteIn)
    points = dump(b.points)
    return await run_in_threadpool(lambda: insert(b.name, b.profile, points, make_plan(b.profile, points)))


@router.get("/routes/{rid}")
def get_route(rid: str):
    return JSONResponse(load(rid), headers=NO_CACHE)


@router.put("/routes/{rid}")
async def edit_route(rid: str, req: Request):
    b = await read(req, RouteEdit)

    def work():
        with db() as c:
            old = row(c, rid)
        name, profile = b.name or old["name"], b.profile or old["profile"]
        points = dump(b.points) if b.points else json.loads(old["points"])
        same = profile == old["profile"] and points == json.loads(old["points"])
        plan = unpack(old["plan"]) if same else make_plan(profile, points)
        with db() as c:
            c.execute("UPDATE routes SET name=?, profile=?, points=?, plan=?, line=?, updated=? WHERE id=?",
                      (name, profile, json.dumps(points), pack(plan), outline(plan), time.time(), rid))
            return full(row(c, rid))
    return await run_in_threadpool(work)


@router.delete("/routes/{rid}")
def delete_route(rid: str, req: Request):
    guard(req)
    with db() as c:
        row(c, rid)
        c.execute("DELETE FROM deleted WHERE id = ? OR deleted < ?", (rid, time.time() - TRASH_DAYS * 86400))
        c.execute("INSERT INTO deleted SELECT *, ? FROM routes WHERE id = ?", (time.time(), rid))
        c.execute("DELETE FROM routes WHERE id = ?", (rid,))
    return {"deleted": rid}


@router.post("/routes/{rid}/restore")
def restore_route(rid: str, req: Request):
    guard(req)
    with db() as c:
        c.execute("INSERT OR IGNORE INTO routes SELECT id, name, profile, points, plan, line, created, updated FROM deleted WHERE id = ?", (rid,))
        c.execute("DELETE FROM deleted WHERE id = ?", (rid,))
        return entry(row(c, rid))


@router.post("/routes/{rid}/duplicate", status_code=201)
def duplicate_route(rid: str, req: Request):
    guard(req)
    with db() as c:
        r = full(row(c, rid))
    return insert(clean_name(r["name"][:93] + " (copy)"), r["profile"], r["points"], r["plan"])


@router.post("/routes/export.{kind}")
async def export_unsaved(kind: Literal["gpx", "tcx"], req: Request):
    """A route that is not saved here (the public map keeps them in the browser): planned again, then written out."""
    b = await read(req, RouteIn)
    plan = await run_in_threadpool(make_plan, b.profile, dump(b.points))
    body = (to_gpx if kind == "gpx" else to_tcx)(b.name, b.profile, plan)
    file = re.sub(r"[^A-Za-z0-9]+", "-", b.name).strip("-").lower()[:60] or "route"
    return Response(body, media_type=f"application/{'gpx+xml' if kind == 'gpx' else 'vnd.garmin.tcx+xml'}",
                    headers={"Content-Disposition": f'attachment; filename="{file}.{kind}"', **NO_CACHE})


@router.get("/routes/{rid}/export.{kind}")
def export_route(rid: str, kind: Literal["gpx", "tcx"]):
    r = load(rid)
    body = (to_gpx if kind == "gpx" else to_tcx)(r["name"], r["profile"], r["plan"])
    file = re.sub(r"[^A-Za-z0-9]+", "-", r["name"]).strip("-").lower()[:60] or "route"
    return Response(body, media_type=f"application/{'gpx+xml' if kind == 'gpx' else 'vnd.garmin.tcx+xml'}",
                    headers={"Content-Disposition": f'attachment; filename="{file}.{kind}"', **NO_CACHE})


if PUBLIC:   # nothing stored on the server for visitors: planning, import and the unsaved export only
    STATELESS = {"/routes/status", "/routes/plan", "/routes/import", "/routes/export.{kind}"}
    router.routes = [r for r in router.routes if getattr(r, "path", None) in STATELESS and (r.path != "/routes/export.{kind}" or "POST" in r.methods)]
