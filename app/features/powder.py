"""Powder stashes: where wind-blown snow collects and stays soft, and what last winter did.

  GET /api/powder/{z}/{x}/{y}.png     the stash index (grid/powder_stash.tif, pipeline/powder_stash.py), sunset colours, zoom 8-16
  GET /api/powder/season              last winter in numbers (GEO_DIR/powder/season_2526.json, pipeline/powder_weather.py)
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response
from rasterio.enums import Resampling

from .. import pictures
from . import terrain

router = APIRouter(prefix="/powder")
GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
SHOW = .20            # below this the colour fades away: about the best 2% of Vermont's ground shows, the best 1% in full colour
# (the index is a geometric mean of many 0-1 factors, so real values sit low: 99th percentile .25, 99.9th .43; .45 showed almost nothing)
# light to dark through the sunset: gold, orange, rose, plum (the same family as the ski finder's lines)
STOPS = [(.20, (255, 197, 61, 0)), (.24, (255, 197, 61, 120)), (.29, (245, 118, 26, 165)), (.35, (212, 56, 108, 190)), (.43, (122, 43, 143, 210))]
LOOK = 2              # bump when SHOW/STOPS change: tiles are cached as immutable under the version


@lru_cache(1)
def table():
    v = np.linspace(0, 1, 201)
    rows = [[0, 0, 0, 0]] + [[int(np.interp(x, [s for s, _ in STOPS], [c[i] for _, c in STOPS])) for i in range(4)] for x in v[1:]]
    return np.array(rows + [[0, 0, 0, 0]] * (256 - len(rows)), "u1")


def have() -> bool:
    return (GEO / "grid/powder_stash.tif").exists()


@router.get("/{z}/{x}/{y}.png")
def tile(z: int, x: int, y: int, v: str | None = None):
    if not (8 <= z <= 16 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404)
    if not have():
        raise HTTPException(503, "The powder map has not been made yet (pipeline/powder_stash.py)")
    b = terrain.tile_bounds(z, x, y)
    try:
        a = terrain._read("powder_stash", b, (256, 256), Resampling.bilinear if z >= 13 else Resampling.average)
    except Exception:
        return Response(status_code=204)
    idx = np.where((a > 200) | ~np.isfinite(a), 0, np.clip(a, 0, 200)).astype("u1")
    idx[idx < SHOW * 200] = 0
    return Response(pictures.indexed(idx, table()), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=2592000, immutable" if v else "public, max-age=86400"})


@router.get("/season")
def season():
    p = GEO / "powder/season_2526.json"
    if not p.exists():
        raise HTTPException(503, "Last winter has not been worked out yet")
    d = json.loads(p.read_text())
    return JSONResponse({k: d.get(k) for k in ("winter", "summary", "storms", "areas", "units", "sources", "made")}, headers={"Cache-Control": "max-age=3600"})


@router.get("/info")
def info():
    p = GEO / "grid/powder_stash.tif"
    return {"ready": p.exists(), "version": f"{int(p.stat().st_mtime)}-{LOOK}" if p.exists() else None}
