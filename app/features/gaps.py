"""Tree gaps: how much room there is between the things you could hit, drawn from Vermont's 35 cm lidar.

  GET /api/gaps/{z}/{x}/{y}.png    512 px tiles, zoom 14-18, Vermont only

The lidar was flown in spring 2023 with no leaves. A laser pulse's LAST return reaches the ground in bare hardwoods and gets stuck
in evergreens, dense brush, boulders and thick trunks: anything more than 60 cm above the ground there is an obstacle. A spot is
coloured by the largest circle without obstacles that covers it. It misses thin saplings, deadfall, streams and small ledges, and
60 cm things disappear under deep snow.
"""
from __future__ import annotations

import io
import logging
import math
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import rasterio
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from PIL import Image
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT
from scipy.ndimage import distance_transform_edt

from . import terrain, winter

log = logging.getLogger("track-map")
router = APIRouter(prefix="/gaps")
LIDAR = "/vsicurl/https://vtopendata-prd.s3.us-east-2.amazonaws.com/Elevation/STATEWIDE_2023_35cm_"
STYLE = 1
SIZE, PAD = winter.SIZE, 32
RES = .35                                       # metres per pixel of the lidar
OBSTACLE = .6                                   # metres above the ground
ROOM = (1.5, 2.5, 4, 7)                         # radius of the clear circle, metres: 10, 16, 26 and 46 feet across
COLORS = [(0, 0, 0, 0), (255, 205, 92, 130), (245, 128, 32, 165), (212, 56, 108, 175), (122, 43, 143, 185)]
_local = threading.local()
_busy: dict = {}
_lock = threading.Lock()
_pool = ThreadPoolExecutor(8, thread_name_prefix="gaps")         # not winter's pool: its jobs wait on this one's reads
_io = ThreadPoolExecutor(12, thread_name_prefix="gaps-io")


def room(height: np.ndarray, cell: float) -> np.ndarray:
    """Class per pixel: 0 = less than ROOM[0] clear, else 1 + index of the largest circle that fits over it. cell: metres per pixel."""
    d = (distance_transform_edt(~(height > OBSTACLE)) - .5) * cell      # to the edge of the obstacle, not its middle
    out = np.zeros(height.shape, "u1")
    for i, r in enumerate(ROOM):
        centre = d >= r
        if not centre.any():
            break
        out[distance_transform_edt(~centre) * cell < r] = i + 1
    return out


def level(cell: float) -> int | None:
    """Overview to read for cell metres per pixel: the one just sharper than needed, None for full resolution."""
    k = math.floor(math.log2(cell / RES))       # overview factor 2**k: level k-1, but only from factor 4 up
    return k - 1 if k >= 2 else None


def _open(path, lvl):
    """This thread's dataset at one overview level (rasterio datasets are not thread-safe)."""
    d = _local.__dict__.setdefault("ds", {})
    if (path, lvl) not in d:
        d[(path, lvl)] = rasterio.open(path, overview_level=lvl)
    return d[(path, lvl)]


def read(name, box, n, lvl):
    with WarpedVRT(_open(LIDAR + name + ".tif", lvl), crs="EPSG:3857", transform=from_bounds(*box, n, n), width=n, height=n, resampling=Resampling.bilinear) as v:
        a = v.read(1).astype("f4")
        return np.where((a < -100) | (a > 3000) | (v.nodata is not None and a == v.nodata), np.nan, a)


def render(z, x, y) -> bytes:
    box = winter.tile_box(z, x, y)
    p = (box[2] - box[0]) * PAD / SIZE          # circles must not stop at the tile's edge
    wide, n = (box[0] - p, box[1] - p, box[2] + p, box[3] + p), SIZE + 2 * PAD
    cell = (wide[2] - wide[0]) / n * terrain.cos_lat((box[1] + box[3]) / 2)
    lvl = level(cell)
    job = _io.submit(read, "DEMHF", wide, n, lvl)
    last = read("DSMLR", wide, n, lvl)
    h = last - job.result()
    c = room(np.where(np.isfinite(h), h, 99), cell)[PAD:-PAD, PAD:-PAD]
    # level ground is fields, ponds and roads: fade it, this is about skiing
    s, _ = terrain.read_window("slope", box)
    i = np.minimum((np.arange(SIZE) + .5) / SIZE * np.array([[s.shape[0]], [s.shape[1]]]), np.array([[s.shape[0] - 1], [s.shape[1] - 1]])).astype(int)
    steep = winter.ramp(np.nan_to_num(s)[i[0]][:, i[1]], 4, 9)
    rgba = np.array(COLORS, "f4")[c]
    rgba[..., 3] *= steep
    buf = io.BytesIO()
    Image.fromarray(rgba.round().astype("u1"), "RGBA").save(buf, "WEBP", quality=80, method=4)
    return buf.getvalue()


WAIT = 30   # s a request waits for a tile being drawn (the browser asks again when the map moves)


def render_kept(z, x, y, p):
    data = render(z, x, y)
    winter.keep(p, data)
    return data


@router.get("/{z}/{x}/{y}.png")
def tile(z: int, x: int, y: int):
    if not 14 <= z <= winter.MAX_ZOOM or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404)
    ll = winter.lonlat_box(winter.tile_box(z, x, y))
    if not (winter.touches(ll, winter.VT_BOX) and winter.touches(ll, winter.REGION)):
        return Response(status_code=204, headers={"Cache-Control": "max-age=86400"})
    p = winter.CACHE / f"gaps{STYLE}" / str(z) / str(x) / f"{y}.webp"
    if not p.exists():
        key = (z, x, y)
        try:
            with _lock:                 # one render per tile, however many people ask; it keeps the tile itself, so a request
                job = _busy.get(key)    # that stops waiting doesn't throw the work away
                if job is None:
                    job = _busy[key] = _pool.submit(render_kept, z, x, y, p)
                    job.add_done_callback(lambda _: _busy.pop(key, None))
            data = job.result(WAIT)
        except TimeoutError:
            return Response(status_code=503, headers={"Retry-After": "10", "Cache-Control": "no-store"}, content=b"still drawing this tile")
        except Exception as e:
            log.warning("tree gaps %s/%s/%s: %s", z, x, y, e)
            raise HTTPException(502, "Vermont's lidar files did not answer")
    else:
        data = p.read_bytes()
    return Response(data, media_type="image/webp", headers={"Cache-Control": "max-age=604800"})
