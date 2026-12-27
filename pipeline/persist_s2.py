#!/usr/bin/env python3
"""Every partly clear Sentinel-2 view of the hills in spring -> GEO_DIR/powder/persist/scenes/*.tif, the input of persist_model.py.

  python pipeline/persist_s2.py                  15 March - 10 June, 2018-2026 (about 1,000 scenes, 1-3 hours, ~3 GB)
  python pipeline/persist_s2.py 18TXQ 18TXP      some tiles only

Only the blocks with ground above MIN_ELEV are read, at 20 m (the first overview of the 10 m bands). Kept per scene, where clear:
  1 NDSI  (green - swir) / (green + swir), as (value + 1) * 100     snow high, bare ground and leafless trees about -0.5
  2 green reflectance * 200                                         bright = open snow (or a cloud the mask missed)
(The "forest" snow index, near infrared against shortwave, was tried: snow stands out 2-5 times the noise, with NDSI 6-29 times.)
0 = cloud, shadow, low ground or no data. persist_model.py needs the scenes only once; delete them when it is done.
Copernicus Sentinel data, Earth Search open data on AWS (collection 1; the older collection where that has gaps: 2018, 2022).
"""
import json
import os
import sys
import threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

os.environ["GDAL_CACHEMAX"] = "200"
import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window
from scipy import ndimage

from land_common import GEO, GRID, HEADERS, REGION

STAC = "https://earth-search.aws.element84.com/v1/search"
DIR = GEO / "powder/persist"
SCENES = DIR / "scenes"
CODES = ("18TXQ", "18TXP", "18TYP", "18TYQ", "18TYR", "19TCJ", "19TCK", "18TXN", "18TYN", "19TCH")
YEARS = range(2018, 2027)
MIN_ELEV = 440
N, B = 5490, 512      # 20 m pixels per tile side, COG block


def search(collection, year):
    body = {"collections": [collection], "bbox": REGION, "limit": 200, "query": {"eo:cloud_cover": {"lt": 85}},
            "datetime": f"{year}-03-15T00:00:00Z/{year}-06-10T23:59:59Z"}
    while body:
        r = requests.post(STAC, json=body, headers=HEADERS, timeout=90)
        r.raise_for_status()
        r = r.json()
        yield from r["features"]
        nx = [x for x in r["links"] if x["rel"] == "next"]
        body = nx[0]["body"] if nx and r["features"] else None


def pick(features):
    """One item per tile, day and satellite: collection 1 before the old one, then the fullest."""
    best = {}
    for f in features:
        p = f["properties"]
        code = p.get("grid:code", "").removeprefix("MGRS-")
        empty = p.get("s2:nodata_pixel_percentage") or 0
        if code not in CODES or empty > 97 or not all(f["assets"][b]["href"].endswith(".tif") for b in ("green", "swir16", "scl")):
            continue
        key = f"{code}_{p['datetime'][:10]}_{p['platform'][-2:]}"
        rank = (f["collection"] == "sentinel-2-c1-l2a", -empty)
        if key not in best or rank > best[key][0]:
            best[key] = (rank, f)
    out = {}
    for k, (rank, f) in best.items():
        # the old collection has the 2022 offset already taken off, whatever its band metadata say
        off = f["assets"]["green"]["raster:bands"][0].get("offset", 0) if rank[0] else 0
        out[k] = {"offset": off, "cloud": f["properties"]["eo:cloud_cover"], "epsg": f["properties"].get("proj:epsg"),
                  **{b: f["assets"][b]["href"] for b in ("green", "swir16", "scl")}}
    return out


def good(scl, ndsi, swir):
    """Clear pixels of a scene. Cloud and its shadow are widened; small "clouds" that look like snow in the infrared are snow
    (the standard mask calls bright patches cloud, and those are the very ones we are after)."""
    snow = (ndsi > .45) & (swir < .12)
    bad = np.isin(scl, (0, 1))
    for classes, grow in (((8, 9), 6), ((10,), 3), ((3,), 3)):
        m = np.isin(scl, classes)
        lab, n = ndimage.label(m & ~snow)
        big = np.bincount(lab.ravel()) >= 25
        big[0] = False
        bad |= m & ~snow
        if big.any():
            bad |= (ndimage.maximum_filter(big[lab].astype("u1"), 2 * grow + 1) > 0) & (m | ~snow)
    return ~bad


def pack(v, lo, scale):
    return np.clip(np.round((v - lo) * scale), 1, 254).astype("u1")


_local = threading.local()


def _read(job):
    url, win, level = job
    held = _local.__dict__.setdefault("ds", {})
    if url not in held:
        held[url] = rasterio.open(url, **({"OVERVIEW_LEVEL": 0} if level else {}))
    for n in range(4):
        try:
            return held[url].read(1, window=win)
        except rasterio.errors.RasterioIOError:
            if n == 3:
                raise
            held[url].close()
            held[url] = rasterio.open(url, **({"OVERVIEW_LEVEL": 0} if level else {}))


def high(code, url):
    """Ground above MIN_ELEV on this tile's 20 m grid (cached), with its crs and transform."""
    p = DIR / f"high_{code}.tif"
    if not p.exists():
        with rasterio.open(url) as d, rasterio.open(GRID / "dem.tif") as z:
            with WarpedVRT(z, crs=d.crs, transform=d.transform, width=N, height=N, resampling=Resampling.average) as v:
                a = v.read(1)
            tmp = p.with_suffix(f".{os.getpid()}")
            with rasterio.open(tmp, "w", driver="GTiff", width=N, height=N, count=1, dtype="uint8", crs=d.crs, transform=d.transform, compress="deflate") as o:
                o.write((a >= MIN_ELEV).astype("u1"), 1)
            tmp.replace(p)
    with rasterio.open(p) as d:
        return d.read(1) > 0, d.crs, d.transform


def one(key, it):
    out = SCENES / f"{key}.tif"
    none = SCENES / f"{key}.none"
    if out.exists() or none.exists():
        return key, None
    up, crs, tr = high(key[:5], it["scl"])
    win = [Window(x, y, min(B, N - x), min(B, N - y)) for y in range(0, N, B) for x in range(0, N, B)]
    win = [w for w in win if up[w.toslices()].mean() > .01]
    with ThreadPoolExecutor(32) as ex:
        scl = np.zeros((N, N), "u1")
        for w, a in zip(win, ex.map(_read, [(it["scl"], w, 0) for w in win])):
            scl[w.toslices()] = a
        ok = up & np.isin(scl, (2, 4, 5, 6, 7, 11))
        if ok.sum() < .02 * up.sum():
            none.touch()
            return key, 0
        win = [w for w in win if ok[w.toslices()].sum() > 500]
        jobs = [(b, w) for b in ("green", "swir16") for w in win]
        band = {b: np.full((N, N), np.nan, "f4") for b in ("green", "swir16")}
        for (b, w), a in zip(jobs, ex.map(_read, [(it[b], w, b != "swir16") for b, w in jobs])):
            band[b][w.toslices()] = np.where(a > 0, a * 1e-4 + it["offset"], np.nan)
        list(ex.map(lambda _: _local.__dict__.pop("ds", None), range(200)))
    g, s = (band[b].clip(2e-3) for b in ("green", "swir16"))
    with np.errstate(invalid="ignore"):
        ndsi = (g - s) / (g + s)
        ok = up & np.isfinite(ndsi) & good(scl, ndsi, s)
        res = np.where(ok, np.stack([pack(np.nan_to_num(ndsi), -1, 100), pack(np.nan_to_num(g), 0, 200)]), 0).astype("u1")
    tmp = out.with_suffix(".part")
    with rasterio.open(tmp, "w", driver="GTiff", width=N, height=N, count=2, dtype="uint8", nodata=0, crs=crs, transform=tr, tiled=True,
                       blockxsize=256, blockysize=256, compress="deflate", zlevel=5, interleave="band") as d:
        d.write(res)
    tmp.replace(out)
    return key, float(ok.sum() / up.sum())


def main():
    SCENES.mkdir(parents=True, exist_ok=True)
    f = DIR / "scenes.json"
    if not f.exists():
        feats = [x for y in YEARS for c in ("sentinel-2-c1-l2a", "sentinel-2-l2a") for x in search(c, y)]
        f.write_text(json.dumps(pick(feats)))
    todo = json.loads(f.read_text())
    if sys.argv[1:]:
        todo = {k: v for k, v in todo.items() if k[:5] in sys.argv[1:]}
    todo = {k: v for k, v in todo.items() if not (SCENES / f"{k}.tif").exists() and not (SCENES / f"{k}.none").exists()}
    if not sys.argv[1:]:       # a tile whose melt is worked out needs no scenes (they may have been deleted since)
        todo = {k: v for k, v in todo.items() if not (DIR / f"melt_{k[:5]}.tif").exists()}
    print(len(todo), "scenes to fetch", flush=True)
    for code in {k[:5] for k in todo}:
        high(code, next(v for k, v in todo.items() if k[:5] == code)["scl"])
    from concurrent.futures import as_completed
    with ProcessPoolExecutor(6) as ex:
        runs = {ex.submit(one, k, v): k for k, v in sorted(todo.items(), key=lambda t: (CODES.index(t[0][:5]), t[1]["cloud"]))}
        for n, r in enumerate(as_completed(runs), 1):
            try:
                key, share = r.result()
                if share is not None:
                    print(f"{n}/{len(todo)} {key} clear {share:.0%}", flush=True)
            except Exception as e:      # a scene less is no disaster; run again to retry
                print("failed", runs[r], type(e).__name__, str(e)[:120], flush=True)


if __name__ == "__main__":
    main()
