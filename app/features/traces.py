"""GPS traces: where people have actually walked, skied and ridden, from the public GPS tracks uploaded to OpenStreetMap.

  GET /api/traces/{z}/{x}/{y}.png    256 px tiles, zoom 8-18, this map's region only (Vermont and the edge of NH)

The tiles come from OpenStreetMap's GPS layer (gps.tile.openstreetmap.org, "lines" style), which colours each trace by its
direction. Here every line gets one colour instead, so it reads as "people go here" next to your own coloured tracks.
Each tile is kept on disk for 30 days (app/fetch.py), so OpenStreetMap's volunteer servers see each tile about once a month.
The traces are not split by sport and are much sparser than Strava's: mappers upload them, not everyone.
"""
from __future__ import annotations

import io
import logging

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from PIL import Image

from .. import fetch
from . import winter

log = logging.getLogger("track-map")
router = APIRouter(prefix="/traces")
SOURCE = "https://gps.tile.openstreetmap.org/lines/{z}/{x}/{y}.png"
MIN_ZOOM, MAX_ZOOM = 8, 18
TTL = 30 * 86400
COLOR = (255, 46, 136)          # hot pink: stands out on snow, satellite and topo, and from the activity colours
EMPTY = Response(status_code=204, headers={"Cache-Control": "max-age=86400"})


def recolor(png: bytes) -> bytes:
    """Same lines, one colour. Overlapping traces stay stronger (the source's alpha is kept, lifted a little)."""
    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))[..., 3].astype("f4") / 255
    if not a.any():
        return b""
    out = np.zeros(a.shape + (4,), "u1")
    out[..., :3] = COLOR
    out[..., 3] = (np.sqrt(a) * 235).round()
    buf = io.BytesIO()
    Image.fromarray(out, "RGBA").save(buf, "PNG", optimize=True)
    return buf.getvalue()


@router.get("/{z}/{x}/{y}.png")
def tile(z: int, x: int, y: int):
    if not MIN_ZOOM <= z <= MAX_ZOOM or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404)
    if not winter.touches(winter.lonlat_box(winter.tile_box(z, x, y)), winter.REGION):
        return EMPTY
    try:
        png = recolor(fetch.get(SOURCE.format(z=z, x=x, y=y), TTL, timeout=20))
    except Exception as e:      # OpenStreetMap down and nothing cached yet: an empty tile, try again later
        log.warning("traces %s/%s/%s: %s", z, x, y, e)
        return Response(status_code=204, headers={"Cache-Control": "max-age=300"})
    if not png:
        return EMPTY
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=604800"})
