"""track-map: every GPS activity in InfluxDB on one map.

  GET /api/activities       list entries + simplified tracks (GeoJSON) for the overview map
  GET /api/activities/{id}  one activity with its detailed track for the profile chart
  GET /api/activities/{id}/photos       Immich photos taken during it (see photos.py)
  GET /api/photos/{id}/{size}           one of those photos: thumbnail or preview
  GET /api/status           last refresh, counts
"""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import features
from .data import Store
from .photos import Photos

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("track-map")

REFRESH_SECONDS = int(os.getenv("REFRESH_SECONDS", "600"))
STATIC = Path(__file__).resolve().parent.parent / "static"
store = Store()
photos = Photos()
FEATURES = features.load()


async def refresher():
    while True:
        try:
            await asyncio.to_thread(store.refresh)
            await asyncio.to_thread(photos.refresh, store.tracks_by_id())
        except Exception as e:  # InfluxDB down etc.: keep serving the last good data
            store.error = str(e)
            log.warning("refresh failed: %s", e)
        await asyncio.sleep(REFRESH_SECONDS if not store.error else 30)


@asynccontextmanager
async def lifespan(_app):
    tasks = [asyncio.create_task(refresher())]
    tasks += [asyncio.create_task(f.background()) for f in FEATURES if hasattr(f, "background")]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="track-map", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.state.store = store   # features read activities from here: request.app.state.store
for f in FEATURES:
    if hasattr(f, "router"):
        app.include_router(f.router, prefix="/api")


@app.get("/api/features")
def feature_list():
    """Front-end modules to load: static/features/<name>.js"""
    return sorted(p.stem for p in (STATIC / "features").glob("*.js") if not p.stem.startswith("_"))


@app.get("/api/activities")
def activities():
    with store.lock:
        body = {"activities": [{**e, "photos": len(photos.by_activity.get(e["id"], ()))} for e in store.index], "tracks": store.tracks, "updated": store.updated}
    if not store.updated:
        return JSONResponse({**body, "loading": True, "error": store.error}, status_code=503)
    return JSONResponse(body, headers={"Cache-Control": "no-cache"})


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
    found = photos.image(photo_id, size)
    if found is None:
        raise HTTPException(404, "No such photo")
    return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/status")
def status():
    return {"activities": len(store.index), "updated": store.updated,
            "age_seconds": round(time.time() - store.updated) if store.updated else None, "error": store.error,
            "photos": len(photos.allowed), "photo_error": photos.error}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=STATIC), name="static")
