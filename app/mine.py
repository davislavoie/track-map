"""One person's own data on top of the map: activities and tracks from InfluxDB, their photos from Immich.

Only loaded when PUBLIC is off (app/mode.py). The other personal features (heatmap, routes, segments, stats) are left out the same way.

  GET /api/activities       list entries + simplified tracks (GeoJSON) for the overview map
  GET /api/activities/{id}  one activity with its detailed track for the profile chart
  GET /api/activities/{id}/photos       Immich photos taken during it (see photos.py)
  GET /api/photos/{id}/{size}           one of those photos: thumbnail or preview
  GET /api/status           last refresh, counts
"""
import asyncio
import json
import logging
import os
import threading
import time
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response

from .data import CACHE_DIR, Store
from .delivery import PhotoCache
from .photos import Photos, key as photo_key

log = logging.getLogger("track-map")
REFRESH_SECONDS = int(os.getenv("REFRESH_SECONDS", "600"))
router = APIRouter(prefix="/api")
store = Store()
photos = Photos()
pictures = PhotoCache(CACHE_DIR / "photos", float(os.getenv("PHOTO_CACHE_GB", "2")) * 1e9)


async def refresher():
    while True:
        try:
            await asyncio.to_thread(store.refresh)
            await asyncio.to_thread(photos.refresh, store.tracks_by_id())
            if not photos.error:    # Immich down: the list may be empty, that doesn't mean the photos are gone
                await asyncio.to_thread(pictures.keep, set(photos.allowed))
        except Exception as e:  # InfluxDB down etc.: keep serving the last good data
            store.error = str(e)
            log.warning("refresh failed: %s", e)
        await asyncio.sleep(REFRESH_SECONDS if not store.error else 30)


_made: tuple = (None, None, b"")       # (store's updated time, photos.by_activity, the answer)
_made_lock = threading.Lock()


def overview() -> bytes:
    """Body of /api/activities, made once per change: half a megabyte takes a while to write out."""
    global _made
    with _made_lock:
        by = photos.by_activity
        if _made[0] != store.updated or _made[1] is not by:
            with store.lock:
                updated, index, tracks = store.updated, store.index, store.tracks
            body = {"activities": [{**brief(e), "photos": len(by.get(e["id"], ()))} for e in index], "tracks": tracks, "updated": updated}
            _made = (updated, by, json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode())
        return _made[2]


def brief(e: dict) -> dict:
    """Numbers as precise as they are shown: the database has 15 digits."""
    return {**e, "bbox": [round(v, 5) for v in e["bbox"]], "stats": {k: round(v, 3) if isinstance(v, float) else v for k, v in e["stats"].items()}}


@router.get("/activities")
def activities():
    if not store.updated:
        return JSONResponse({"activities": [], "tracks": store.tracks, "updated": 0, "loading": True, "error": store.error}, status_code=503)
    return Response(overview(), media_type="application/json", headers={"Cache-Control": "no-cache"})


@router.get("/activities/{activity_id}")
def activity(activity_id: str):
    d = store.detail(activity_id)
    if d is None:
        raise HTTPException(404, "No such activity")
    return JSONResponse(d, headers={"Cache-Control": "max-age=300"})


@router.get("/activities/{activity_id}/photos")
def activity_photos(activity_id: str):
    return JSONResponse(photos.by_activity.get(activity_id, []), headers={"Cache-Control": "no-cache"})


@router.get("/photos")
def all_photos():
    return JSONResponse(photos.everywhere(), headers={"Cache-Control": "no-cache"})


@router.get("/photos/{photo_id}/{size}")
def photo(photo_id: str, size: Literal["thumbnail", "preview"]):
    if photo_id not in photos.allowed or not photo_key():      # also when there is a copy here
        raise HTTPException(404, "No such photo")
    found = pictures.get(photo_id, size)
    if found is None:
        found = photos.image(photo_id, size)
        if found is None:
            raise HTTPException(404, "No such photo")
        pictures.put(photo_id, size, *found)
    return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=86400"})


@router.get("/status")
def status():
    return {"activities": len(store.index), "updated": store.checked,
            "age_seconds": round(time.time() - store.checked) if store.checked else None, "error": store.error,
            "photos": len(photos.allowed), "photo_error": photos.error}
