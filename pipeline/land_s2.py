"""Sentinel-2 late-winter scenes -> GEO_DIR/land/s2.tif: what the forest looks like with snow on the ground and no leaves.

Bands (median of up to 4 clear Feb-April scenes, 2019-2026), each stored as (value + 1) * 100:
  1 NDVI   high = evergreen canopy hides the snow; near 0 = leafless trees or open
  2 NDSI   high = snow visible
  3 red reflectance (0-1.5): bright = open snow, dark = canopy and its shadow
Copernicus Sentinel data, read from the Earth Search open data bucket on AWS.
"""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window

from land_common import HEADERS, LAND, REGION, create, finish, grid, tiles

STAC = "https://earth-search.aws.element84.com/v1/search"
DIR = LAND / "s2"
BAND = {"green": "green", "red": "red", "nir": "nir", "swir": "swir16"}


def scenes():
    """{MGRS tile: [items]} the best scenes of each tile: nearly cloud-free, full, sun above 34 degrees, lots of snow."""
    found = {}
    for y in range(2019, 2027):
        body = {"collections": ["sentinel-2-c1-l2a"], "bbox": REGION, "limit": 200, "query": {"eo:cloud_cover": {"lt": 13}},
                "datetime": f"{y}-02-15T00:00:00Z/{y}-04-04T23:59:59Z"}
        r = requests.post(STAC, json=body, headers=HEADERS, timeout=60)
        r.raise_for_status()
        for f in r.json()["features"]:
            p = f["properties"]
            if p.get("s2:nodata_pixel_percentage", 100) < 20 and p["view:sun_elevation"] > 34:
                found.setdefault(p["grid:code"], {})[p["datetime"][:10]] = f
    out = {}
    for code, days in found.items():
        rank = sorted(days.values(), key=lambda f: f["properties"]["s2:snow_ice_percentage"] - 3 * f["properties"]["eo:cloud_cover"], reverse=True)
        out[code] = rank[:4]
    return out


def fetch(url, part=6 << 20):
    """A whole file in parallel ranges (one stream from us-west-2 is slow)."""
    size = int(requests.head(url, headers=HEADERS, timeout=60).headers["content-length"])
    def get(i):
        for n in range(6):
            try:
                r = requests.get(url, headers={**HEADERS, "Range": f"bytes={i}-{min(i + part, size) - 1}"}, timeout=120)
                r.raise_for_status()
                return r.content
            except requests.RequestException:
                if n == 5: raise
    with ThreadPoolExecutor(8) as ex:
        return rasterio.MemoryFile(b"".join(ex.map(get, range(0, size, part))))


def load(item, key):
    a = item["assets"][BAND[key]]
    with fetch(a["href"]) as m, m.open() as d:
        shape = (10980, 10980)
        x = d.read(1, out_shape=shape, resampling=Resampling.bilinear if d.shape != shape else Resampling.nearest)
        prof = (d.crs, d.transform if d.shape == shape else d.transform * d.transform.scale(d.width / 10980, d.height / 10980))
    rb = a["raster:bands"][0]
    y = x.astype("f4") * rb["scale"] + rb.get("offset", 0)
    y[x == 0] = np.nan
    return y, prof


def cloud(item):
    with fetch(item["assets"]["cloud"]["href"]) as m, m.open() as d:
        return d.read(1, out_shape=(10980, 10980), resampling=Resampling.nearest) > 50


def one(code, items):
    out = DIR / f"{code}.tif"
    if out.exists():
        return
    stacks = []
    for it in items:
        with ThreadPoolExecutor(5) as ex:
            cl = ex.submit(cloud, it)
            b = {k: ex.submit(load, it, k) for k in BAND}
            b = {k: v.result() for k, v in b.items()}
            cl = cl.result()
        prof = b["red"][1]
        g, r, n, s = (b[k][0].clip(1e-3) for k in ("green", "red", "nir", "swir"))   # clip keeps nan
        x = np.stack([(n - r) / (n + r), (g - s) / (g + s), np.minimum(r, 1.5) - 0]).astype("f2")
        x[:, cl] = np.nan
        stacks.append(x)
        p = it["properties"]
        print(" ", code, p["datetime"][:10], "cloud %.0f snow %.0f sun %.0f" % (p["eo:cloud_cover"], p["s2:snow_ice_percentage"], p["view:sun_elevation"]), flush=True)
    res = np.zeros((3, 10980, 10980), "u1")
    with np.errstate(all="ignore"):
        import warnings; warnings.simplefilter("ignore")
        rows = range(0, 10980, 610)
        def med(r0):
            m = np.nanmedian(np.stack([s[:, r0:r0 + 610].astype("f4") for s in stacks]), axis=0)
            res[:, r0:r0 + 610] = np.where(np.isfinite(m), np.clip((m + 1) * 100, 1, 254), 0).round()
        with ThreadPoolExecutor(6) as ex:
            list(ex.map(med, rows))
    tmp = out.with_suffix(".part")
    with rasterio.open(tmp, "w", driver="GTiff", width=10980, height=10980, count=3, dtype="uint8", nodata=0, crs=prof[0], transform=prof[1],
                       tiled=True, compress="deflate", predictor=2) as d:
        d.write(res)
    tmp.replace(out)


def main():
    DIR.mkdir(parents=True, exist_ok=True)
    f = DIR / "scenes.json"
    if f.exists():
        sc = json.loads(f.read_text())
    else:
        sc = scenes(); f.write_text(json.dumps(sc))
    for code, items in sorted(sc.items()):
        print(code, len(items), flush=True)
        one(code, items)
    g = grid()
    dst = create("s2", "uint8", 0, 3, folder=LAND)
    vs = [WarpedVRT(rasterio.open(p), crs=g["crs"], transform=g["transform"], width=g["width"], height=g["height"], resampling=Resampling.bilinear, nodata=0)
          for p in sorted(DIR.glob("*.tif"))]
    for r, c, h, w in tiles():
        win = Window(c, r, w, h)
        tot, n = np.zeros((3, h, w), "f4"), np.zeros((3, h, w), "f4")
        for v in vs:   # tiles overlap by 10 km: average there
            a = v.read(window=win).astype("f4")
            tot += a; n += a > 0
        dst.write(np.where(n > 0, tot / np.maximum(n, 1), 0).round().astype("u1"), window=win)
    days = sorted({i["properties"]["datetime"][:10] for it in sc.values() for i in it})
    finish(dst, "average", source="Copernicus Sentinel-2 L2A (Earth Search on AWS)", vintage=f"{days[0][:4]}-{days[-1][:4]}", dates=", ".join(days))
    print("done", days)


if __name__ == "__main__":
    main()
