"""Photos and videos from Immich, placed on the activity they were taken during.

A photo with a location belongs to an activity if it was taken while it was being recorded and its own location is
close to where the track was at that moment. That keeps out photos sent by other people, screenshots and the like.
A photo or video WITHOUT a location belongs to the activity it was taken during (start to end, no slack) when it
comes from one of your own cameras (PHOTO_OWN_CAMERAS). It gets the track's place at that moment when the track
has points at most 5 minutes apart there, marked "approx"; otherwise it is listed with no place at all.
Only those photos can be fetched through this app; everything else in Immich stays behind its login.
With PHOTO_SCOPE=all, every photo that has a location is on the map too, wherever it was taken.

Off unless there's an API key (see setup_photos.py).
"""
from __future__ import annotations

import bisect
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from .data import haversine

log = logging.getLogger("track-map")

IMMICH_URL = os.getenv("IMMICH_URL", "http://localhost:2283")
KEY_FILE = Path(os.getenv("IMMICH_KEY_FILE", "./secrets/immich-key"))
REFRESH_SECONDS = int(os.getenv("PHOTO_REFRESH_SECONDS", "1800"))
SHOW_ALL = os.getenv("PHOTO_SCOPE", "tracks") == "all"
# Comma separated camera models, as Immich reads them from the EXIF Model tag (case ignored). Their photos and
# videos without a location are still put on the activity they were taken during. Default: "iPhone 14 Pro,X70".
# Set PHOTO_OWN_CAMERAS to your own list in the environment (compose.yml).
OWN_CAMERAS = {c.strip().lower() for c in os.getenv("PHOTO_OWN_CAMERAS", "iPhone 14 Pro,X70").split(",") if c.strip()}
# The X70 saves no time zone, so its wall clock is read in this zone (same as ~/photo-locations/geotag.py).
CAMERA_TZ = ZoneInfo("America/New_York")
MARGIN_S = 120          # just before pressing start / after pressing stop
MAX_DISTANCE_M = 750    # phone locations can be a few hundred meters off
MAX_GAP_S = 300         # a photo without a location gets the track's place only between points this close in time


def key() -> str | None:
    try:
        return KEY_FILE.read_text().strip() or None
    except OSError:
        return None


def taken_at(a: dict, e: dict) -> float | None:
    """Unix time of an asset. Without a saved time zone, the wall clock is read as CAMERA_TZ."""
    if e.get("timeZone"):
        return datetime.fromisoformat(e["dateTimeOriginal"].replace("Z", "+00:00")).timestamp()
    wall = a.get("localDateTime")
    if not wall:
        return None
    return datetime.fromisoformat(wall.replace("Z", "+00:00")).replace(tzinfo=CAMERA_TZ).timestamp()


def fetch_all(api_key: str) -> list[dict]:
    """Timeline photos and videos with a time: the ones with a location (images with a saved time zone, as before),
    and the ones from OWN_CAMERAS without one (lat and lon None). Archived and locked assets aren't included."""
    out, page = [], 1
    while page:
        r = requests.post(f"{IMMICH_URL}/api/search/metadata", headers={"x-api-key": api_key}, timeout=60,
                          json={"visibility": "timeline", "withExif": True, "size": 1000, "page": page})
        r.raise_for_status()
        assets = r.json()["assets"]
        for a in assets["items"]:
            e = a.get("exifInfo") or {}
            if not e.get("dateTimeOriginal"):
                continue
            video = a.get("type") == "VIDEO"
            base = {"id": a["id"], "type": "video" if video else "image", "camera": e.get("model")}
            if e.get("latitude") is not None and e.get("longitude") is not None:
                if video or not e.get("timeZone"):   # photos with a location: unchanged rules
                    continue
                out.append({**base, "t": taken_at(a, e), "lat": e["latitude"], "lon": e["longitude"]})
            elif (e.get("model") or "").strip().lower() in OWN_CAMERAS:
                t = taken_at(a, e)
                if t is not None:
                    out.append({**base, "t": t, "lat": None, "lon": None})
        page = int(assets["nextPage"]) if assets.get("nextPage") else None
    return out


def position(track: dict, t: float) -> tuple[float, float, float | None]:
    """(lat, lon, distance so far) at t seconds into the track, clamped to its ends."""
    ts = track["t"]
    i = bisect.bisect_right(ts, t)
    if i == 0 or i == len(ts):
        k = 0 if i == 0 else -1
        return track["lat"][k], track["lon"][k], track["d"][k]
    f = (t - ts[i - 1]) / (ts[i] - ts[i - 1])

    def mix(k):
        a, b = track[k][i - 1], track[k][i]
        return None if a is None or b is None else a + f * (b - a)
    return mix("lat"), mix("lon"), mix("d")


def spot(track: dict, t: float) -> tuple[float, float, float | None] | None:
    """Where the track was at t seconds into it, for a photo with no location. None inside a gap longer than
    MAX_GAP_S, outside the track, or where the track has no position."""
    ts = track["t"]
    if not ts or t < ts[0] or t > ts[-1]:
        return None
    i = bisect.bisect_left(ts, t)            # ts[i] >= t
    if ts[i] == t:
        lo = hi = i
        f = 0.0
    else:
        lo, hi = i - 1, i
        if ts[hi] - ts[lo] > MAX_GAP_S:
            return None
        f = (t - ts[lo]) / (ts[hi] - ts[lo])

    def mix(k):
        a, b = track[k][lo], track[k][hi]
        return None if a is None or b is None else a + f * (b - a)
    lat, lon = mix("lat"), mix("lon")
    if lat is None or lon is None:
        return None
    return lat, lon, mix("d")


def match(photos: list[dict], activities: list[tuple[str, float, dict]]) -> dict[str, list[dict]]:
    """Activity id -> its photos in order. activities: (id, start time, detail track)."""
    located = sorted((p for p in photos if p["lat"] is not None), key=lambda p: p["t"])
    loose = sorted((p for p in photos if p["lat"] is None), key=lambda p: p["t"])
    lt = [p["t"] for p in located]
    ot = [p["t"] for p in loose]
    best: dict[str, tuple[tuple, str, dict]] = {}  # each photo goes to one activity only: the closest, or the first
    for aid, start, track in activities:
        lo = bisect.bisect_left(lt, start - MARGIN_S)
        hi = bisect.bisect_right(lt, start + track["t"][-1] + MARGIN_S)
        for p in located[lo:hi]:
            lat, lon, dist = position(track, p["t"] - start)
            off = haversine(lat, lon, p["lat"], p["lon"])
            if off <= MAX_DISTANCE_M and (p["id"] not in best or (False, off) < best[p["id"]][0]):
                best[p["id"]] = ((False, off), aid, _entry(p, start, dist, False, p["lat"], p["lon"]))
        lo = bisect.bisect_left(ot, start)
        hi = bisect.bisect_right(ot, start + track["t"][-1])
        for p in loose[lo:hi]:
            found = spot(track, p["t"] - start)
            rank = (found is None, 0.0)
            if p["id"] not in best or rank < best[p["id"]][0]:
                if found is None:
                    best[p["id"]] = (rank, aid, _entry(p, start, None, True))
                else:
                    best[p["id"]] = (rank, aid, _entry(p, start, found[2], True, found[0], found[1]))
    out: dict[str, list[dict]] = {}
    for _, aid, p in sorted(best.values(), key=lambda b: b[2]["t"]):
        out.setdefault(aid, []).append(p)
    return out


def _entry(p: dict, start: float, dist: float | None, approx: bool, lat: float | None = None,
           lon: float | None = None) -> dict:
    e = {"id": p["id"], "t": round(p["t"]), "elapsed": max(0, round(p["t"] - start)),
         "at": None if dist is None else round(dist), "camera": p["camera"], "type": p.get("type", "image"),
         "approx": approx}
    if lat is not None and lon is not None:
        e["lon"], e["lat"] = round(lon, 6), round(lat, 6)
    return e


class Photos:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.all: list[dict] = []
        self.by_activity: dict[str, list[dict]] = {}
        self.allowed: set[str] = set()
        self.fetched = 0.0
        self.error: str | None = None

    def refresh(self, activities: list[tuple[str, float, dict]]) -> None:
        """Called after each activity refresh. Re-reads Immich less often, since that's the slow part."""
        k = key()
        if not k:
            with self.lock:
                self.all, self.by_activity, self.allowed, self.fetched, self.error = [], {}, set(), 0.0, None
            return
        if time.time() - self.fetched >= REFRESH_SECONDS:
            try:
                self.all, self.fetched, self.error = fetch_all(k), time.time(), None
            except (requests.RequestException, KeyError, ValueError) as e:  # Immich down: keep the last good set
                self.error = type(e).__name__
                log.warning("photos: %s", e)
        by = match(self.all, activities)
        with self.lock:
            self.by_activity, self.allowed = by, {p["id"] for ps in by.values() for p in ps}
            if SHOW_ALL:
                self.allowed |= {p["id"] for p in self.all if p["lat"] is not None}
        log.info("photos: %d on %d activities", len(self.allowed), len(by))

    def everywhere(self) -> list[dict]:
        """Every photo with a location this app may show, oldest first, with the activity it belongs to (if any)."""
        with self.lock:
            activity = {p["id"]: aid for aid, ps in self.by_activity.items() for p in ps}
            return [{"id": p["id"], "t": round(p["t"]), "lon": round(p["lon"], 6), "lat": round(p["lat"], 6),
                     "camera": p["camera"], "activity": activity.get(p["id"])}
                    for p in sorted(self.all, key=lambda p: p["t"])
                    if p["id"] in self.allowed and p["lat"] is not None]

    def image(self, photo_id: str, size: str) -> tuple[bytes, str] | None:
        k = key()
        if not k or photo_id not in self.allowed:
            return None
        r = requests.get(f"{IMMICH_URL}/api/assets/{photo_id}/thumbnail", params={"size": size},
                         headers={"x-api-key": k}, timeout=30)
        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/"):
            log.warning("photo %s: Immich answered %s", photo_id, r.status_code)
            return None
        return r.content, r.headers["content-type"]
