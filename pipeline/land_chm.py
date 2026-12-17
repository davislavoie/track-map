"""Region-wide forest layers -> GEO_DIR/land/{chm_mean,chm_p95,nlcd,tcc,loss}.tif on the shared grid.

chm_*  Meta/WRI CHMv2 canopy height (10 m mean and 95th percentile of the 1 m model), CC BY 4.0, imagery about 2019
nlcd   Annual NLCD land cover (USGS), 30 m      tcc    NLCD tree canopy cover % (USFS), 30 m
loss   Hansen/UMD Global Forest Change: year of tree cover loss, 30 m (0 = none, 1 = 2001 ...), CC BY 4.0
"""
import io
import sys
import time

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window

from land_common import HEADERS, LAND, TILE, create, finish, grid, tiles

META = "https://dataforgood-fb-data.s3.amazonaws.com/forests/v2/global/dinov3_global_chm_v2_ml3_10m_"
USFS = "https://imagery.geoplatform.gov/iipp/rest/services/Vegetation/"
HANSEN = "https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/Hansen_GFC-2025-v1.13_lossyear_50N_080W.tif"


def quadkeys(z=7):
    g = grid()
    half = 20037508.342789244
    size = 2 * half / 2 ** z
    w, s, e, n = g["bounds"]
    for x in range(int((w + half) // size), int((e + half) // size) + 1):
        for y in range(int((half - n) // size), int((half - s) // size) + 1):
            yield "".join(str((x >> i & 1) + 2 * (y >> i & 1)) for i in reversed(range(z)))


def warp(name, urls, how, **tags):
    """Mosaic remote GeoTIFFs onto the grid."""
    if (LAND / f"{name}.tif").exists():
        return print(name, "already here")
    g = grid()
    out = create(name, "uint8", 255, folder=LAND)
    vrts = lambda: [WarpedVRT(rasterio.open(u), crs=g["crs"], transform=g["transform"], width=g["width"], height=g["height"],
                      resampling=how, nodata=255, **({} if rasterio.open(u).nodata is not None else {"src_nodata": 255})) for u in urls]
    vs = vrts()
    for r, c, h, w in tiles():
        win, a = Window(c, r, w, h), np.full((h, w), 255, "u1")
        for k in range(len(vs)):
            for n in range(8):
                try:
                    b = vs[k].read(1, window=win)
                    break
                except rasterio.errors.RasterioError:   # the network hiccuped: open again
                    if n == 7: raise
                    time.sleep(3 * n + 1); vs = vrts()
            a = np.where(b != 255, b, a)
        out.write(a, 1, window=win)
    finish(out, "nearest" if how == Resampling.nearest else "average", **tags)
    print(name, "done", flush=True)


def usfs(name, service, **tags):
    """One year of a USFS image service: the newest, asked for at its own 30 m resolution."""
    if (LAND / f"{name}.tif").exists():
        return print(name, "already here")
    url = f"{USFS}{service}/ImageServer"
    def ask(path, **q):   # with a limit on the whole answer: this server sometimes drips
        r, end = requests.get(url + path, params={"f": "json", **q}, headers=HEADERS, timeout=20, stream=True), time.time() + 40
        body = b""
        for part in r.iter_content(1 << 15):
            body += part
            if time.time() > end:
                r.close()
                raise requests.Timeout("too slow")
        r._content = body
        return r
    for wait in (5, 20, 60, 0):
        try:
            items = ask("/query", where="category=1", outFields="objectid,name,endyear,beginyear", returnGeometry="false").json()["features"]
            break
        except requests.RequestException:
            if not wait: raise
            time.sleep(wait)
    best = max((i["attributes"] for i in items), key=lambda a: (a["endyear"] or 0, a["name"]))
    print(name, best, flush=True)
    g = grid()
    out = create(name, "uint8", 255, folder=LAND)
    n = TILE * 3
    for r in range(0, g["height"], n):
        for c in range(0, g["width"], n):
            h, w = min(n, g["height"] - r), min(n, g["width"] - c)
            H, W = -(-h // 3), -(-w // 3)   # 30 m pixels, blown up to the 10 m grid below
            x0, y1 = g["transform"] * (c, r)
            for attempt in range(12):
                try:
                    q = ask("/exportImage", compression="LZW", bbox=f"{x0},{y1 - H * 30},{x0 + W * 30},{y1}", bboxSR=3857, imageSR=3857, size=f"{W},{H}",
                            format="tiff", pixelType="U8", interpolation="RSP_NearestNeighbor", renderingRule='{"rasterFunction":"None"}',
                            mosaicRule='{"mosaicMethod":"esriMosaicLockRaster","lockRasterIds":[%d]}' % best["objectid"], f="image")
                except requests.RequestException as e:   # big answers sometimes stall half way
                    print(" ", name, "again:", type(e).__name__, flush=True)
                    time.sleep(min(60, 5 * 2 ** attempt))
                    continue
                if q.ok and q.headers.get("content-type", "").startswith("image"):
                    break
                time.sleep(5 * attempt + 2)
            else:
                raise RuntimeError(f"{name}: no answer")
            with rasterio.open(io.BytesIO(q.content)) as d:
                assert (d.width, d.height) == (W, H), d.shape
                out.write(np.repeat(np.repeat(d.read(1), 3, 0), 3, 1)[:h, :w], 1, window=Window(c, r, w, h))
    finish(out, "nearest" if name == "nlcd" else "average", vintage=best["endyear"], item=best["name"], **tags)
    print(name, "done", flush=True)


if __name__ == "__main__":
    qk = list(quadkeys())
    todo = sys.argv[1:] or ["chm_p95", "chm_mean", "nlcd", "tcc", "loss"]
    if "chm_p95" in todo: warp("chm_p95", [f"{META}p95/chm/{q}.tif" for q in qk], Resampling.bilinear, source="Meta/WRI CHMv2 10 m p95", vintage="imagery about 2019")
    if "chm_mean" in todo: warp("chm_mean", [f"{META}mean/chm/{q}.tif" for q in qk], Resampling.bilinear, source="Meta/WRI CHMv2 10 m mean", vintage="imagery about 2019")
    if "nlcd" in todo: usfs("nlcd", "USFS_EDW_NLCD_Landcover_CONUS", source="Annual NLCD land cover, USGS/MRLC")
    if "tcc" in todo: usfs("tcc", "USFS_EDW_NLCD_TCC_CONUS", source="NLCD tree canopy cover, USFS")
    if "loss" in todo: warp("loss", [HANSEN], Resampling.nearest, source="Hansen/UMD/Google/USGS/NASA GFC 2025 v1.13", vintage="loss years 2001-2025")
