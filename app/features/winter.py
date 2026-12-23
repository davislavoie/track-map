"""The Winter base map: bare trees on snow.

  GET /api/winter/{z}/{x}/{y}.jpg    512 px tiles

Far out it is a satellite picture from one clear March day (grid/winter.tif, pipeline/winter.py). From zoom 13 it is leaf-off aerial
photography, sharp enough to see single trees: Vermont 2011-2015 (50 cm, flown with snow on the mountains; read straight from the
state's public files) and New Hampshire 2015 (30 cm, the state's image service).

The pictures are toned, not invented: bare ground and leafless woods are lifted towards snow, evergreens (found by their infrared)
stay dark, colour casts go. So WHITE MEANS "no evergreens in the way", not "there is snow here": some of it was brown on the day.
Finished tiles are kept in GEO_DIR/winter, up to CACHE_GB.
"""
from __future__ import annotations

import asyncio
import io
import logging
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
import requests
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from PIL import Image
from rasterio.enums import Resampling
from rasterio.transform import from_bounds as from_bounds_tf
from rasterio.vrt import WarpedVRT
from rasterio.windows import from_bounds

from scipy.ndimage import binary_closing, binary_erosion, gaussian_filter

from ..fetch import HEADERS

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif")
os.environ.setdefault("GDAL_HTTP_MERGE_CONSECUTIVE_RANGES", "YES")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "3")
os.environ.setdefault("GDAL_HTTP_TIMEOUT", "25")

log = logging.getLogger("track-map")
router = APIRouter(prefix="/winter")
GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
CACHE = GEO / "winter"
READ_ONLY = os.getenv("GEO_READ_ONLY") == "1"   # the public map only reads the map data: new tiles are drawn each time, not kept
CACHE_GB = float(os.getenv("WINTER_CACHE_GB", "25"))
RAW, STYLE = "3", "4"          # folders: toned photos, and the same made even. Bump when that changes; others are pruned
VT = "/vsicurl/https://vtopendata-prd.s3.us-east-2.amazonaws.com/Imagery/STATEWIDE_2011-2015_50cm_LeafOFF_4Band.tif"
NH = "https://nhgeodata.unh.edu/image/rest/services/ImageServices/NH_2015_1ft_RGB/ImageServer/exportImage"
VT_BOX, NH_BOX = (-73.45, 42.72, -71.46, 45.02), (-72.56, 42.69, -70.70, 45.31)
REGION = (-73.5, 43.6, -71.0, 45.02)
PHOTO_ZOOM, MAX_ZOOM, SIZE = 13, 18, 512
FROM_PHOTOS = 11               # zoom 11 and 12 are put together from photo tiles too, when those are ready: sharper than the satellite
HALF = math.pi * 6378137
_local = threading.local()
_busy: dict = {}
_lock = threading.Lock()
_pool = ThreadPoolExecutor(12, thread_name_prefix="winter")      # a few threads that keep the big files open: opening one takes seconds


def tile_box(z, x, y):
    n = 2 * HALF / 2 ** z
    return -HALF + x * n, HALF - (y + 1) * n, -HALF + (x + 1) * n, HALF - y * n


def lonlat_box(b):
    f = lambda y: math.degrees(math.atan(math.sinh(y / 6378137)))
    return math.degrees(b[0] / 6378137), f(b[1]), math.degrees(b[2] / 6378137), f(b[3])


def touches(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def ramp(x, a, b):
    return np.clip((x - a) / (b - a), 0, 1)


# ------------------------------------------------------------ the look
def snowy(a: np.ndarray, flat=1.0) -> np.ndarray:
    """(4, h, w) red green blue infrared, 0-255 -> (h, w, 3) floats. Leafless woods and ground become snow, evergreens stay dark.
    flat: 0-1, where the ground is level enough to be water (shadows look just like it)."""
    r, g, b, n = a.astype("f4")
    light = .35 * r + .5 * g + .15 * b
    ndvi = (n - r) / (n + r + 1)
    ever = ramp(ndvi, .10, .30) * ramp(155 - light, 0, 50)
    snow = 255 * ramp(light, 12, 205) ** .58
    spruce = np.stack([14 + light * .46, 26 + light * .52, 31 + light * .55], -1)
    water = ramp(-ndvi, .12, .35) * ramp(95 - light, 0, 25) * flat          # dark and no infrared: slate blue
    out = np.stack([snow * .95, snow * .985, snow * 1.025 + 4], -1)
    out = out * (1 - ever[..., None]) + spruce * ever[..., None]
    out = out * (1 - water[..., None]) + np.array([104, 124, 146], "f4") * water[..., None]
    cast = np.stack([r, g, b], -1) / (light[..., None] + 1) - 1      # what is left of the colour: a hint, for roofs and fields
    return out * (1 + cast * .05)


def far(rgb: np.ndarray, relief: np.ndarray | None = None) -> np.ndarray:
    """The satellite picture in the same look, shaded by the terrain. (3, h, w) -> (h, w, 3)."""
    r, g, b = rgb.astype("f4")
    light = .35 * r + .5 * g + .15 * b
    x = ramp(light, 42, 190)[..., None]
    stops = np.array([0, .22, .5, 1]), np.array([[42, 60, 66], [128, 141, 150], [214, 221, 229], [250, 252, 255]], "f4")
    out = np.concatenate([np.interp(x, stops[0], stops[1][:, i]) for i in range(3)], -1)
    return out if relief is None else out * relief[..., None] ** np.array([1.15, 1.0, .8], 'f4')      # blue shadows


def relief(box):
    """(light, flat): 0.68 (in shade) to 1.07, soft light from the north-west; and 1 where the ground is level, 0 above 5 degrees."""
    p = GEO / "grid" / "dem.tif"
    if not p.exists():
        return None, 1.0
    ds = _open(str(p))
    pad, e = (box[2] - box[0]) / SIZE, 9
    z = ds.read(1, window=from_bounds(box[0] - e * pad, box[1] - e * pad, box[2] + e * pad, box[3] + e * pad, ds.transform), out_shape=(SIZE + 2 * e, SIZE + 2 * e), boundless=True,
                fill_value=ds.nodata, resampling=Resampling.average if pad > 10 else Resampling.cubic).astype("f4")
    ok = z != ds.nodata
    z = gaussian_filter(np.where(ok, z, 0), min(6, 1.4 * max(1, 10 / pad)))[e - 1:-(e - 1), e - 1:-(e - 1)]      # 10 m steps would draw a grid
    ok = ok[e - 1:-(e - 1), e - 1:-(e - 1)]
    cell = pad * math.cos(math.radians(lonlat_box(box)[1]))
    k = 1.0 + 1.2 * float(ramp(math.log2(max(pad, 1)), 3, 7))        # averaged far-out terrain is flat: exaggerate
    gy, gx = (z[2:, 1:-1] - z[:-2, 1:-1]) / (2 * cell), (z[1:-1, 2:] - z[1:-1, :-2]) / (2 * cell)
    flat = 1 - ramp(np.hypot(gx, gy), .03, .09)
    gx, gy = gx * k, gy * k
    n = np.sqrt(1 + gx ** 2 + gy ** 2)
    lit = (gx * .5 + gy * .5 + .7071) / n                            # sun from the NW, 45 degrees up; rows run south
    return np.where(ok[1:-1, 1:-1], np.clip(1 + (lit - .7071) * .62, .68, 1.07), 1), flat


def even(photo: np.ndarray, box) -> tuple[np.ndarray, bool]:
    """The photo's detail on the satellite picture's light: zooming in changes the sharpness and not the brightness, and one year's
    flight doesn't end in a line where the next begins. grid/winter_gain.tif (pipeline/winter_gain.py) is how much lighter or darker."""
    p = GEO / "grid" / "winter_gain.tif"
    if not p.exists():
        return photo, False
    ds = _open(str(p))
    with WarpedVRT(ds, crs="EPSG:3857", transform=from_bounds_tf(*box, SIZE, SIZE), width=SIZE, height=SIZE, resampling=Resampling.bilinear) as v:
        g = v.read(1).astype("f4") / 100
    out = photo.astype("f4") * np.where(g > 0, g, 1)[..., None]
    # second: is the evening-out known for (nearly) all of it? Only then is the tile kept.
    return np.where(out > 225, 225 + 30 * np.tanh((out - 225) / 30), out), bool((g > 0).mean() > .97)      # snow rolls off to white


# ------------------------------------------------------------ sources
def _open(path):
    """This thread's dataset (rasterio datasets are not thread-safe)."""
    d = _local.__dict__.setdefault("ds", {})
    if path not in d:
        d[path] = rasterio.open(path)
    return d[path]


def satellite(box):
    p = GEO / "grid" / "winter.tif"
    if not p.exists():
        return None
    ds = _open(str(p))
    # cubic, because close up these 10 m pixels are drawn large
    m = (box[2] - box[0]) / SIZE * 8                                  # 8 pixels extra: resampling goes wrong at the edge of a window
    a = ds.read(window=from_bounds(box[0] - m, box[1] - m, box[2] + m, box[3] + m, ds.transform), out_shape=(3, SIZE + 16, SIZE + 16), boundless=True, fill_value=0,
                resampling=Resampling.average if box[2] - box[0] > 10 * SIZE else Resampling.cubic)[:, 8:-8, 8:-8]
    return a if a.any() else None


def vermont(box):
    with WarpedVRT(_open(VT), crs="EPSG:3857", transform=from_bounds_tf(*box, SIZE, SIZE), width=SIZE, height=SIZE, resampling=Resampling.bilinear) as v:
        return v.read()


def new_hampshire(box):
    r = requests.get(NH, headers=HEADERS, timeout=30, params={"bbox": ",".join(f"{v:.2f}" for v in box), "bboxSR": 3857, "imageSR": 3857, "size": f"{SIZE},{SIZE}",
                                                             "format": "tiff", "pixelType": "U8", "interpolation": "RSP_BilinearInterpolation", "f": "image"})
    r.raise_for_status()
    with rasterio.MemoryFile(r.content) as m, m.open() as d:
        return d.read() if d.count == 4 else None


def from_children(folder, z, x, y):
    """A tile from four finished ones of the next zoom: instant, where reading the originals takes seconds."""
    kids = [CACHE / folder / str(z + 1) / str(2 * x + i) / f"{2 * y + j}.jpg" for j in (0, 1) for i in (0, 1)]
    if not all(k.exists() for k in kids):
        return None
    out = Image.new("RGB", (2 * SIZE, 2 * SIZE))
    for n, k in enumerate(kids):
        out.paste(Image.open(k), (SIZE * (n % 2), SIZE * (n // 2)))
    return out.resize((SIZE, SIZE), Image.Resampling.BOX)


def jpeg(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=84, optimize=True)
    return buf.getvalue()


def render(z, x, y) -> tuple[Image.Image | None, bool]:
    """(picture with the photos as they are, whether every source answered)"""
    box = tile_box(z, x, y)
    ll, whole = lonlat_box(box), True
    base = satellite(box)
    have = None if base is None else (base > 0).any(0)
    light, flat = relief(box)
    img = None if base is None else far(base, light)
    if z >= PHOTO_ZOOM:
        for name, area, fn in (("NH", NH_BOX, new_hampshire), ("VT", VT_BOX, vermont)):   # later ones go on top
            if not touches(ll, area):
                continue
            try:
                a = fn(box)
            except Exception as e:
                log.warning("winter map, %s photo: %s", name, e)
                whole = False
                continue
            if a is None:
                continue
            ok = a[:3].max(0) > 6        # outside the state the files are black, with specks from the JPEG
            if not ok.any():
                continue
            if not ok.all():             # a soft edge towards the next source
                solid = binary_erosion(binary_closing(ok, iterations=4, border_value=0) | ok, iterations=3, border_value=1)
                w = np.clip(gaussian_filter(solid.astype("f4"), 4) * 2 - 1, 0, 1)[..., None]
            else:
                w = 1.0
            s = snowy(a, flat)
            img = s * w + (img if img is not None else 244) * (1 - w)
            have = ok if have is None else have | ok
    if img is None:
        return None, whole
    if not have.all():
        img = np.where(have[..., None], img, 240)
    return Image.fromarray(np.clip(img, 0, 255).astype("u1")), whole


def keep(p: Path, data: bytes):
    if READ_ONLY:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(p)


def raw(z, x, y) -> tuple[Image.Image | None, bool]:
    """A toned photo tile, kept up to zoom 15."""
    p = CACHE / RAW / str(z) / str(x) / f"{y}.jpg"
    if p.exists():
        return Image.open(p), True
    im = from_children(RAW, z, x, y) if z <= 14 else None
    im, whole = (im, True) if im else render(z, x, y)
    if im and whole and z <= 15:
        keep(p, jpeg(im))
    return im, whole


def make(z, x, y) -> bytes | None:
    if z < PHOTO_ZOOM:
        im = from_children(STYLE, z, x, y) if z >= FROM_PHOTOS else None
        done = bool(im) or z < FROM_PHOTOS        # a stand-in is not kept: the photos may be ready next time
        im = im or render(z, x, y)[0]
    else:
        im, done = raw(z, x, y)
        if im:
            a, known = even(np.asarray(im), tile_box(z, x, y))
            im = Image.fromarray(np.clip(a, 0, 255).astype("u1"))
            done = done and known
    if not im:
        return None
    data = jpeg(im)
    if done:
        keep(CACHE / STYLE / str(z) / str(x) / f"{y}.jpg", data)
    return data


def tile_bytes(z, x, y) -> bytes | None:
    p = CACHE / STYLE / str(z) / str(x) / f"{y}.jpg"
    if p.exists():
        return p.read_bytes()
    key = (z, x, y)
    with _lock:                 # one job per tile, however many people ask
        job = _busy.get(key)
        if job is None:
            job = _busy[key] = _pool.submit(make, z, x, y)
            job.add_done_callback(lambda _: _busy.pop(key, None))
    return job.result(90)


@router.get("/{z}/{x}/{y}.jpg")
def tile(z: int, x: int, y: int):
    if not 5 <= z <= MAX_ZOOM or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404)
    data = tile_bytes(z, x, y) if touches(lonlat_box(tile_box(z, x, y)), REGION) else None
    if not data:
        return Response(status_code=204, headers={"Cache-Control": "max-age=3600"})
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "max-age=604800"})


def prune():
    """Keep the cache below CACHE_GB: oldest first, and everything from an older STYLE."""
    if READ_ONLY:
        return
    files = []
    for p in CACHE.glob("*/*/*/*"):
        try:
            st = p.stat()
        except OSError:
            continue
        files.append((p.parts[-4] in (RAW, STYLE, "gaps1"), st.st_mtime, st.st_size, p))
    total = sum(f[2] for f in files)
    for now, _, size, p in sorted(files):
        if now and total <= CACHE_GB * 1e9:
            break
        p.unlink(missing_ok=True)
        total -= size


def warm():
    """Open the big files in every thread ahead of time."""
    try:
        vermont(tile_box(15, 9758, 11853))
        time.sleep(1)           # so that each of the waiting jobs lands on another thread
    except Exception as e:
        log.warning("winter map: %s", e)


async def background():
    for _ in range(12):
        _pool.submit(warm)
    while True:
        try:
            await asyncio.to_thread(prune)
        except Exception as e:
            log.warning("winter map cache: %s", e)
        await asyncio.sleep(6 * 3600)
