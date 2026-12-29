"""What's here: one spot, every local source at once, for the map's "what's here" card.

  GET /api/here?lat&lon[&reach&streams]   {terrain, forest, land, notices, parking, trail, snow, ski_line, water}

water: the river or stream under the finger (within reach metres; brooks only when streams=1, as the map shows them from zoom 12).
The card then asks /api/swims/water for its flow: that one goes out to USGS, so it is not part of this answer.

Each part is null when its data is missing or the point is outside the data region, and one failing part does not
stop the others. Nothing here calls the network: snow.fields() reads local grids, and the weather model is not asked.
"""
from __future__ import annotations

import logging
import math

import numpy as np
from scipy.spatial import cKDTree
from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from . import land as L
from . import snow
from . import spots
from . import terrain

log = logging.getLogger("track-map")
router = APIRouter()

TRAIL_KINDS = ("path", "track", "bridleway", "hiking", "ski", "catamount")
FOREST_LAYERS = ["forest_type", "canopy", "canopy_height", "openness", "openness_src"]
SKI_LINE_M = 300


def _num(x, d=1):
    return None if x is None or not math.isfinite(float(x)) else round(float(x), d)


# ------------------------------------------------------------ parts
def _terrain(lat, lon):
    d = terrain.describe(lat, lon)
    if d is None:
        return None
    return {"elev_m": _num(d["elevation_m"]), "slope_deg": _num(d["slope_deg"]),
            "aspect_deg": None if d["aspect_deg"] is None else int(d["aspect_deg"]), "aspect": d["aspect"],
            "sunrise": d["sunrise_flat"], "sunset": d["sunset_flat"], "sun_hours": _num(d["sun_hours"])}


def _forest(lat, lon):
    v = L.sample_points([lat], [lon], FOREST_LAYERS)
    g = {k: float(a[0]) if np.isfinite(a[0]) else None for k, a in v.items()}
    if all(x is None for x in g.values()):
        return None
    ftype = None if g["forest_type"] is None else L.FOREST.get(int(g["forest_type"]))
    src = None if g["openness_src"] is None else {1: "lidar", 2: "satellite estimate"}.get(int(g["openness_src"]))
    return {"type": ftype, "openness": _num(g["openness"], 2), "openness_from": src,
            "canopy_pct": None if g["canopy"] is None else int(g["canopy"]), "height_m": _num(g["canopy_height"])}


def _land(lat, lon):
    o = L.owner(lat, lon)
    if o["access"] is None and not o["units"]:
        return None
    return {"access": o["access"], "access_label": o["access_label"], "name": o["units"][0]["name"] if o["units"] else None}


def _notices(lat, lon):
    return [{"kind": n["kind"], "name": n["name"], "note": n["note"]} for n in L.notices(lat, lon)]


def _parking(lat, lon):
    p = (L.nearest_parking(lat, lon) or [None])[0]
    if p is None:
        return None
    return {"name": p.get("name"), "lat": p["lat"], "lon": p["lon"], "distance_m": round(p["distance_m"])}


def _trail(lat, lon):
    t = (L.nearest(("trail", "route"), lat, lon, kinds=TRAIL_KINDS, radius=5000, limit=1,
                   keep=lambda k, a: a.get("access") not in ("no", "private")) or [None])[0]
    if t is None:
        return None
    return {"name": t.get("name"), "distance_m": round(t["distance_m"])}


def _snow(lat, lon, elev):
    pts = [(lat, lon, elev)] if elev is not None else [(lat, lon)]
    f = snow.fields(pts, ["depth_est_cm", "snow72_cm", "fc48_cm"])
    v = {k: _num(a[0], 1) for k, a in f.items()}
    if all(x is None for x in v.values()):
        return None
    info = snow.field_info()
    as_of = next((info[k]["valid_to"] for k in ("depth_est_cm", "depth_cm") if info.get(k)), None)
    return {"depth_cm": v["depth_est_cm"], "since_cm": _since(lat, lon, elev), "snow72_cm": v["snow72_cm"], "fc48_cm": v["fc48_cm"], "as_of": as_of}


def _since(lat, lon, elev):
    """Snow the weather model has falling since the depth map was made: from the nearest scored ski line at about this height."""
    b, v = spots.base(), spots._live
    if elev is None or not b["spots"] or v.get("stamp") != b["stamp"]:
        return None
    d = np.hypot(*(spots.metres(b["lat"], b["lon"]) - spots.metres([lat], [lon])).T) + 10 * np.abs(b["elev"] - elev)    # 100 m of height counts as 1 km
    i = int(np.argmin(d))
    return _num(v["since_depth"][i], 1) if d[i] < 8000 else None


def _water(lat, lon, reach, streams):
    if reach <= 0:
        return None
    w = (L.nearest("stream", lat, lon, kinds=("river", "stream") if streams else ("river",), radius=reach) or [None])[0]
    if w is None:
        return None
    return {"name": w.get("name"), "kind": w["kind"], "distance_m": round(w["distance_m"]), "lat": w["lat"], "lon": w["lon"]}


# Ski lines as short segments in local metres, rebuilt when spots.base() reloads its file.
_segs: dict = {"src": None}


def _segments(b):
    if _segs["src"] is not b:
        A, B, I = [], [], []
        for i, s in enumerate(b["spots"]):
            xy = spots.metres([p[1] for p in s["line"]], [p[0] for p in s["line"]])
            if len(xy) < 2:
                continue
            A.append(xy[:-1]); B.append(xy[1:]); I.append(np.full(len(xy) - 1, i))
        empty = np.zeros((0, 2))
        A = np.vstack(A) if A else empty
        B = np.vstack(B) if B else empty
        mid = (A + B) / 2
        half = np.hypot(*(B - A).T) / 2 if len(A) else np.zeros(0)
        _segs.update(src=b, A=A, B=B, I=np.concatenate(I) if I else np.zeros(0, int), tree=cKDTree(mid) if len(A) else None,
                     half=float(half.max()) if len(half) else 0.0)
    return _segs


def _ski_line(lat, lon):
    b = spots.base()
    if not b["spots"]:
        return None
    sg = _segments(b)
    if sg["tree"] is None:
        return None
    p = spots.metres([lat], [lon])[0]
    near = np.asarray(sg["tree"].query_ball_point(p, SKI_LINE_M + sg["half"]), int)   # midpoints first, then exact
    if not len(near):
        return None
    A, AB = sg["A"][near], sg["B"][near] - sg["A"][near]
    t = np.clip(((p - A) * AB).sum(1) / np.maximum((AB * AB).sum(1), 1e-9), 0, 1)
    d = np.hypot(*(A + t[:, None] * AB - p).T)
    k = int(np.argmin(d))
    if d[k] > SKI_LINE_M:
        return None
    s = b["spots"][int(sg["I"][near[k]])]
    return {"id": s["id"], "name": s.get("name"), "distance_m": round(float(d[k]))}


# ------------------------------------------------------------ the route
def _safe(part: str, fn, *a):
    try:
        return fn(*a)
    except Exception as e:   # one source failing must not take the card down
        log.warning("here: %s: %s", part, e)
        return None


def warm_up(_store):
    _segments(spots.base())


@router.get("/here")
def here(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180), reach: float = Query(0, ge=0, le=300), streams: bool = True):
    # One after the other in one thread. Side by side was slower: every thread has to open its own copy of the raster files.
    terr = _safe("terrain", _terrain, lat, lon)
    elev = terr and terr["elev_m"]
    jobs = {
        "forest": (_forest, lat, lon), "land": (_land, lat, lon), "notices": (_notices, lat, lon),
        "parking": (_parking, lat, lon), "trail": (_trail, lat, lon), "snow": (_snow, lat, lon, elev),
        "ski_line": (_ski_line, lat, lon), "water": (_water, lat, lon, reach, streams),
    }
    out = {"terrain": terr, **{k: _safe(k, fn, *args) for k, (fn, *args) in jobs.items()}}
    return JSONResponse(out, headers={"Cache-Control": "no-cache"})
