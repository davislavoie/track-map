"""track-map: every GPS activity in InfluxDB on one map.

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
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Literal

# GDAL keeps raster blocks in memory, by default up to 5% of the machine's (3 GB here). It reads its settings when first used, so this
# comes before the features. Block caches only save unpacking a block again: 256 MB holds the area somebody is looking at.
os.environ.setdefault("GDAL_CACHEMAX", "256")

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response

from . import features, fetch
from .data import CACHE_DIR, Store
from .delivery import Deliver, PhotoCache, Static
from .photos import Photos, key as photo_key

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("track-map")

REFRESH_SECONDS = int(os.getenv("REFRESH_SECONDS", "600"))
STATIC = Path(__file__).resolve().parent.parent / "static"
store = Store()
photos = Photos()
pictures = PhotoCache(CACHE_DIR / "photos", float(os.getenv("PHOTO_CACHE_GB", "2")) * 1e9)
static = Static(STATIC, data=("api/features", "api/activities", "api/photos"))   # what app.js fetches first
FEATURES = features.load()


async def prune_downloads():
    while True:
        try:
            n = await asyncio.to_thread(fetch.prune)
            if n:
                log.info("download cache: deleted %d old copies", n)
        except Exception as e:
            log.warning("download cache: %s", e)
        await asyncio.sleep(86400)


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


async def warm_up():
    """Do ahead of time what the first visitor would otherwise wait for."""
    while not store.updated:
        await asyncio.sleep(.2)
    jobs = [static.page, overview, *(partial(f.warm_up, store) for f in FEATURES if hasattr(f, "warm_up"))]
    for job in jobs:
        try:
            await asyncio.to_thread(job)
        except Exception as e:
            log.warning("warm-up: %s", e)


@asynccontextmanager
async def lifespan(_app):
    tasks = [asyncio.create_task(refresher()), asyncio.create_task(warm_up()), asyncio.create_task(prune_downloads())]
    tasks += [asyncio.create_task(f.background()) for f in FEATURES if hasattr(f, "background")]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="track-map", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(Deliver)
app.state.store = store   # features read activities from here: request.app.state.store
for f in FEATURES:
    if hasattr(f, "router"):
        app.include_router(f.router, prefix="/api")


@app.get("/api/features")
def feature_list():
    """Front-end modules to load: static/features/<name>.js"""
    return sorted(p.stem for p in (STATIC / "features").glob("*.js") if not p.stem.startswith("_"))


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


@app.get("/api/activities")
def activities():
    if not store.updated:
        return JSONResponse({"activities": [], "tracks": store.tracks, "updated": 0, "loading": True, "error": store.error}, status_code=503)
    return Response(overview(), media_type="application/json", headers={"Cache-Control": "no-cache"})


@app.get("/api/activities/{activity_id}")
def activity(activity_id: str):
    d = store.detail(activity_id)
    if d is None:
        raise HTTPException(404, "No such activity")
    return JSONResponse(d, headers={"Cache-Control": "max-age=300"})


@app.get("/api/activities/{activity_id}/photos")
def activity_photos(activity_id: str):
    return JSONResponse(photos.by_activity.get(activity_id, []), headers={"Cache-Control": "no-cache"})


@app.get("/api/photos")
def all_photos():
    return JSONResponse(photos.everywhere(), headers={"Cache-Control": "no-cache"})


@app.get("/api/photos/{photo_id}/{size}")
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


@app.get("/api/status")
def status():
    return {"activities": len(store.index), "updated": store.checked,
            "age_seconds": round(time.time() - store.checked) if store.checked else None, "error": store.error,
            "photos": len(photos.allowed), "photo_error": photos.error}


@app.get("/")
def index():
    return Response(static.page(), media_type="text/html", headers={"Cache-Control": "no-cache"})


app.mount("/", static, name="static")
