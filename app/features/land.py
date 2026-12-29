"""Forest, land access, trails and parking. Everything is read from files made by pipeline/land_*.py (GEO_DIR/land, GEO_DIR/grid).

  GET /api/land/info                             layers available, classes, vintages, credits
  GET /api/land/point?lat&lon                    whose land, forest, openness, notices, nearest parking/trail/road
  GET /api/land/trail?lat&lon&reach&roads        the whole trail or ski run at a click: line, length, climb, profile
  GET /api/land/tiles/{layer}/{z}/{x}/{y}.png    raster overlays
  GET /api/land/mvt/{layer}/{z}/{x}/{y}.pbf      vector tiles: trails, ski, parking, notices

For the spot finder (all take and return plain arrays/dicts; distances are metres on the ground):
  sample_points(lats, lons, layers=None)  sample_line(coords, step=20)  sample_polygon(ring_or_geometry)
  owner(lat, lon)   nearest(layer, lat, lon, kinds=None, radius=8000, limit=1)   nearest_parking(lat, lon)   notices(lat, lon)
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
import rasterio
import shapely
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.windows import Window, from_bounds

from ..area import REGION
from .. import pictures

router = APIRouter(prefix="/land")
GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
GRID, DB = GEO / "grid", GEO / "land" / "land.sqlite"
R = 6378137.0
HALF = math.pi * R
_local = threading.local()

ACCESS = {1: "Public land, open", 2: "Private or conserved land with public access", 3: "Restricted, closed, or no public access on record",
          4: "Private or unknown: check for posting, ask the owner"}
LAND_TYPE = {1: "Federal", 2: "State forest or park", 3: "Wildlife area or refuge", 4: "Town", 5: "Conservation group", 6: "Private with an easement"}
FOREST = {1: "Hardwood", 2: "Mixed", 3: "Softwood", 4: "Young growth or brush", 5: "Open ground", 6: "Built", 7: "Water", 8: "Wetland"}
# name: what sample_* return for it. Values equal to the file's nodata come back as NaN.
LAYERS = {
    "openness": "0-1 skiable openness with no leaves on the trees (1 = open ground)", "openness_src": "1 = from lidar, 2 = estimated from satellite",
    "canopy": "% tree canopy cover", "canopy_height": "metres", "forest_type": "class, see FOREST", "loss_year": "year of tree cover loss (cut, blowdown), 0 = none since 2001",
    "access": "class, see ACCESS", "land_type": "class, see LAND_TYPE", "road_distance": "metres to a ploughed public road",
    "parking_distance": "metres to plausible winter parking", "land_flags": "bits, see pipeline/land_store.py",
}
CLASSES = {"access", "land_type", "forest_type", "openness_src", "loss_year", "land_flags"}


# ------------------------------------------------------------ rasters
def _raster(name: str):
    """This thread's open dataset (rasterio datasets are not thread-safe), reopened when the file is replaced. None if missing."""
    p = GRID / f"{name}.tif"
    try:
        stamp = p.stat().st_mtime_ns
    except OSError:
        return None
    cache = _local.__dict__.setdefault("rasters", {})
    if cache.get(name, (0,))[0] != stamp:
        cache[name] = (stamp, rasterio.open(p))
    return cache[name][1]


def available() -> list[str]:
    return [n for n in LAYERS if (GRID / f"{n}.tif").exists()]


def to_merc(lon, lat):
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    return np.radians(lon) * R, np.log(np.tan(np.pi / 4 + np.radians(np.clip(lat, -85, 85)) / 2)) * R


def to_lonlat(x, y):
    return math.degrees(x / R), math.degrees(2 * math.atan(math.exp(y / R)) - math.pi / 2)


def ground(lat: float) -> float:
    """Ground metres per EPSG:3857 metre."""
    return math.cos(math.radians(lat))


def _values(a, ds):
    a = a.astype("f4")
    if ds.nodata is not None:
        a[a == ds.nodata] = np.nan
    return a


def sample_points(lats, lons, layers=None) -> dict[str, np.ndarray]:
    """Values at points, NaN where there is no data or the layer is missing. Reads each 512-pixel block once."""
    x, y = to_merc(np.atleast_1d(lons), np.atleast_1d(lats))
    out = {}
    for name in layers or LAYERS:
        v = np.full(len(x), np.nan, "f4")
        out[name] = v
        ds = _raster(name)
        if ds is None:
            continue
        c, r = np.floor((x - ds.transform.c) / 10).astype(int), np.floor((ds.transform.f - y) / 10).astype(int)
        ok = np.nonzero((c >= 0) & (r >= 0) & (c < ds.width) & (r < ds.height))[0]
        block = (r[ok] >> 9) * 10000 + (c[ok] >> 9)
        for b in np.unique(block):
            i = ok[block == b]
            r0, c0 = (b // 10000) << 9, (b % 10000) << 9
            a = _values(ds.read(1, window=Window(c0, r0, min(512, ds.width - c0), min(512, ds.height - r0))), ds)
            v[i] = a[r[i] - r0, c[i] - c0]
    return out


def sample_line(coords, step: float = 20, layers=None) -> dict[str, np.ndarray]:
    """Values every `step` ground metres along [[lon, lat], ...], plus "distance" along it."""
    x, y = to_merc(*np.asarray(coords, float).T[:2])
    k = ground(float(np.mean([c[1] for c in coords])))
    d = np.concatenate(([0], np.cumsum(np.hypot(np.diff(x), np.diff(y)) * k)))
    at = np.linspace(0, d[-1], max(2, int(d[-1] / step) + 1))
    px, py = np.interp(at, d, x), np.interp(at, d, y)
    ll = np.array([to_lonlat(a, b) for a, b in zip(px, py)])
    return {"distance": at, **sample_points(ll[:, 1], ll[:, 0], layers)}


def sample_polygon(geom, layers=None) -> dict:
    """Summary inside a lon/lat shapely geometry, GeoJSON geometry or ring of [lon, lat].
    Numbers: {"mean", "p10", "p50", "p90"}; classes: {class: share}; "cells" = grid cells with data."""
    if isinstance(geom, dict):
        geom = shapely.geometry.shape(geom)
    elif not isinstance(geom, shapely.Geometry):
        geom = shapely.Polygon(geom)
    g = shapely.transform(geom, lambda a: np.column_stack(to_merc(a[:, 0], a[:, 1])))
    out = {}
    for name in layers or LAYERS:
        ds = _raster(name)
        out[name] = None
        if ds is None:
            continue
        a, mask = _window(ds, g)
        if a is None:
            continue
        v = a[mask & np.isfinite(a)]
        if not len(v):
            continue
        if name in CLASSES:
            u, n = np.unique(v, return_counts=True)
            out[name] = {"cells": len(v), **{int(k): round(float(m / len(v)), 4) for k, m in zip(u, n)}}
        else:
            q = np.percentile(v, [10, 50, 90])
            out[name] = {"cells": len(v), "mean": float(v.mean()), "p10": float(q[0]), "p50": float(q[1]), "p90": float(q[2])}
    return out


def _window(ds, g):
    b = g.bounds
    c0, r0 = max(0, int((b[0] - ds.transform.c) // 10)), max(0, int((ds.transform.f - b[3]) // 10))
    c1, r1 = min(ds.width, int((b[2] - ds.transform.c) // 10) + 1), min(ds.height, int((ds.transform.f - b[1]) // 10) + 1)
    if c1 <= c0 or r1 <= r0:
        return None, None
    w = Window(c0, r0, c1 - c0, r1 - r0)
    mask = rasterize([g], out_shape=(r1 - r0, c1 - c0), transform=ds.window_transform(w), dtype="uint8", all_touched=g.area < 1000).astype(bool)
    return _values(ds.read(1, window=w), ds), mask


# ------------------------------------------------------------ vectors
def _db():
    try:
        stamp = DB.stat().st_mtime_ns
    except OSError:
        return None
    if getattr(_local, "db", (0,))[0] != stamp:
        _local.db = (stamp, sqlite3.connect(f"file:{DB}?mode=ro", uri=True))
    return _local.db[1]


def features(layers, box, kinds=None):
    """(layer, kind, name, attrs, geometry in EPSG:3857) whose bounding boxes touch box."""
    db = _db()
    if db is None:
        return []
    ls = (layers,) if isinstance(layers, str) else tuple(layers)
    q = ("SELECT f.layer, f.kind, f.name, f.attrs, f.wkb FROM box b JOIN feat f ON f.id = b.id WHERE b.x1 >= ? AND b.x0 <= ? AND b.y1 >= ? AND b.y0 <= ? "
         f"AND b.layer IN ({','.join('?' * len(ls))})")
    a = [box[0], box[2], box[1], box[3], *ls]
    if kinds:
        q += f" AND f.kind IN ({','.join('?' * len(kinds))})"
        a += kinds
    return [(l, k, n, json.loads(t), shapely.from_wkb(w)) for l, k, n, t, w in db.execute(q, a)]


def nearest(layer, lat: float, lon: float, kinds=None, radius: float = 8000, limit: int = 1, keep=None) -> list[dict]:
    """The closest features: [{"distance_m", "layer", "kind", "name", "lat", "lon" (closest point), **attrs}], one per name."""
    x, y = (float(v) for v in to_merc(lon, lat))
    k, p = ground(lat), shapely.Point(x, y)
    r = 400.0
    while True:   # widen the search until there are enough
        m = r / k
        found = sorted(((p.distance(g) * k, l, kd, n, a, g) for l, kd, n, a, g in features(layer, (x - m, y - m, x + m, y + m), kinds) if keep is None or keep(kd, a)), key=lambda t: t[0])
        out, seen = [], set()
        for d, l, kd, n, a, g in found:
            if d > min(r, radius) or (n and (l, n) in seen):
                continue
            seen.add((l, n))
            q = shapely.shortest_line(p, g).coords[-1]
            lo, la = to_lonlat(*q)
            out.append({**a, "distance_m": round(d), "layer": l, "kind": kd, "name": n, "lat": round(la, 6), "lon": round(lo, 6)})
        if len(out) >= limit or r >= radius:
            return out[:limit]
        r = min(r * 2.5, radius)


def good_parking(_kind, a) -> bool:
    return a.get("quality") in (1, 2) and a.get("winter") in ("yes", "likely")


def nearest_parking(lat, lon, limit=1, radius=15000) -> list[dict]:
    """Trailhead and public-land lots beside a ploughed road. Nobody has checked that the lot itself is ploughed."""
    return nearest("parking", lat, lon, radius=radius, limit=limit, keep=good_parking)


def owner(lat: float, lon: float) -> dict:
    """Whose land, as far as the public-land records say: {"access", "access_label", "units": [...most specific first]}"""
    x, y = (float(v) for v in to_merc(lon, lat))
    p = shapely.Point(x, y)
    units, seen = [], set()
    for _, kind, name, a, g in features("land", (x, y, x, y)):
        key = (name, a.get("interest"), a.get("access_note"))
        if key in seen or not g.covers(p):
            continue
        seen.add(key)
        units.append({"name": name, "kind": kind, "type": LAND_TYPE.get(a["typ"]), **{k: a.get(k) for k in ("holder", "interest", "designation", "access_note", "src")}, "owned": a["fee"], "class": a["cls"]})
    units.sort(key=lambda u: (not u["owned"], u["class"]))
    c = sample_points([lat], [lon], ["access"])["access"][0]
    c = int(c) if np.isfinite(c) else None
    return {"access": c, "access_label": ACCESS.get(c, "No land records here"), "units": units}


def notices(lat: float, lon: float) -> list[dict]:
    x, y = (float(v) for v in to_merc(lon, lat))
    p, out = shapely.Point(x, y), {}
    for layer, kind, name, a, g in features(("notice", "resort"), (x, y, x, y)):
        if g.covers(p):
            out[kind, name] = {"kind": kind, "name": name, "note": a.get("note") or "Ski area: check its uphill travel policy before skinning, and stay off closed or groomed terrain."}
    return list(out.values())


def meta() -> dict:
    db = _db()
    return {k: json.loads(v) for k, v in db.execute("SELECT key, value FROM meta")} if db else {}


def vintages() -> dict:
    """{layer: {"source", "vintage", ...}} from the rasters' own tags."""
    return {n: {k: v for k, v in _raster(n).tags().items() if k != "AREA_OR_POINT"} for n in available()}


# ------------------------------------------------------------ API
def point(lat: float, lon: float) -> dict:
    v = {k: (None if not np.isfinite(a[0]) else round(float(a[0]), 2)) for k, a in sample_points([lat], [lon]).items()}
    as_int = lambda k: None if v[k] is None else int(v[k])
    tr = nearest(("trail", "route"), lat, lon, kinds=("path", "track", "bridleway", "hiking", "ski", "catamount"), radius=5000, limit=1,
                 keep=lambda k, a: a.get("access") not in ("no", "private"))
    ski = nearest("piste", lat, lon, kinds=("skitour", "glade", "backcountry", "downhill"), radius=5000)
    road = nearest(("road_vt", "road_nh"), lat, lon, kinds=("road",), radius=8000)
    return {
        "lat": lat, "lon": lon, "land": owner(lat, lon), "notices": notices(lat, lon),
        "forest": {"type": FOREST.get(as_int("forest_type")), "type_class": as_int("forest_type"), "canopy_pct": as_int("canopy"), "height_m": v["canopy_height"],
                   "openness": v["openness"], "openness_from": {1: "lidar", 2: "satellite estimate"}.get(as_int("openness_src")),
                   "cut_year": as_int("loss_year") or None},
        "parking": (nearest_parking(lat, lon) or [None])[0], "trail": (tr or [None])[0], "ski": (ski or [None])[0], "road": (road or [None])[0],
        "distances_m": {"road": as_int("road_distance"), "parking": as_int("parking_distance")},
        "vintage": {n: t.get("vintage") or t.get("source") for n, t in vintages().items()},
    }


@router.get("/point")
def api_point(lat: float = Query(ge=REGION[1] - .05, le=46), lon: float = Query(ge=-74.5, le=-70)):
    if _db() is None:
        raise HTTPException(503, "Land data has not been built yet")
    return point(lat, lon)


# ------------------------------------------------------------ one trail
PATHS = ("path", "footway", "bridleway", "steps")
RUNS = ("downhill", "glade", "nordic", "skitour", "backcountry")
EDGE = (REGION[0] - .049, REGION[1] - .049, REGION[2] + .049, REGION[3] + .049)   # the trail data is cut off here (pipeline/land_osm.py PAD: 0.05 degrees wider than REGION)
JOIN = 30   # m: pieces of one trail that end this close together belong together (road crossings, sloppy mapping)


def _is_line(g) -> bool:
    return g.geom_type in ("LineString", "MultiLineString")


def _whole(layer, name, start, k) -> list:
    """Every piece with this name that connects to start, piece by piece ("Loop Trail" exists in many towns)."""
    pad, got, todo = JOIN / k, {shapely.to_wkb(start): start}, [start]
    while todo:
        g = todo.pop()
        b = g.bounds
        for _, _, n, _, h in features(layer, (b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad)):
            w = shapely.to_wkb(h)
            if n == name and w not in got and _is_line(h) and g.distance(h) <= pad:
                got[w] = h
                todo.append(h)
    return list(got.values())


def _climb(line, k) -> dict:
    """Climb and profile of one line, from its lower end. Empty where there is no terrain model."""
    from . import routes
    c = shapely.get_coordinates(shapely.segmentize(line, 15 / k))
    lon, lat = np.degrees(c[:, 0] / R), np.degrees(2 * np.arctan(np.exp(c[:, 1] / R)) - np.pi / 2)
    got = routes.dem.sample(lon, lat)
    d = routes.cumdist(lon, lat)
    if got is None or d[-1] <= 0:
        return {}
    e = got[0]
    if e[0] > e[-1]:
        d, e = d[-1] - d[::-1], e[::-1]
    u, v, _ = routes.smooth(d, e, 60)
    up, down = routes.climb(v)
    at = np.linspace(0, u[-1], 100)
    return {"gain_m": round(up), "loss_m": round(down), "low_m": round(float(v.min())), "high_m": round(float(v.max())),
            "profile": [[round(a), round(b, 1)] for a, b in zip(at.tolist(), np.interp(at, u, v).tolist())]}


def _shape(pieces, k, tol_m: float = 3) -> dict:
    """The pieces as GeoJSON, simplified to within tol_m: a glow needs no more, and the whole Long Trail drops from ~20,000 points."""
    lines = [[[round(float(v), 6) for v in to_lonlat(*c)] for c in shapely.simplify(q, tol_m / k).coords] for q in pieces]
    return {"type": "MultiLineString", "coordinates": lines}


def trail(lat: float, lon: float, reach: float = 30, roads: bool = False, shape: bool = False) -> dict | None:
    """The trail or ski run within reach metres of a point, all of it. A named one is preferred over a slightly closer nameless one.
    shape: only the line, a little simplified, for the hover glow (the profile is what takes the time on a long trail)."""
    x, y = (float(v) for v in to_merc(lon, lat))
    k, p = ground(lat), shapely.Point(x, y)
    m = reach / k
    near = [(p.distance(g), l, kd, n, a, g) for l, kd, n, a, g in features(("trail", "piste", "route"), (x - m, y - m, x + m, y + m)) if _is_line(g)]
    near = [t for t in near if t[0] <= m]
    ways = [t for t in near if (t[1] == "trail" and (t[2] in PATHS or roads and t[2] == "track")) or (t[1] == "piste" and t[2] in RUNS)]
    if not ways:
        return None
    _, layer, kind, name, a, g = min(ways, key=lambda t: t[0] + (0 if t[3] else m / 3))
    # signed routes that use this piece: the Long Trail over a stretch with a name of its own
    on = {t[3]: t for t in near if t[1] == "route" and t[2] in ("hiking", "ski") and t[3] and t[5].distance(g.interpolate(.5, normalized=True)) * k < 15}
    if layer == "trail" and not name and on:
        name = min(on, key=lambda n: on[n][5].length)
    if layer == "trail" and name in on:   # the route's own line has no gaps where it shares a road or another trail
        a, parts = {**a, **on[name][4]}, [on[name][5]]
    else:
        parts = _whole(layer, name, g, k) if name else [g]
    line = shapely.line_merge(shapely.union_all(parts))
    pieces = [q for q in shapely.get_parts(line) if q.length]
    metres = lambda q: q.length * ground(float(to_lonlat(0, q.centroid.y)[1]))
    total, main = sum(map(metres, pieces)), max(pieces, key=metres)
    out = {"name": name or None, "layer": layer, "kind": kind, "length_m": round(total), "private": a.get("access") in ("no", "private"),
           "difficulty": a.get("difficulty"), "operator": a.get("operator"), "osm": a.get("osm"), "routes": sorted(n for n in on if n != name and n not in {x.strip() for x in (name or "").split(";")})}   # "Appalachian Trail; Long Trail" already says both
    (w, s), (e, n) = to_lonlat(*line.bounds[:2]), to_lonlat(*line.bounds[2:])
    out["cut"] = w < EDGE[0] or s < EDGE[1] or e > EDGE[2] or n > EDGE[3]
    if shape:
        return out | {"geometry": _shape(pieces, k)}
    if metres(main) >= .9 * total:   # one line, give or take a spur: a profile makes sense
        out |= _climb(main, k)
    lines = [[[round(float(v), 6) for v in to_lonlat(*c)] for c in q.coords] for q in pieces]
    return out | {"geometry": {"type": "MultiLineString", "coordinates": lines}}


def river(lat: float, lon: float, reach: float = 30, streams: bool = True, shape: bool = False) -> dict | None:
    """The river or stream within reach metres of a point: every connected piece with its name, its length and how far it drops.
    shape: only the line, as for trail()."""
    x, y = (float(v) for v in to_merc(lon, lat))
    k, p = ground(lat), shapely.Point(x, y)
    m = reach / k
    near = [(p.distance(g), kd, n, a, g) for _, kd, n, a, g in features("stream", (x - m, y - m, x + m, y + m), ("river", "stream") if streams else ("river",)) if _is_line(g)]
    near = [t for t in near if t[0] <= m]
    if not near:
        return None
    _, kind, name, a, g = min(near, key=lambda t: t[0] + (0 if t[2] else m / 3) + (0 if t[1] == "river" else m / 4))
    line = shapely.line_merge(shapely.union_all(_whole("stream", name, g, k) if name else [g]))
    pieces = [q for q in shapely.get_parts(line) if q.length]
    metres = lambda q: q.length * ground(float(to_lonlat(0, q.centroid.y)[1]))
    total, main = sum(map(metres, pieces)), max(pieces, key=metres)
    out = {"name": name or None, "kind": kind, "length_m": round(total), "intermittent": a.get("intermittent") == "yes", "osm": a.get("osm")}
    (w, s), (e, n) = to_lonlat(*line.bounds[:2]), to_lonlat(*line.bounds[2:])
    out["cut"] = w < EDGE[0] or s < EDGE[1] or e > EDGE[2] or n > EDGE[3]
    if shape:
        return out | {"geometry": _shape(pieces, k)}
    c = _climb(main, k) if metres(main) >= .8 * total else {}
    if c:   # water runs down: the profile from the source, and the drop rather than climb and descent (which are only noise here)
        end = c["profile"][-1][0]
        out |= {"low_m": c["low_m"], "high_m": c["high_m"], "drop_m": c["high_m"] - c["low_m"], "profile": [[end - d, e] for d, e in reversed(c["profile"])]}
    else:   # in pieces (braids, gaps in the mapping): the drop from the ends of the pieces, without a profile
        from . import routes
        ends = np.array([[*to_lonlat(*q.coords[i])] for q in pieces for i in (0, -1)])
        got = [routes.dem.sample(ends[i:i + 1, 0], ends[i:i + 1, 1]) for i in range(len(ends))]   # one by one: ends off the map have no height
        e = np.array([float(g[0][0]) for g in got if g is not None])
        e = e[np.isfinite(e)]
        if len(e):
            out |= {"low_m": round(float(e.min())), "high_m": round(float(e.max())), "drop_m": round(float(e.max() - e.min()))}
    lines = [[[round(float(v), 6) for v in to_lonlat(*cc)] for cc in q.coords] for q in pieces]
    return out | {"geometry": {"type": "MultiLineString", "coordinates": lines}}


@router.get("/river")
def api_river(lat: float = Query(ge=REGION[1] - .05, le=46), lon: float = Query(ge=-74.5, le=-70), reach: float = Query(30, ge=5, le=800), streams: bool = True, shape: bool = False):
    found = river(lat, lon, reach, streams, shape)
    if found is None:
        raise HTTPException(404, "No river here")
    return found


@router.get("/trail")
def api_trail(lat: float = Query(ge=REGION[1] - .05, le=46), lon: float = Query(ge=-74.5, le=-70), reach: float = Query(30, ge=5, le=800), roads: bool = False, shape: bool = False):
    found = trail(lat, lon, reach, roads, shape)
    if found is None:
        raise HTTPException(404, "No trail here")
    return found


@router.get("/info")
def info():
    return JSONResponse({"layers": available(), "vectors": _db() is not None, "access": ACCESS, "land_type": LAND_TYPE, "forest": FOREST, "rasters": vintages(), "sources": meta(),
                         "version": max([(GRID / f"{n}.tif").stat().st_mtime_ns for n in available()] + [DB.stat().st_mtime_ns if DB.exists() else 0]) // 10**9}, headers={"Cache-Control": "no-cache"})


def _ramp(stops):
    """256-entry RGBA table from (value 0-1, rgba) stops."""
    s = np.array([[p, *c] for p, c in stops], float)
    x = np.linspace(0, 1, 256)
    return np.column_stack([np.interp(x, s[:, 0], s[:, i]) for i in range(1, 5)]).round().astype("u1")


def _classes(d):
    t = np.zeros((256, 4), "u1")
    for k, c in d.items():
        t[k] = c
    return t


OPEN_GROUND = (250, 235, 170, 120)      # takes entry 1 of the openness table, which would be see-through
TILE_LAYERS = {   # colours match the legends in static/features/land.js
    "access": ("access", _classes({1: (42, 120, 214, 110), 2: (27, 175, 122, 110), 3: (208, 59, 59, 95)})),
    "land_type": ("land_type", _classes({1: (42, 120, 214, 115), 2: (0, 140, 90, 115), 3: (237, 161, 0, 125), 4: (232, 123, 164, 125), 5: (110, 90, 210, 115), 6: (140, 140, 130, 100)})),
    "forest_type": ("forest_type", _classes({1: (237, 161, 0, 140), 2: (150, 170, 60, 140), 3: (0, 90, 60, 150), 4: (232, 123, 164, 150), 5: (250, 240, 205, 150), 6: (120, 120, 120, 120), 7: (90, 150, 220, 130), 8: (60, 170, 190, 130)})),
    "openness": ("openness", _ramp([(0, (60, 20, 90, 0)), (.3, (60, 20, 90, 0)), (.45, (205, 170, 235, 70)), (.65, (160, 90, 220, 150)), (.85, (95, 25, 165, 190)), (1, (70, 10, 130, 200))])),
}


TILE_LAYERS["openness"][1][1] = OPEN_GROUND


def _keep(v) -> str:
    """The page puts the version of the data in the URL, so those answers never change."""
    return "public, max-age=2592000, immutable" if v else "public, max-age=86400"


@lru_cache(2048)
def _tile(layer: str, z: int, x: int, y: int, _stamp: int) -> bytes | None:
    name, lut = TILE_LAYERS[layer]
    ds = _raster(name)
    size = 2 * HALF / 2 ** z
    w, n = -HALF + x * size, HALF - y * size
    b = ds.bounds
    if w >= b.right or w + size <= b.left or n - size >= b.top or n <= b.bottom:
        return None
    cls = name in CLASSES
    win = from_bounds(w, n - size, w + size, n, ds.transform)
    a = ds.read(1, window=win, out_shape=(256, 256), boundless=True, fill_value=ds.nodata if ds.nodata is not None else 0,
                resampling=Resampling.nearest if cls or z > 13 else Resampling.average)
    if cls:
        i = a.astype("u1")
    else:
        i = np.clip(np.where(a != ds.nodata, a, 0) * 255, 0, 255).astype("u1")
        ft = _raster("forest_type")   # fields, water and roads are open too, but they are not glades
        if layer == "openness" and ft is not None:
            f = ft.read(1, window=win, out_shape=(256, 256), boundless=True, fill_value=0, resampling=Resampling.nearest)
            i = np.where(f >= 6, 0, np.maximum(i, 2))
            i[(f == 5) & (a != ds.nodata)] = 1
    return pictures.indexed(i, lut) if lut[i, 3].any() else None


@router.get("/tiles/{layer}/{z}/{x}/{y}.png")
def tile(layer: str, z: int, x: int, y: int, v: str | None = None):
    if layer not in TILE_LAYERS or not 0 <= z <= 16:
        raise HTTPException(404, "No such layer")
    p = GRID / f"{TILE_LAYERS[layer][0]}.tif"
    if not p.exists():
        raise HTTPException(404, "Not built yet")
    body = _tile(layer, z, x, y, p.stat().st_mtime_ns)
    head = {"Cache-Control": _keep(v)}
    return Response(body, media_type="image/png", headers=head) if body else Response(status_code=204, headers=head)


# ------------------------------------------------------------ vector tiles
MVT = {   # tile layer: [(feature layer, kinds, from zoom)]
    "trails": [("route", ("hiking", "ski"), 8), ("trail", ("path", "bridleway", "track", "footway"), 12)],
    "trail-names": [("route", ("hiking", "ski"), 8), ("trail", ("path", "bridleway", "footway"), 11)],   # smoothed, only to write along
    "ski": [("piste", None, 10), ("route", ("catamount",), 6), ("resort", None, 7)],
    "parking": [("parking", None, 9), ("trailhead", None, 12)],
    "notices": [("notice", None, 8), ("harvest", None, 10)],
    "cliffs": [("cliff", None, 12)],
}


def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def _field(num: int, body: bytes) -> bytes:
    return _varint(num << 3 | 2) + _varint(len(body)) + body


def _path(coords, cur, close):
    """One MVT line or ring: move, lines, close."""
    pts = np.round(np.asarray(coords)[:, :2]).astype(int)
    if close:
        pts = pts[:-1]
    pts = pts[np.concatenate(([True], np.any(np.diff(pts, axis=0) != 0, axis=1)))]
    if len(pts) < (3 if close else 2):
        return []
    d = np.diff(np.vstack([cur, pts]), axis=0)
    z = ((d << 1) ^ (d >> 63)).tolist()
    cur[:] = pts[-1]
    return [9, *z[0], (len(z) - 1) << 3 | 2, *(v for p in z[1:] for v in p)] + ([15] if close else [])


def encode_mvt(name: str, rows) -> bytes:
    """Mapbox vector tile with one layer. rows: (geometry in 0-4096 tile units, y down; {property: str|int|float})."""
    keys, vals, feats = {}, {}, []
    for geom, props in rows:
        kind, cur, cmd = 0, np.zeros(2, int), []
        for g in shapely.get_parts(geom):
            if g.geom_type == "Point":
                kind = 1
                d = np.round(g.coords[0]).astype(int) - cur
                cur += d
                cmd += [9, *((d << 1) ^ (d >> 63)).tolist()]
            elif g.geom_type == "LineString":
                kind = 2
                cmd += _path(g.coords, cur, False)
            elif g.geom_type == "Polygon":
                kind = 3
                g = shapely.geometry.polygon.orient(g)   # counter-clockwise in y-down units = the spec's positive area
                outer = _path(g.exterior.coords, cur, True)
                cmd += outer
                if outer:
                    for h in g.interiors:
                        cmd += _path(h.coords, cur, True)
        if not cmd:
            continue
        tags = []
        for k, v in props.items():
            if v is not None:
                tags += [keys.setdefault(k, len(keys)), vals.setdefault(v, len(vals))]
        feats.append(_field(2, b"".join(map(_varint, tags))) + _varint(3 << 3) + _varint(kind) + _field(4, b"".join(map(_varint, cmd))))
    if not feats:
        return b""
    value = lambda v: _field(1, v.encode()) if isinstance(v, str) else _varint(4 << 3) + _varint(int(v))
    body = _varint(15 << 3) + _varint(2) + _field(1, name.encode()) + b"".join(_field(2, f) for f in feats) + b"".join(_field(3, k.encode()) for k in keys) \
        + b"".join(_field(4, value(v)) for v in vals) + _varint(5 << 3) + _varint(4096)
    return _field(3, body)


def _to_write_along(rows):
    """One line per trail name, its pieces joined and its bends evened out (6 px): text does not fit along a winding trail."""
    by = {}
    for g, p in rows:
        if p["name"]:
            by.setdefault(p["name"], []).append((g, p))
    for name, got in by.items():
        g = shapely.union_all([g for g, _ in got])
        g = shapely.line_merge(g) if g.geom_type == "MultiLineString" else g
        yield shapely.simplify(g, 48, preserve_topology=False), {"name": name, "layer": min(p["layer"] for _, p in got)}


@lru_cache(1024)
def _mvt(layer: str, z: int, x: int, y: int, _stamp: int) -> bytes:
    size = 2 * HALF / 2 ** z
    w, n = -HALF + x * size, HALF - y * size
    pad = size / 64
    box = (w - pad, n - size - pad, w + size + pad, n + pad)
    f, rows = 4096 / size, []
    for lay, kinds, minz in MVT[layer]:
        if z < minz:
            continue
        for _, kind, name, a, g in features(lay, box, kinds):
            if lay == "parking" and (a.get("quality") is None or z < {1: 0, 2: 11, 3: 13}[a["quality"]]):
                continue
            if lay == "trail" and a.get("access") in ("no", "private"):
                kind = "private"
            g = shapely.clip_by_rect(g, *box)
            if g.is_empty:
                continue
            g = shapely.transform(g, lambda c: np.column_stack([(c[:, 0] - w) * f, (n - c[:, 1]) * f]))
            g = shapely.simplify(g, 1.5 if z > 10 else 4, preserve_topology=False) if g.geom_type != "Point" else g
            if g.is_empty:
                continue
            rows.append((g, {"k": kind, "layer": lay, "name": name or None, "difficulty": a.get("difficulty"), "quality": a.get("quality"), "winter": a.get("winter"),
                             "year": a.get("year"), "note": a.get("note"), "fee": a.get("fee"), "season": a.get("season"), "src": a.get("src"), "ref": a.get("ref"),
                             "osm": a.get("osm") if lay in ("parking", "trailhead") else None}))
    return encode_mvt(layer, _to_write_along(rows) if layer == "trail-names" else rows)


@router.get("/mvt/{layer}/{z}/{x}/{y}.pbf")
def mvt(layer: str, z: int, x: int, y: int, v: str | None = None):
    if layer not in MVT or not 0 <= z <= 16:
        raise HTTPException(404, "No such layer")
    if not DB.exists():
        raise HTTPException(404, "Not built yet")
    body = _mvt(layer, z, x, y, DB.stat().st_mtime_ns)
    head = {"Cache-Control": _keep(v)}
    return Response(body, media_type="application/vnd.mapbox-vector-tile", headers=head) if body else Response(status_code=204, headers=head)
