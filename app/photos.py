"""Photos from Immich, placed on the activity they were taken during.

A photo belongs to an activity if it was taken while it was being recorded and its own location is close to
where the track was at that moment. That keeps out photos sent by other people, screenshots and the like.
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

import requests

from .data import haversine

log = logging.getLogger("track-map")

IMMICH_URL = os.getenv("IMMICH_URL", "http://localhost:2283")
KEY_FILE = Path(os.getenv("IMMICH_KEY_FILE", "./secrets/immich-key"))
REFRESH_SECONDS = int(os.getenv("PHOTO_REFRESH_SECONDS", "1800"))
SHOW_ALL = os.getenv("PHOTO_SCOPE", "tracks") == "all"
MARGIN_S = 120          # just before pressing start / after pressing stop
MAX_DISTANCE_M = 750    # phone locations can be a few hundred meters off


def key() -> str | None:
    try:
        return KEY_FILE.read_text().strip() or None
    except OSError:
        return None


def fetch_all(api_key: str) -> list[dict]:
    """Every timeline photo with a time, time zone and location. Archived and locked photos aren't included."""
    out, page = [], 1
    while page:
        r = requests.post(f"{IMMICH_URL}/api/search/metadata", headers={"x-api-key": api_key}, timeout=60,
                          json={"type": "IMAGE", "visibility": "timeline", "withExif": True, "size": 1000, "page": page})
        r.raise_for_status()
        assets = r.json()["assets"]
        for a in assets["items"]:
            e = a.get("exifInfo") or {}
            if e.get("latitude") is None or e.get("longitude") is None or not e.get("dateTimeOriginal") or not e.get("timeZone"):
                continue
            out.append({
                "id": a["id"],
                "t": datetime.fromisoformat(e["dateTimeOriginal"].replace("Z", "+00:00")).timestamp(),
                "lat": e["latitude"], "lon": e["longitude"], "camera": e.get("model"),
            })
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


def match(photos: list[dict], activities: list[tuple[str, float, dict]]) -> dict[str, list[dict]]:
    """Activity id -> its photos in order. activities: (id, start time, detail track)."""
    photos = sorted(photos, key=lambda p: p["t"])
    times = [p["t"] for p in photos]
    best: dict[str, tuple[float, str, dict]] = {}  # each photo goes to the closest activity only
    for aid, start, track in activities:
        lo = bisect.bisect_left(times, start - MARGIN_S)
        hi = bisect.bisect_right(times, start + track["t"][-1] + MARGIN_S)
        for p in photos[lo:hi]:
            lat, lon, dist = position(track, p["t"] - start)
            off = haversine(lat, lon, p["lat"], p["lon"])
            if off <= MAX_DISTANCE_M and (p["id"] not in best or off < best[p["id"]][0]):
                best[p["id"]] = (off, aid, {
                    "id": p["id"], "t": round(p["t"]), "lon": round(p["lon"], 6), "lat": round(p["lat"], 6),
                    "elapsed": max(0, round(p["t"] - start)), "d": None if dist is None else round(dist), "camera": p["camera"],
                })
    out: dict[str, list[dict]] = {}
    for _, aid, p in sorted(best.values(), key=lambda b: b[2]["t"]):
        out.setdefault(aid, []).append(p)
    return out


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
                self.allowed |= {p["id"] for p in self.all}
        log.info("photos: %d on %d activities", len(self.allowed), len(by))

    def everywhere(self) -> list[dict]:
        """Every photo this app may show, oldest first, with the activity it belongs to (if any)."""
        with self.lock:
            activity = {p["id"]: aid for aid, ps in self.by_activity.items() for p in ps}
            return [{"id": p["id"], "t": round(p["t"]), "lon": round(p["lon"], 6), "lat": round(p["lat"], 6),
                     "camera": p["camera"], "activity": activity.get(p["id"])}
                    for p in sorted(self.all, key=lambda p: p["t"]) if p["id"] in self.allowed]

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
