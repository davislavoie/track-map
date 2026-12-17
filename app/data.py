"""Read activities from InfluxDB (garmin_data) and shape them for the map.

Sources, all in the ActivityGPS measurement, keyed by the ActivityID tag:
  - Garmin watch activities (garmin-fetch-data), with a matching ActivitySummary row
  - Strava / AllTrails GPX imports (GPX_ingest), with a thinner summary

Each activity is fetched once and cached on disk (activities don't change after upload);
the summaries are re-read on every refresh since they're small.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from pathlib import Path

import requests

log = logging.getLogger("track-map")

INFLUX_URL = os.getenv("INFLUX_URL", "http://localhost:8086")
INFLUX_DB = os.getenv("INFLUX_DB", "garmin_data")
CACHE_DIR = Path(os.getenv("CACHE_DIR", "./cache"))
DATA_DIR = Path(os.getenv("DATA_DIR") or CACHE_DIR.resolve().parent / "userdata")   # saved routes, segments, goals, own zones: back this up
CACHE_VERSION = 4  # bump when the cached activity format changes

OVERVIEW_TOLERANCE_M = 8    # simplification for the all-tracks map
DETAIL_MAX_POINTS = 4000    # cap for the selected track + its charts

# Activity type -> map category. Five colored groups plus Other (see static/app.js for colors).
CATEGORY_OF = {
    "ride": {"cycling", "road_biking", "mountain_biking", "gravel_cycling", "e_bike_mountain",
             "e_bike_fitness", "bmx", "cyclocross", "downhill_biking", "recumbent_cycling"},
    "run": {"running", "trail_running", "treadmill_running", "track_running", "street_running",
            "ultra_run", "obstacle_run"},
    "hike": {"hiking", "walking", "casual_walking", "speed_walking", "mountaineering", "rucking"},
    "ski": {"resort_skiing", "backcountry_skiing", "backcountryski", "resort_skiing_snowboarding",
            "resort_snowboarding", "backcountry_snowboarding", "cross_country_skiing",
            "skate_skiing", "classic_skiing", "snowshoeing", "skiing"},
    "water": {"snorkeling", "swimming", "open_water_swimming", "lap_swimming", "kayaking",
              "stand_up_paddleboarding", "paddling", "rowing", "whitewater_rafting_kayaking",
              "surfing", "boating", "sailing"},
}
TYPE_KEYWORDS = [  # for GPX imports with no real type: guess from the name
    ("backcountry_skiing", ("skin", "ski", "splitboard")),
    ("running", ("run", "jog")),
    ("cycling", ("ride", "bike", "cycling", "ebike")),
    ("hiking", ("hike", "trail", "summit", "mount", "peak", "notch", "loop")),
    ("walking", ("walk",)),
    ("snorkeling", ("snorkel",)),
    ("swimming", ("swim",)),
    ("kayaking", ("kayak", "paddle")),
]


def category_of(activity_type: str) -> str:
    for cat, types in CATEGORY_OF.items():
        if activity_type in types:
            return cat
    return "other"


OTHER_TYPES = {"multi_sport", "pickleball", "volleyball", "strength_training", "yoga", "tennis", "golf",
               "other", "indoor_cardio", "hiit", "climbing", "bouldering", "indoor_climbing"}


def is_known_type(activity_type: str | None) -> bool:
    """A real Garmin activity type (GPX imports put a name slug in this field instead)."""
    return bool(activity_type) and (category_of(activity_type) != "other" or activity_type in OTHER_TYPES)


def guess_type(name: str, avg_speed: float | None) -> str:
    n = (name or "").lower()
    for t, words in TYPE_KEYWORDS:
        if any(w in n for w in words):
            return t
    if avg_speed is not None:
        if avg_speed < 1.9:
            return "hiking"
        if avg_speed < 3.6:
            return "running"
        return "cycling"
    return "other"


def pretty_name(raw: str | None) -> str:
    """'morning_hike_at_camels_hump_trail_(1)' -> 'Morning Hike at Camels Hump Trail'."""
    if not raw:
        return "Untitled"
    if " " in raw or any(c.isupper() for c in raw):
        return raw.strip()
    s = re.sub(r"_?\(\d+\)$", "", raw).replace("_", " ").strip()
    small = {"at", "of", "and", "the", "to", "in", "on", "a", "via"}
    words = s.split()
    return " ".join(w if (i and w in small) else w[:1].upper() + w[1:] for i, w in enumerate(words)) or "Untitled"


# ---------------------------------------------------------------- InfluxDB

def influx(q: str) -> list[dict]:
    r = requests.get(f"{INFLUX_URL}/query", params={"db": INFLUX_DB, "q": q, "epoch": "s"}, timeout=120)
    r.raise_for_status()
    res = r.json()["results"][0]
    if "error" in res:
        raise RuntimeError(res["error"])
    return res.get("series", [])


def rows(series: dict) -> list[dict]:
    cols = series["columns"]
    return [dict(zip(cols, v)) for v in series["values"]]


def esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


# ---------------------------------------------------------------- geometry

R_EARTH = 6371008.8


def haversine(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(min(1.0, math.sqrt(a)))


def simplify(coords: list[tuple[float, float]], tol_m: float) -> list[int]:
    """Douglas-Peucker on lon/lat; returns the indices kept. Iterative (tracks can be 20k points)."""
    n = len(coords)
    if n < 3:
        return list(range(n))
    lat0 = math.radians(sum(c[1] for c in coords) / n)
    kx, ky = math.cos(lat0) * math.pi / 180 * R_EARTH, math.pi / 180 * R_EARTH
    xy = [(c[0] * kx, c[1] * ky) for c in coords]
    keep = bytearray(n)
    keep[0] = keep[-1] = 1
    stack = [(0, n - 1)]
    tol2 = tol_m * tol_m
    while stack:
        a, b = stack.pop()
        ax, ay = xy[a]
        bx, by = xy[b]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        best, idx = -1.0, -1
        for i in range(a + 1, b):
            px, py = xy[i]
            if L2 == 0:
                d2 = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
                d2 = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d2 > best:
                best, idx = d2, i
        if best > tol2:
            keep[idx] = 1
            stack.append((a, idx))
            stack.append((idx, b))
    return [i for i in range(n) if keep[i]]


# ---------------------------------------------------------------- stats from points

def elevation_gain_loss(alts: list[float], threshold: float = 4.0) -> tuple[float, float]:
    """Hysteresis: only count a climb/descent once it exceeds `threshold` m (filters GPS jitter)."""
    alts = [a for a in alts if a is not None]
    if len(alts) < 2:
        return 0.0, 0.0
    gain = loss = 0.0
    ref = alts[0]
    for a in alts[1:]:
        if a - ref >= threshold:
            gain += a - ref
            ref = a
        elif ref - a >= threshold:
            loss += ref - a
            ref = a
    return gain, loss


def point_stats(pts: dict) -> dict:
    t, dist, alt, hr, spd = pts["t"], pts["d"], pts["e"], pts["hr"], pts["v"]
    n = len(t)
    elapsed = t[-1] - t[0] if n else 0
    moving = 0.0
    seg_speeds = []
    for i in range(1, n):
        dt = t[i] - t[i - 1]
        dd = dist[i] - dist[i - 1]
        if 0 < dt <= 60:
            v = dd / dt
            if v >= 0.4:
                moving += dt
            if dt >= 1:
                seg_speeds.append(v)
    distance = dist[-1] if n else 0.0
    gain, loss = elevation_gain_loss(alt)
    hrs = [h for h in hr if h]
    sp = [s for s in spd if s is not None] or seg_speeds
    max_speed = None
    if sp:  # 98th percentile: GPS spikes otherwise win
        sp = sorted(sp)
        max_speed = sp[min(len(sp) - 1, int(len(sp) * 0.98))]
    alts = [a for a in alt if a is not None]
    return {
        "distance": distance,
        "elapsed": elapsed,
        "moving": moving or elapsed,
        "gain": gain,
        "loss": loss,
        "avg_hr": sum(hrs) / len(hrs) if hrs else None,
        "max_hr": max(hrs) if hrs else None,
        "max_speed": max_speed,
        "min_ele": min(alts) if alts else None,
        "max_ele": max(alts) if alts else None,
    }


# ---------------------------------------------------------------- one activity

def fetch_points(activity_id: str) -> dict | None:
    series = influx(
        "SELECT Latitude, Longitude, Altitude, HeartRate, Speed, Distance, Device, ActivityName, ActivitySelector "
        f"FROM ActivityGPS WHERE ActivityID = '{esc(activity_id)}'")
    if not series:
        return None
    pts = {"t": [], "lat": [], "lon": [], "e": [], "hr": [], "v": [], "d": []}
    device = name = selector = None
    for r in rows(series[0]):
        lat, lon = r["Latitude"], r["Longitude"]
        if lat is None or lon is None or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
            continue
        device = device or r.get("Device")
        name = name or r.get("ActivityName")
        selector = selector or r.get("ActivitySelector")
        pts["t"].append(r["time"])
        pts["lat"].append(lat)
        pts["lon"].append(lon)
        pts["e"].append(r["Altitude"])
        pts["hr"].append(r["HeartRate"])
        pts["v"].append(r["Speed"])
        pts["d"].append(r["Distance"])
    if len(pts["t"]) < 2:
        return None
    # Fill in cumulative distance where the source didn't record it.
    if any(d is None for d in pts["d"]):
        total, prev = 0.0, None
        for i in range(len(pts["t"])):
            if prev is not None:
                total += haversine(pts["lat"][prev], pts["lon"][prev], pts["lat"][i], pts["lon"][i])
            pts["d"][i] = total
            prev = i
    # Selector is '20250512T195229UTC-straight_into_the_ocean': for GPX imports the part after
    # 'UTC-' is the file's title, while ActivityName is just the sport.
    title = selector.split("UTC-", 1)[1] if selector and "UTC-" in selector else None
    return {"points": pts, "device": device, "gps_name": name, "title": title}


def build_activity(activity_id: str) -> dict | None:
    raw = fetch_points(activity_id)
    if raw is None:
        return None
    pts = raw["points"]
    coords = list(zip(pts["lon"], pts["lat"]))
    overview = [[round(coords[i][0], 5), round(coords[i][1], 5)] for i in simplify(coords, OVERVIEW_TOLERANCE_M)]

    # Detail track: shape-preserving simplification, then a stride cap.
    idx = simplify(coords, 1.5) if len(coords) > DETAIL_MAX_POINTS else list(range(len(coords)))
    if len(idx) > DETAIL_MAX_POINTS:
        step = len(idx) / DETAIL_MAX_POINTS
        idx = sorted({idx[int(k * step)] for k in range(DETAIL_MAX_POINTS)} | {idx[-1]})
    t0 = pts["t"][0]

    def r(x, nd):
        return None if x is None else round(x, nd)

    detail = {
        "lon": [round(pts["lon"][i], 6) for i in idx],
        "lat": [round(pts["lat"][i], 6) for i in idx],
        "t": [pts["t"][i] - t0 for i in idx],
        "d": [r(pts["d"][i], 1) for i in idx],
        "e": [r(pts["e"][i], 1) for i in idx],
        "hr": [r(pts["hr"][i], 0) for i in idx],
        "v": [r(pts["v"][i], 2) for i in idx],
    }
    if all(v is None for v in detail["v"]):
        detail["v"] = None
    if all(v is None for v in detail["hr"]):
        detail["hr"] = None
    if all(v is None for v in detail["e"]):
        detail["e"] = None

    lons, lats = pts["lon"], pts["lat"]
    return {
        "v": CACHE_VERSION,
        "id": activity_id,
        "start": t0,
        "device": raw["device"],
        "gps_name": raw["gps_name"],
        "title": raw["title"],
        "bbox": [min(lons), min(lats), max(lons), max(lats)],
        "start_pt": [round(lons[0], 5), round(lats[0], 5)],
        "computed": point_stats(pts),
        "overview": overview,
        "detail": detail,
        "points": len(pts["t"]),
    }


# ---------------------------------------------------------------- summaries

SUMMARY_FIELDS = [
    "activityName", "activityType", "locationName", "distance", "elapsedDuration", "movingDuration",
    "elevationGain", "elevationLoss", "averageHR", "maxHR", "averageSpeed", "maxSpeed", "calories",
    "aerobicTrainingEffect", "anaerobicTrainingEffect", "activityTrainingLoad", "vO2MaxValue", "lapCount",
    *[f"hrTimeInZone_{z}" for z in range(1, 6)], *[f"hrZoneLowBoundary_{z}" for z in range(1, 6)],
]


def fetch_summaries() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for s in influx(f"SELECT {', '.join(SUMMARY_FIELDS)} FROM ActivitySummary GROUP BY ActivityID"):
        aid = s["tags"]["ActivityID"]
        for r in rows(s):
            if r.get("activityName") == "END":
                continue
            prev = out.get(aid)
            # Keep the most complete row for each activity.
            if prev is None or sum(v is not None for v in r.values()) > sum(v is not None for v in prev.values()):
                out[aid] = r
    return out


def merge(act: dict, summ: dict | None) -> dict:
    """List entry for one activity: identity + headline stats. Garmin's numbers win over computed ones."""
    c = act["computed"]
    s = summ or {}
    gpx = act.get("device") in ("strava", "alltrails")
    name = (act.get("title") if gpx else None) or s.get("activityName") or act.get("gps_name")
    atype = s.get("activityType")
    if not is_known_type(atype):
        gps_name = (act.get("gps_name") or "").lower()
        atype = gps_name if is_known_type(gps_name) else guess_type(name or "", c["distance"] / c["moving"] if c["moving"] else None)
    nice = pretty_name(name)
    if nice.lower().replace(" ", "_") == atype:  # Garmin names some activities just "resort_skiing"
        nice = atype.replace("_", " ").title()

    def pick(key, fallback):
        v = s.get(key)
        return v if v not in (None, 0) else fallback

    zones = None
    if s.get("hrTimeInZone_1") is not None:
        zones = [{"zone": z, "seconds": s.get(f"hrTimeInZone_{z}") or 0, "low": s.get(f"hrZoneLowBoundary_{z}")}
                 for z in range(1, 6)]
    distance = pick("distance", c["distance"])
    moving = pick("movingDuration", c["moving"])
    return {
        "id": act["id"],
        "name": nice,
        "type": atype,
        "category": category_of(atype),
        "start": act["start"],
        "location": s.get("locationName"),
        "source": act.get("device") if act.get("device") in ("strava", "alltrails") else "garmin",
        "device": act.get("device"),
        "bbox": act["bbox"],
        "stats": {
            "distance": distance,
            "elapsed": pick("elapsedDuration", c["elapsed"]),
            "moving": moving,
            "gain": pick("elevationGain", c["gain"]),
            "loss": pick("elevationLoss", c["loss"]),
            "avg_speed": pick("averageSpeed", distance / moving if moving else None),
            "max_speed": pick("maxSpeed", c["max_speed"]),
            "avg_hr": pick("averageHR", c["avg_hr"]),
            "max_hr": pick("maxHR", c["max_hr"]),
            "calories": s.get("calories"),
            "aerobic_te": s.get("aerobicTrainingEffect"),
            "anaerobic_te": s.get("anaerobicTrainingEffect"),
            "training_load": s.get("activityTrainingLoad"),
            "min_ele": c["min_ele"],
            "max_ele": c["max_ele"],
        },
        "zones": zones,
    }


def dedupe(index: list[dict]) -> list[dict]:
    """Drop the same outing imported twice: starts within 2 min and distance within 3%.
    Keeps the Garmin copy when there is one (it has heart rate and the full summary)."""
    rank = {"garmin": 0, "strava": 1, "alltrails": 2}
    out: list[dict] = []
    for e in sorted(index, key=lambda e: rank.get(e["source"], 3)):
        d = e["stats"]["distance"] or 0
        if any(abs(o["start"] - e["start"]) <= 120 and abs((o["stats"]["distance"] or 0) - d) <= 0.03 * max(d, 1)
               for o in out):
            log.debug("duplicate skipped: %s %s", e["id"], e["name"])
            continue
        out.append(e)
    return sorted(out, key=lambda e: e["start"], reverse=True)


# ---------------------------------------------------------------- the store

class Store:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.acts: dict[str, dict] = {}     # id -> cached activity (with detail)
        self.index: list[dict] = []         # list entries, newest first
        self.tracks: dict = {"type": "FeatureCollection", "features": []}
        self.updated = 0.0      # when the activities last changed: everything worked out from them is kept until then
        self.checked = 0.0      # when the database last answered
        self.error: str | None = None
        CACHE_DIR.mkdir(parents=True, exist_ok=True)

    def _load_cached(self, aid: str) -> dict | None:
        p = CACHE_DIR / f"{aid}.json"
        if p.exists():
            try:
                act = json.loads(p.read_text())
                if act.get("v") == CACHE_VERSION:
                    return act
            except (OSError, ValueError):
                pass
        return None

    def refresh(self) -> None:
        t0 = time.time()
        ids = [r["value"] for s in influx('SHOW TAG VALUES FROM ActivityGPS WITH KEY = "ActivityID"') for r in rows(s)]
        summaries = fetch_summaries()
        acts, new = {}, 0
        for aid in ids:
            act = self.acts.get(aid) or self._load_cached(aid)
            if act is None:
                try:
                    act = build_activity(aid)
                except Exception as e:  # one bad activity shouldn't sink the map
                    log.warning("activity %s failed: %s", aid, e)
                    continue
                if act is None:
                    continue
                (CACHE_DIR / f"{aid}.json").write_text(json.dumps(act, separators=(",", ":")))
                new += 1
            acts[aid] = act
        index = dedupe(sorted((merge(a, summaries.get(aid)) for aid, a in acts.items()), key=lambda x: x["start"], reverse=True))
        features = [{
            "type": "Feature",
            "id": i,  # numeric feature id for hover state
            "properties": {"id": e["id"], "category": e["category"], "year": time.gmtime(e["start"]).tm_year},
            "geometry": {"type": "LineString", "coordinates": acts[e["id"]]["overview"]},
        } for i, e in enumerate(index)]
        with self.lock:
            if not self.updated or index != self.index or any(self.acts.get(k) is not a for k, a in acts.items()) or len(acts) != len(self.acts):
                self.acts, self.index = acts, index
                self.tracks = {"type": "FeatureCollection", "features": features}
                self.updated = time.time()
            self.checked, self.error = time.time(), None
        log.info("refreshed %d activities (%d new) in %.1fs", len(acts), new, time.time() - t0)

    def tracks_by_id(self) -> list[tuple[str, float, dict]]:
        with self.lock:
            return [(e["id"], self.acts[e["id"]]["start"], self.acts[e["id"]]["detail"]) for e in self.index]

    def detail(self, aid: str) -> dict | None:
        with self.lock:
            act = self.acts.get(aid)
            entry = next((e for e in self.index if e["id"] == aid), None)
        if not act or not entry:
            return None
        return {**entry, "track": act["detail"]}
