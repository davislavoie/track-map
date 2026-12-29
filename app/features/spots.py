"""Ski spot finder: scores the descents found by pipeline/spots.py with the snow, wind, sun and walk of today.

  GET /api/spots?mode=today|storm|terrain&steep=&tree=any|maple|birch|beech|conifer&min_drop=&max_walk=&private=&skied=&avalanche=&bbox=w,s,e,n&limit=
      {mode, total, checked, readiness, updated, weather, spots: [best first]}

Every part of a score is 0-1 and is sent along ("parts"), so the page can say why. Nothing about the user leaves this machine:
snow and weather are asked for the whole region on a fixed 0.1 degree grid, and "skied before" is worked out here.
The scores rank places worth a look. They are not a safety check, and nobody has verified these lines on the ground.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import re
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request
from scipy.spatial import cKDTree

from ..mode import PUBLIC
from . import snow
from . import _snow_point as weather

log = logging.getLogger("track-map")
router = APIRouter(prefix="/spots")
FILE = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data")) / "spots" / "spots.json.gz"
REMOVED = FILE.with_name("removed.json")     # lines taken off the public map on request: {"ids": ["..."], "areas": [[west, south, east, north], ...]}
WEATHER_TTL = 6 * 3600      # 278 grid cells at a time, so not too often
CELL = 0.1
SKIED_M = 150               # a line this close to one of your ski tracks...
SKIED_SHARE = .3            # ...for this much of its length is a place you know
STEEP = {"mellow": (0, 16), "medium": (14, 22), "steep": (20, 90)}   # median degrees; they overlap on purpose
OPEN_LAND = .9             # this much of a line on public or open-access land, or it counts as private (shown on both maps, with a warning: Davis, 28 Dec)
PER_PEAK = 2
PER_FACE = 3               # lines on one side of one mountain, also zoomed in (else a whole list on one face)
APART_M = 200              # a line shown must not run mostly within this of another one shown
TREE_GROUPS = ("maple", "birch", "beech", "conifer")
TREE_SHARE = .3            # "birch" means at least this share of the trunks along the line are birch
SETTLED = .65               # new snow packs down to about this share of its height within a day or two

_lock = threading.Lock()
_base: dict = {"stamp": None}     # what never changes: the lines
SAVED = Path(os.getenv("CACHE_DIR", "./cache")) / "spots-live.json.gz"      # the last snow and weather, so a restart has an answer at once
SAVED_FOR = 12 * 3600
_live: dict = {}                  # what changes: snow and weather
_mine: dict = {"rev": None}       # where the user has skied


def ramp(x, a, b):
    return np.clip((np.asarray(x, float) - a) / (b - a), 0, 1)


def metres(lat, lon):
    """Flat local coordinates, good enough for "within 150 m"."""
    return np.column_stack([(np.asarray(lon, float) + 72) * 79_600, (np.asarray(lat, float) - 44.3) * 111_200])


# ------------------------------------------------------------ the lines
def base() -> dict:
    global _base
    try:
        stamp = (FILE.stat().st_mtime_ns, REMOVED.stat().st_mtime_ns if PUBLIC and REMOVED.exists() else 0)
    except OSError:
        return {"spots": []}
    with _lock:
        if _base["stamp"] != stamp:
            spots = [s for s in json.loads(gzip.decompress(FILE.read_bytes()))["spots"] if s["access"]]
            gone = removed() if stamp[1] else None
            if gone:
                spots = [s for s in spots if not gone(s)]
            for s in spots:
                for k, x in s.items():   # no data comes as NaN, which is not valid JSON
                    if isinstance(x, float) and x != x:
                        s[k] = None
                    elif isinstance(x, list) and x and isinstance(x[0], dict):   # parking lists: a lot past the elevation data has elev NaN
                        for d in x:
                            for kk, xx in d.items():
                                if isinstance(xx, float) and xx != xx:
                                    d[kk] = None
            _base = {"stamp": stamp, "spots": spots, **arrays(spots)}
    return _base


def removed():
    """A test for lines somebody asked us to take off. A broken list raises: better no lines for a moment than one that should be gone."""
    d = json.loads(REMOVED.read_text())
    ids, areas = set(d.get("ids", [])), [tuple(map(float, a)) for a in d.get("areas", [])]
    if any(len(a) != 4 or a[0] >= a[2] or a[1] >= a[3] for a in areas):
        raise ValueError("removed.json: an area is [west, south, east, north]")

    def crosses(line):      # also between its points
        q = np.array(line, float)[:, :2]
        q = np.concatenate([q[:-1] + (q[1:] - q[:-1]) * f for f in np.linspace(0, 1, 11)])
        return any(((q >= a[:2]) & (q <= a[2:])).all(1).any() for a in areas)
    return lambda s: s["id"] in ids or bool(areas) and crosses(s["line"])


def on_open_land(s) -> float:
    return sum(s["access"].get(k, 0) for k in "12")


def arrays(spots) -> dict:
    f = lambda k: np.array([np.nan if s[k] is None else s[k] for s in spots], float)
    a = {k: f(k) for k in ("top", "bottom", "drop", "hectares", "solar", "tree_q", "thick", "steep30", "height", "max_near")}
    # plain avalanche terrain: hidden unless asked for. The same rule as avalancheText() in _spots_text.js.
    a["hazard"] = (a["steep30"] >= .15) | ((a["top"] > 1200) & ((a["max_near"] >= 35) | ~(a["height"] >= 3)))
    a["slope"] = np.array([s["slope"][1] for s in spots])
    a["sx"] = np.array([s["sx"] for s in spots])
    # the walk in: to the bottom, or to the top for a line reached over the ridge (skin up the front, ski this side, skin back up)
    bottom = np.array([s["parking"][0]["distance_m"] if s["parking"] else np.inf for s in spots], float)
    top = np.array([s["parking_top"][0]["distance_m"] if s.get("parking_top") else np.inf for s in spots], float)
    a["walk"] = np.minimum(bottom, top)
    a["public"] = np.array([on_open_land(s) for s in spots])
    a["bare"] = np.array([s["forest"].get("5", 0) for s in spots])
    a["known"] = np.array([s["mapped"] > .3 or bool(s["ski_line"] and s["ski_line"]["distance_m"] < 100) for s in spots])
    mid = [s["line"][len(s["line"]) // 2] for s in spots]
    a["lat"], a["lon"] = np.array([m[1] for m in mid]), np.array([m[0] for m in mid])
    a["elev"] = (a["top"] + a["bottom"]) / 2
    a["peak"] = [s["peak"] or s["id"] for s in spots]
    a["pts"] = [metres(*np.array(s["line"])[np.linspace(0, len(s["line"]) - 1, 12).astype(int)][:, 1::-1].T) for s in spots]   # 12 points along each line
    a["face"] = [(p, None if s["aspect"] is None else round(s["aspect"] / 45) % 8) for p, s in zip(a["peak"], spots)]
    a["terrain"] = .5 * ramp(a["drop"], 80, 650) + .25 * a["tree_q"] * (1 - a["thick"]) + .25 * ramp(a["hectares"], 3, 45)
    # Checked against 32 official backcountry zones (expert picks): they favour a short walk and north-east facing shade.
    asp = np.radians(np.nan_to_num(f("aspect"), nan=180.) - 30)
    a["shade"] = .5 * (1 - ramp(a["solar"], .6, 2.8)) + .5 * (np.cos(asp) + 1) / 2
    a["near"] = 1 - ramp(a["walk"], 500, 4000)
    a["stash"] = stash(spots)
    # tree mix along the line (pipeline/tree_species.py), share of live basal area per group; NaN before that has run
    for g in TREE_GROUPS:
        a[f"tree_{g}"] = np.array([(s.get("trees") or {}).get("groups", {}).get(g, np.nan) for s in spots], float)
    # glade-like: open, mostly hardwood, little spruce/fir. A filter only, not in the score: checked against the official glade
    # zones, neither openness nor the tree mix picks them out better than chance (AUC .40-.54, 21 zones, 19 Dec 2026).
    a["glade"] = (np.nan_to_num(a["tree_maple"] + a["tree_birch"] + a["tree_beech"]) >= .7) & (np.nan_to_num(a["tree_conifer"], nan=1) <= .15) \
        & (np.array([s["open"] for s in spots], float) >= .6)
    return a


def stash(spots) -> np.ndarray:
    """0-1: how much of a stash each line runs through (grid/powder_stash.tif, mean of the best half of the line). NaN if not made."""
    if not (FILE.parent.parent / "grid/powder_stash.tif").exists():
        return np.full(len(spots), np.nan)
    from . import terrain
    n = [len(s["line"]) for s in spots]
    lon = np.array([q[0] for s in spots for q in s["line"]]); lat = np.array([q[1] for s in spots for q in s["line"]])
    v = terrain.sample(["powder_stash"], lat, lon, bilinear=())["powder_stash"]
    v = np.where((v > 200) | ~np.isfinite(v), np.nan, v / 200)
    out, i = [], 0
    for k in n:
        part = np.sort(v[i:i + k][np.isfinite(v[i:i + k])])[::-1]
        out.append(float(part[:max(1, len(part) // 2)].mean()) if len(part) else np.nan)
        i += k
    return np.array(out)


# ------------------------------------------------------------ snow and weather now
def shelter(sx, from_deg):
    """Upwind shelter (degrees, -20 exposed .. +20 tucked in) for a wind from any direction, from the 8 stored ones."""
    p = np.asarray(from_deg, float) % 360 / 45
    i = np.floor(p).astype(int)
    r = np.arange(len(sx))
    return sx[r, i % 8] * (1 - (p - i)) + sx[r, (i + 1) % 8] * (p - i)


def fetch_weather(cells):
    """Refresh the cells in small batches, so a spot report asked for meanwhile doesn't have to wait for all of them."""
    for i in range(0, len(cells), 40):
        part = cells[i:i + 40]
        if all(weather._load(c, WEATHER_TTL) for c in part):
            continue
        weather.cells(part, WEATHER_TTL)
        time.sleep(30)
    return {c: d for c in cells if (d := weather._load(c, 24 * 3600))}


def weather_time(t: str) -> float:
    return datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()


def share_left(w: dict, now: int, span) -> float:
    """How much of the snow forecast for span (start, end) is still to fall, going by the hourly model."""
    if not span:
        return 1.
    a, b = (int(np.searchsorted(w["time"], t, side="right")) for t in span)
    total = np.nansum(w["snow"][a:b])
    return float(np.nansum(w["snow"][max(a, now):b]) / total) if total > .1 else 1.


def update(b: dict):
    """Snow and weather for every line. About ten seconds once the weather is there."""
    n = len(b["spots"])
    pts = lambda e: list(zip(b["lat"], b["lon"], e))
    f = snow.fields(pts(b["elev"]), ["depth_est_cm", "snow72_cm", "fc48_cm"])
    out = {k: np.asarray(f[k], float) for k in f}
    where = [weather.cell_of(round(a / CELL) * CELL, round(o / CELL) * CELL) for a, o in zip(b["lat"], b["lon"])]
    data = fetch_weather(sorted(set(where)))
    info = snow.field_info()
    since = snow.depth_time()
    fc = info.get("fc48_cm")
    span = fc and [weather_time(fc[k]) for k in ("valid_from", "valid_to")]
    memo: dict = {}
    for k in ("fresh", "since_depth", "left", "from_now", "from_storm"):
        out[k] = np.full(n, np.nan)
    out["state"] = [None] * n
    for i, (c, e) in enumerate(zip(where, b["elev"])):
        if c not in data:
            continue
        key = (c, round(e / 100))
        if key not in memo:
            w = weather.at_height(data[c], key[1] * 100)
            now = weather.now_index(w)
            while now > 1 and not np.isfinite(w["temp"][now - 1]):
                now -= 1
            a = weather.analyze(w, now, base_time=since)
            later = weather.transport(w, min(now + 48, len(w["time"])), 48)
            memo[key] = (a["new_snow_cm"], a["since_depth_cm"], share_left(w, now, span), a["wind"], later, {"surface": a["summary"]["surface"], "crust": a["summary"]["crust"], "thaw": a["last_thaw"], "wet": a["surface_wet"]})
        out["fresh"][i], new, out["left"][i], wind, later, state = memo[key]
        out["since_depth"][i] = np.nan if new is None else new
        out["from_now"][i] = wind["from_deg"] if wind else np.nan
        out["from_storm"][i] = later["from_deg"] if later else np.nan
        out["state"][i] = {**state, "wind": wind and {k: wind[k] for k in ("from", "strength")}, "wind_storm": later and {k: later[k] for k in ("from", "strength")}}
    # the depth map is up to a day old: add what has fallen since. The forecast started hours ago: count only what is still to come.
    out["depth_cm"] = out["depth_est_cm"] + SETTLED * np.nan_to_num(out["since_depth"])
    out["fc48_cm"] = out["fc48_cm"] * np.where(np.isfinite(out["left"]), out["left"], 1)
    out["times"] = {"depth": info.get("depth_est_cm"), "forecast": info.get("fc48_cm"), "weather": min((d["fetched"] for d in data.values()), default=None), "cells": len(data), "cells_wanted": len(set(where))}
    out["stamp"], out["at"] = b["stamp"], time.time()
    return out


def score(b: dict, v: dict | None, mode: str) -> tuple[np.ndarray, dict]:
    """(0-100, parts). With no snow data at all only "terrain" works."""
    n = len(b["spots"])
    if mode == "powder":
        p = {"stash": ramp(np.nan_to_num(b["stash"]), .35, .75), "terrain": b["terrain"], "near": b["near"]}
        return 100 * (.55 * p["stash"] + .25 * p["terrain"] + .2 * p["near"]), p
    if mode == "terrain" or not v:
        p = {"terrain": b["terrain"], "near": b["near"], "shade": b["shade"]}
        return 100 * (.45 * p["terrain"] + .35 * p["near"] + .2 * p["shade"]), p
    storm = mode == "storm"
    add = np.nan_to_num(v["fc48_cm"]) if storm else 0
    # how much snow it takes to cover logs and brush; fields and slides need less. 
    depth = v["depth_cm"] + add * SETTLED
    cover = np.nan_to_num(np.where(b["bare"] > .6, ramp(depth, 12, 45), ramp(depth, 20, 90)))
    fresh_cm = np.where(np.isfinite(v["fresh"]), v["fresh"], np.nan_to_num(v["snow72_cm"])) + add
    fresh = ramp(fresh_cm, 0, 25)
    wet = np.array([bool(s and s["wet"]) for s in v["state"]])
    crust = np.array([bool(s and s["crust"]) for s in v["state"]])
    if not storm:
        fresh = np.where(wet, 0, fresh)
    fresh = np.where(crust & (fresh_cm < 10), fresh * .5, fresh)
    d = v["from_storm" if storm else "from_now"]
    sx = np.where(np.isfinite(d), shelter(b["sx"], np.nan_to_num(d)), np.nan)
    tucked = np.where(np.isfinite(sx), ramp(sx, -6, 12), .5)       # no drifting wind: neither good nor bad
    p = {"terrain": b["terrain"], "near": b["near"], "shade": b["shade"], "cover": cover, "fresh": fresh, "shelter": tucked, "fresh_cm": fresh_cm, "depth_cm": depth, "sx": sx}
    assert all(len(x) == n for x in p.values())
    return 100 * cover * (.35 * p["terrain"] + .3 * fresh + .1 * tucked + .1 * p["shade"] + .15 * p["near"]), p


def crowded(pts, i, picked) -> bool:
    """Line i runs mostly (median of its points) within APART_M of a line already picked: fanning laps from one top are fine."""
    return any(np.median(np.min(np.hypot(*(pts[i][:, None, :] - pts[j][None, :, :]).transpose(2, 0, 1)), axis=1)) < APART_M for j in picked)


# ------------------------------------------------------------ places you know
def yours(b: dict, store) -> tuple[np.ndarray, np.ndarray]:
    """Share of each line within SKIED_M of your own ski tracks, and of your other tracks."""
    global _mine
    with store.lock:
        kind = {e["id"]: e["category"] == "ski" for e in store.index}
    rev = (b["stamp"], frozenset(kind.items()))
    mine = _mine
    if mine["rev"] != rev:
        n = [len(s["line"]) for s in b["spots"]]
        pts = np.vstack([metres([q[1] for q in s["line"]], [q[0] for q in s["line"]]) for s in b["spots"]])
        tracks, share = store.tracks_by_id(), {}
        for ski in (True, False):
            xy = [metres(d["lat"], d["lon"]) for i, _, d in tracks if kind.get(i) is ski and d["lat"]]
            share[ski] = np.zeros(len(n))
            if xy:   # recordings have a point every few seconds, so points alone are close enough together
                hit = np.isfinite(cKDTree(np.vstack(xy)).query(pts, distance_upper_bound=SKIED_M)[0])
                share[ski] = np.add.reduceat(hit.astype(int), np.r_[0, np.cumsum(n)[:-1]]) / n
        mine = _mine = {"rev": rev, "ski": share[True], "other": share[False]}
    return mine["ski"], mine["other"]


def readiness(b: dict, v: dict | None) -> dict | None:
    """How much of all this can be skied now, and after the storm."""
    if not v:
        return None
    high = b["top"] > 800
    c = lambda m: score(b, v, m)[1]["cover"]
    return {"ready": int((c("today") > .55).sum()), "ready_storm": int((c("storm") > .55).sum()), "all": len(b["spots"]),
            "depth_high_cm": round(float(np.nanmedian(v["depth_cm"][high])), 1) if np.isfinite(v["depth_cm"][high]).any() else None,
            "storm_high_cm": round(float(np.nanmedian(v["fc48_cm"][high])), 1) if np.isfinite(v["fc48_cm"][high]).any() else None}


def shown(b: dict, v: dict | None, i: int, total, parts: dict, mine=None, been=None) -> dict:
    """One line as the page gets it. mine and been only on the own map: nothing about anyone's own skiing on the public one."""
    num = lambda x: None if not np.isfinite(x) else round(float(x), 3)
    s = b["spots"][i]
    return {**{k: s[k] for k in ("id", "name", "top", "bottom", "drop", "length", "slope", "steep30", "max_near", "open", "open_lo", "src", "hectares", "aspect", "solar", "forest",
                                 "cut", "access", "natural", "height", "parking", "ski_line", "trail_top", "land", "line", "profile", "trees") if k in s},
            "score": round(float(total[i])), "parts": {k: num(x[i]) for k, x in parts.items()}, **({"skied": round(float(mine[i]), 2), "been": round(float(been[i]), 2)} if mine is not None else {}),
            "known": bool(b["known"][i]),
            "snow": v and {"depth_cm": num(v["depth_cm"][i]), "fc48_cm": num(v["fc48_cm"][i]),
                           "snow72_cm": num(v["snow72_cm"][i]), "fresh_cm": num(v["fresh"][i]), **(v["state"][i] or {})}}


MOVED_M = 150      # a line keeps its link when the lines are worked out again and its top moves less than this


def index_of(b: dict, sid: str) -> int | None:
    """Where a line is in base(): by its id, or the nearest top to the place the id names ("44.5439_72.8142")."""
    ids = b.get("ids")
    if ids is None:
        ids = b["ids"] = {s["id"]: i for i, s in enumerate(b["spots"])}
    if sid in ids:
        return ids[sid]
    m = re.fullmatch(r"(\d{1,2}\.\d{1,6})_(\d{1,3}\.\d{1,6})", sid)
    if not m or not b["spots"]:
        return None
    tops = metres(*zip(*[(s["line"][0][1], s["line"][0][0]) for s in b["spots"]]))
    d = np.hypot(*(tops - metres([float(m[1])], [-float(m[2])])).T)
    return int(d.argmin()) if d.min() <= MOVED_M else None


def one(sid: str, store=None) -> dict | None:
    """One line, scored for today, or for the terrain alone while the snow is loading."""
    b = base()
    i = index_of(b, sid)
    if i is None:
        return None
    v = _live if _live.get("stamp") == b["stamp"] else None
    return shown(b, v, i, *score(b, v, "today" if v else "terrain"), *(yours(b, store) if store else ()))


@router.get("/line/{sid}")
def line(request: Request, sid: str):
    s = one(sid, request.app.state.store)
    if not s:
        raise HTTPException(404, "That ski line is not on the map any more")
    return s


@router.get("")
def find(request: Request, mode: str = Query("today", pattern="^(today|storm|terrain|powder)$"), steep: str = Query("any", pattern="^(any|mellow|medium|steep)$"),
         tree: str = Query("any", pattern="^(any|maple|birch|beech|conifer|glade)$"),
         min_drop: float = Query(0, ge=0, le=2000), max_walk: float = Query(0, ge=0, le=30000), private: bool = False, skied_too: bool = Query(False, alias="skied"),
         unmapped: bool = False, avalanche: bool = False, bbox: str | None = None, limit: int = Query(12, ge=1, le=60)):
    b = base()
    if not b["spots"]:
        raise HTTPException(503, "The ski lines have not been worked out yet (pipeline/spots.py)")
    v = _live if _live.get("stamp") == b["stamp"] else None
    if mode not in ("terrain", "powder") and not v:
        raise HTTPException(503, "Snow and weather are still loading; try again in a few minutes, or look at the best terrain")
    ok = np.ones(len(b["spots"]), bool)
    if steep in STEEP:
        ok &= (b["slope"] >= STEEP[steep][0]) & (b["slope"] < STEEP[steep][1])
    if tree == "glade":
        ok &= b["glade"]
    elif tree != "any":
        ok &= np.nan_to_num(b[f"tree_{tree}"]) >= TREE_SHARE
    ok &= b["drop"] >= min_drop
    if max_walk:
        ok &= b["walk"] <= max_walk
    if not private:
        ok &= b["public"] >= OPEN_LAND
    if unmapped:
        ok &= ~b["known"]
    if bbox:
        try:
            w, s, e, n = (float(x) for x in bbox.split(","))
        except ValueError:
            raise HTTPException(422, "bbox must be west,south,east,north")
        ok &= (b["lon"] >= w) & (b["lon"] <= e) & (b["lat"] >= s) & (b["lat"] <= n)
    steep_hidden = 0 if avalanche else int((ok & b["hazard"]).sum())
    if not avalanche:
        ok &= ~b["hazard"]
    store = request.app.state.store
    own = {}     # nothing about anyone's own skiing on the public map
    if store:
        mine, been = yours(b, store)
        own = {"hidden_skied": 0 if skied_too else int((ok & (mine >= SKIED_SHARE)).sum())}
        if not skied_too:
            ok &= mine < SKIED_SHARE
    total, parts = score(b, v, mode)
    order = [int(i) for i in np.lexsort((-b["terrain"], -total.round(1))) if ok[i]]
    peaks, faces, picked = Counter(), Counter(), []
    for i in order:     # not ten lines on the same mountain, nor (zoomed in) on the same face, nor two side by side
        peaks[b["peak"][i]] += 1
        if (bbox or peaks[b["peak"][i]] <= PER_PEAK) and faces[b["face"][i]] < PER_FACE and not crowded(b["pts"], i, picked):
            faces[b["face"][i]] += 1
            picked.append(i)
        if len(picked) == limit:
            break
    out = [shown(b, v, i, total, parts, *((mine, been) if store else ())) for i in picked]
    return {"mode": mode, "total": int(ok.sum()), "checked": len(b["spots"]), **own, "hidden_avalanche": steep_hidden, "readiness": readiness(b, v),
            "updated": v and v["at"], "times": v and v["times"], "spots": out}


def keep(v: dict):
    try:
        SAVED.parent.mkdir(parents=True, exist_ok=True)
        tmp = SAVED.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(json.dumps({k: {"array": x.tolist()} if isinstance(x, np.ndarray) else x for k, x in v.items()}).encode(), 5))
        tmp.replace(SAVED)
    except OSError as e:
        log.warning("ski spots: not saved: %s", e)


def kept(b: dict) -> dict:
    """What keep() saved, if it is about these lines and not too old. The page says how old it is."""
    try:
        v = json.loads(gzip.decompress(SAVED.read_bytes()))
        v = {k: np.array(x["array"], float) if isinstance(x, dict) and "array" in x else x for k, x in v.items()}
        v["stamp"] = tuple(v["stamp"])
        n = len(b["spots"])
        return v if v["stamp"] == b["stamp"] and 0 <= time.time() - v["at"] < SAVED_FOR and len(v["state"]) == n and all(len(x) == n for x in v.values() if isinstance(x, np.ndarray)) else {}
    except (OSError, EOFError, ValueError, KeyError, TypeError):
        return {}


async def background():
    global _live
    b = await asyncio.to_thread(base)          # the first search shouldn't wait for the file
    if b["spots"]:
        _live = await asyncio.to_thread(kept, b)
    fresh = False
    await asyncio.sleep(20)      # let the snow layers load first
    while True:
        try:
            b = await asyncio.to_thread(base)
            if b["spots"]:
                _live = await asyncio.to_thread(update, b)
                fresh = True
                await asyncio.to_thread(keep, _live)
                log.info("ski spots scored: %s", readiness(b, _live))
        except Exception as e:
            log.warning("ski spots: %s: %s", type(e).__name__, e)
        await asyncio.sleep(1800 if fresh else 300)
