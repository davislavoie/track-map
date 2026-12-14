"""track-map: every GPS activity in InfluxDB on one map.

  GET /api/activities       list entries + simplified tracks (GeoJSON) for the overview map
  GET /api/activities/{id}  one activity with its detailed track for the profile chart
  GET /api/status           last refresh, counts
"""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .data import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("track-map")

REFRESH_SECONDS = int(os.getenv("REFRESH_SECONDS", "600"))
STATIC = Path(__file__).resolve().parent.parent / "static"
store = Store()


async def refresher():
    while True:
        try:
            await asyncio.to_thread(store.refresh)
        except Exception as e:  # InfluxDB down etc.: keep serving the last good data
            store.error = str(e)
            log.warning("refresh failed: %s", e)
        await asyncio.sleep(REFRESH_SECONDS if not store.error else 30)


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(refresher())
    yield
    task.cancel()


app = FastAPI(title="track-map", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.get("/api/activities")
def activities():
    with store.lock:
        body = {"activities": store.index, "tracks": store.tracks, "updated": store.updated}
    if not store.updated:
        return JSONResponse({**body, "loading": True, "error": store.error}, status_code=503)
    return JSONResponse(body, headers={"Cache-Control": "no-cache"})


@app.get("/api/activities/{activity_id}")
def activity(activity_id: str):
    d = store.detail(activity_id)
    if d is None:
        raise HTTPException(404, "No such activity")
    return JSONResponse(d, headers={"Cache-Control": "max-age=300"})


@app.get("/api/status")
def status():
    return {"activities": len(store.index), "updated": store.updated,
            "age_seconds": round(time.time() - store.updated) if store.updated else None, "error": store.error}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=STATIC), name="static")
