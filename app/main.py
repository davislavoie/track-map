"""track-map: a map for finding backcountry ski terrain, with one person's GPS activities on top (mine.py) unless PUBLIC=1 (mode.py)."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

# GDAL keeps raster blocks in memory, by default up to 5% of the machine's (3 GB here). It reads its settings when first used, so this
# comes before the features. Block caches only save unpacking a block again: 256 MB holds the area somebody is looking at.
os.environ.setdefault("GDAL_CACHEMAX", "256")

from fastapi import FastAPI
from fastapi.responses import Response

from . import features, fetch
from .delivery import Deliver, Static
from .guard import SAFE, Guard
from .mode import NAME, PAGE, PUBLIC

mine = None
if not PUBLIC:
    from . import mine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("track-map")

STATIC = Path(__file__).resolve().parent.parent / "static"
static = Static(STATIC, data=("api/features", *(() if PUBLIC else ("api/activities", "api/photos"))), page=PAGE if PUBLIC else None)   # data: what app.js fetches first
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


async def warm_up():
    """Do ahead of time what the first visitor would otherwise wait for."""
    # search first and on its own: it needs nothing else, and the first search after a restart waited ~5 s for its index
    early = [f for f in FEATURES if getattr(f, "__name__", "").endswith(".places") and hasattr(f, "warm_up")]
    for f in early:
        asyncio.create_task(asyncio.to_thread(f.warm_up, None))
    while mine and not mine.store.updated:
        await asyncio.sleep(.2)
    jobs = [static.page, *([mine.overview] if mine else []), *(partial(f.warm_up, app.state.store) for f in FEATURES if hasattr(f, "warm_up") and f not in early)]
    for job in jobs:
        try:
            await asyncio.to_thread(job)
        except Exception as e:
            log.warning("warm-up: %s", e)


@asynccontextmanager
async def lifespan(_app):
    tasks = [asyncio.create_task(warm_up()), asyncio.create_task(prune_downloads()), *([asyncio.create_task(mine.refresher())] if mine else [])]
    tasks += [asyncio.create_task(f.background()) for f in FEATURES if hasattr(f, "background")]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title=NAME, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(Deliver)
if PUBLIC:
    app.add_middleware(Guard)
app.state.store = mine and mine.store   # features read activities from here: request.app.state.store. None on the public map
if mine:
    app.include_router(mine.router)
for f in FEATURES:
    if hasattr(f, "router"):
        app.include_router(f.router, prefix="/api")


SHELVED = {"segments", "stats"}   # tabs Davis never used (30 Dec 2026): off the page; their server code stays (notes and routes use it)


@app.get("/api/features")
def feature_list():
    """Front-end modules to load: static/features/<name>.js"""
    return sorted(p.stem for p in (STATIC / "features").glob("*.js") if not p.stem.startswith("_") and p.stem not in SHELVED and (not PUBLIC or p.stem in PAGE))


if PUBLIC:
    @app.get("/api/status")
    def status():
        return {"ok": True}


@app.get("/")
def index():
    page = static.page()
    head = {"Cache-Control": "no-cache"}
    if PUBLIC:
        head["Content-Security-Policy"] = f"{SAFE['Content-Security-Policy']}; script-src {static.scripts}; worker-src 'self' blob:"
    return Response(page, media_type="text/html", headers=head)


app.mount("/", static, name="static")
