"""Shared by the pipeline/land_*.py steps: the grid, paths, REGION, raster writing.

Run the steps in this order with the project venv (GEO_DIR defaults to ~/.cache/track-map-data):
  python pipeline/land_vectors.py    public land, parking, trails, wildlife areas from state and federal map services
  python pipeline/land_osm.py        OpenStreetMap extracts (VT, NH, NY) -> trails, pistes, roads, parking, cliffs, water
  python pipeline/land_lidar.py      Vermont 2023 lidar + 2022 land cover, streamed and reduced to the 10 m grid
  python pipeline/land_chm.py        Meta/WRI canopy height v2, NLCD, Hansen forest loss (all of REGION)
  python pipeline/land_s2.py         Sentinel-2 winter scenes: snow visible through the canopy
  python pipeline/land_store.py      vector store (land.sqlite) + grid/access.tif, grid/road_distance.tif
  python pipeline/land_openness.py   grid/canopy, canopy_height, forest_type, openness + validation report
Every step skips what it has already downloaded; delete the file to fetch it again.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.area import REGION  # noqa: E402
CORE = (-73.1, 44.2, -72.5, 44.75)
GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
LAND, GRID = GEO / "land", GEO / "grid"
HEADERS = {"User-Agent": "track-map/1.0 (self-hosted map)"}

os.environ.update(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif", VSI_CACHE="TRUE",
                  GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES", GDAL_HTTP_MAX_RETRY="5", GDAL_HTTP_RETRY_DELAY="2",
                  GDAL_HTTP_USERAGENT=HEADERS["User-Agent"])

TILE = 1024   # work unit in grid pixels (10 km square)


def grid() -> dict:
    from affine import Affine
    g = json.loads((GRID / "grid.json").read_text())
    g["transform"] = Affine(*g["transform"])
    return g


def tiles(bbox=REGION):
    """(row, col, height, width) work units that touch bbox (lon/lat), in order."""
    from pyproj import Transformer
    g = grid()
    tf = Transformer.from_crs(4326, 3857, always_xy=True)
    x0, y0 = tf.transform(*bbox[:2]); x1, y1 = tf.transform(*bbox[2:])
    c0, r0 = ~g["transform"] * (x0, y1); c1, r1 = ~g["transform"] * (x1, y0)
    for r in range(0, g["height"], TILE):
        for c in range(0, g["width"], TILE):
            h, w = min(TILE, g["height"] - r), min(TILE, g["width"] - c)
            if r + h > r0 and r < r1 and c + w > c0 and c < c1:
                yield r, c, h, w


def tile_bounds(t, g=None):
    r, c, h, w = t
    a = (g or grid())["transform"]
    return a.c + c * 10, a.f - (r + h) * 10, a.c + (c + w) * 10, a.f - r * 10


def create(name: str, dtype, nodata, count=1, folder: Path | None = None, **kw):
    """A new GeoTIFF on the shared grid, open for writing. Written to .part; call finish()."""
    import rasterio
    g = grid()
    folder = folder or GRID
    folder.mkdir(parents=True, exist_ok=True)
    pred = 3 if np.dtype(dtype).kind == "f" else 1
    return rasterio.open(folder / f"{name}.part.tif", "w", driver="GTiff", crs=g["crs"], transform=g["transform"], width=g["width"],
                         height=g["height"], count=count, dtype=dtype, nodata=nodata, tiled=True, blockxsize=512, blockysize=512,
                         compress="deflate", predictor=kw.pop("predictor", pred), bigtiff="if_safer", num_threads="all_cpus", **kw)


def finish(dst, resampling="average", **tags):
    """Close, add overviews (for map tiles) and move into place."""
    import rasterio
    from rasterio.enums import Resampling
    dst.update_tags(**{k: str(v) for k, v in tags.items()})
    p = Path(dst.name)
    dst.close()
    with rasterio.open(p, "r+") as d:
        d.build_overviews([2, 4, 8, 16, 32, 64], Resampling[resampling])
    p.replace(p.with_name(p.name.replace(".part.tif", ".tif")))
