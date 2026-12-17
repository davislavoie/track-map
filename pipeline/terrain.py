"""Builds the terrain rasters. About 5 GB of downloads the first time; then roughly 1.5 hours on a busy 16-core machine.

  python pipeline/terrain.py [--bounds w,s,e,n --out DIR] [--workers 8] [--steps download,dem,grid,horizon,solar]

1. download  USGS 3DEP 1/3 arc-second tiles (NRCan MRDEM fills Canada, read remotely)
2. dem       one padded 10 m mosaic as a raw file (the padding lets terrain outside the region cast shadows into it)
3. grid      grid/{dem,slope,aspect,tpi,tpi_300,curv_plan,curv_prof,sx_000..sx_315}.tif
4. horizon   terrain/horizon.tif, 20 m: angle of the skyline in 66 directions
5. solar     grid/solar_winter.tif (Dec-Feb) and grid/solar_spring.tif (15 Mar - 30 Apr), kWh/m2 per day

3DEP stops at about 45.005 N along the border; the strip north of that is the coarser Canadian model (30 m, about 2 m lower
at the join). Other grid/*.tif files in the folder belong to other features.

Units: slope, aspect, sx in degrees (aspect -1 = flat), dem and tpi in metres, curvature in 1/100 m. No data = -9999.
"""
import argparse
import json
import math
import os
import sys
import time
from datetime import date
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.transform import Affine
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window, from_bounds
from scipy.ndimage import gaussian_filter, uniform_filter

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import terrain_grid  # noqa: E402
from app.features import terrain as T  # noqa: E402

GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
SRC = GEO / "terrain" / "src"
USGS = "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/TIFF/current/{0}/USGS_13_{0}.tif"
MRDEM = "/vsicurl/https://canelevation-dem.s3.ca-central-1.amazonaws.com/mrdem-30/mrdem-30-dtm.tif"
PAD = 3600            # 10 m pixels around the region: 25 km on the ground
FAR = 25000           # how far away terrain can cast a shadow, true metres
ND = -9999.0
BLOCK = 2048
G = {}                # per-process state


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ------------------------------------------------------------ 1. download
def tile_names(b):
    return [f"n{n:02d}w{w:03d}" for n in range(math.floor(b[1]) + 1, math.ceil(b[3]) + 1)
            for w in range(math.floor(-b[2]) + 1, math.ceil(-b[0]) + 1)]


def download(names):
    SRC.mkdir(parents=True, exist_ok=True)
    for n in names:
        p = SRC / f"USGS_13_{n}.tif"
        if p.exists():
            continue
        log("download", n)
        with requests.get(USGS.format(n), stream=True, timeout=60) as r:
            r.raise_for_status()
            tmp = p.with_suffix(".part")
            with open(tmp, "wb") as f:
                for c in r.iter_content(1 << 20):
                    f.write(c)
            if tmp.stat().st_size != int(r.headers["Content-Length"]):
                raise OSError(f"{n}: download cut short")
            tmp.replace(p)


# ------------------------------------------------------------ 2. padded mosaic
def _warp(files, crs, win_b, transform, shape):
    """Mosaic the source pixels around win_b first (3DEP tiles share one lattice and overlap), then warp once."""
    first = rasterio.open(files[0])
    r = first.res[0]
    b = transform_bounds("EPSG:3857", crs, *win_b, densify_pts=5)
    b = (b[0] - 12 * r, b[1] - 12 * r, b[2] + 12 * r, b[3] + 12 * r)
    w0, n0 = math.floor((b[0] - first.transform.c) / r), math.floor((first.transform.f - b[3]) / r)
    W, H = math.ceil((b[2] - b[0]) / r) + 1, math.ceil((b[3] - b[1]) / r) + 1
    left, top = first.transform.c + w0 * r, first.transform.f - n0 * r
    a = np.full((H, W), np.nan, "float32")
    for f in files:
        with rasterio.open(f) as ds:
            c, rr = round((left - ds.transform.c) / r), round((ds.transform.f - top) / r)
            c0, r0, c1, r1 = max(c, 0), max(rr, 0), min(c + W, ds.width), min(rr + H, ds.height)
            if c1 <= c0 or r1 <= r0:
                continue
            z = ds.read(1, window=Window(c0, r0, c1 - c0, r1 - r0)).astype("float32")
            z[(z == ds.nodata) | (z < -100)] = np.nan
            part = a[r0 - rr:r1 - rr, c0 - c:c1 - c]
            np.copyto(part, z, where=np.isnan(part))
    out = np.full(shape, np.nan, "float32")
    if np.isfinite(a).any():
        reproject(a, out, src_transform=Affine(r, 0, left, 0, -r, top), src_crs=crs, dst_transform=transform, dst_crs="EPSG:3857",
                  src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.cubic)
    return out


def dem_block(args):
    r0, c0, h, w = args
    g = G["g"]
    t = Affine(*g["transform"]) * Affine.translation(c0 - PAD, r0 - PAD)
    b = (t.c, t.f - h * 10, t.c + w * 10, t.f)
    z = _warp(G["files"], "EPSG:4269", b, t, (h, w))
    hole = np.isnan(z)
    if hole.any():
        with rasterio.open(MRDEM) as ds:
            crs = ds.crs
        ca = _warp([MRDEM], crs, b, t, (h, w))
        z = np.where(hole, ca, z)
    dem = np.lib.format.open_memmap(G["dem"], mode="r+")
    dem[r0:r0 + h, c0:c0 + w] = np.where(np.isnan(z), ND, z)
    dem.flush()
    return int(hole.sum()), int(np.isnan(z).sum())


# ------------------------------------------------------------ 3. grids
def cos_rows(r0, n):
    """True metres per EPSG:3857 metre for padded rows r0..r0+n."""
    y = G["g"]["transform"][5] - (np.arange(r0, r0 + n) - PAD + .5) * 10
    return T.cos_lat(y).astype("float32")


def quant(a, q):
    return (np.round(a / q) * q).astype("float32")   # fewer distinct values: files half the size


def ray_sample(z, r0, c0, h, w, az, px):
    """Heights (an h x w array) about px pixels from each pixel of the block at r0, c0, looking towards azimuth az, and
    the exact distance in pixels. The point lies on a whole row or column, so one linear interpolation is enough
    (plain rounding would bend the first steps of the ray by up to 20 degrees)."""
    a = math.radians(az)
    dr, dc = -math.cos(a), math.sin(a)
    big = max(abs(dr), abs(dc))
    k = max(1, round(px * big))
    dr, dc = dr / big * k, dc / big * k
    if abs(dr) >= abs(dc):
        r, c = round(dr), math.floor(dc + 1e-9)
        f, r2, c2 = max(dc - c, 0), r, c + 1
    else:
        r, c = math.floor(dr + 1e-9), round(dc)
        f, r2, c2 = max(dr - r, 0), r + 1, c
    v = z[r0 + r:r0 + r + h, c0 + c:c0 + c + w]
    if f > 1e-3:
        v = v * np.float32(1 - f) + z[r0 + r2:r0 + r2 + h, c0 + c2:c0 + c2 + w] * np.float32(f)
    return v, math.hypot(dr, dc)


def grid_block(args):
    """args: row, col, height, width in grid (unpadded) pixels."""
    r0, c0, h, w = args
    m = 100                                       # halo, pixels
    dem = np.load(G["dem"], mmap_mode="r")
    R0, C0 = r0 + PAD, c0 + PAD
    z = np.array(dem[R0 - m:R0 + h + m, C0 - m:C0 + w + m])
    bad = z == ND
    if bad.any():
        z[bad] = z[~bad].mean() if (~bad).any() else 0
    res = cos_rows(R0 - m, z.shape[0])[:, None] * 10
    mid = float(res.mean())
    core = (slice(m, -m), slice(m, -m))

    def grad(a):                                  # Horn 3x3: d/d-east and d/d-north
        p = a[:-2, :], a[1:-1, :], a[2:, :]
        ex = ((p[0][:, 2:] + 2 * p[1][:, 2:] + p[2][:, 2:]) - (p[0][:, :-2] + 2 * p[1][:, :-2] + p[2][:, :-2])) / 8
        ny = ((p[0][:, :-2] + 2 * p[0][:, 1:-1] + p[0][:, 2:]) - (p[2][:, :-2] + 2 * p[2][:, 1:-1] + p[2][:, 2:])) / 8
        return ex / res[1:-1], ny / res[1:-1]

    inner = (slice(m - 1, 1 - m), slice(m - 1, 1 - m))
    gx, gy = (v[inner] for v in grad(z))
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    aspect = (np.degrees(np.arctan2(-gx, -gy)) % 360)
    aspect = np.where(slope < 1, -1, np.round(aspect) % 360)
    out = {"dem": quant(z[core], 1 / 64), "slope": quant(slope, 1 / 4), "aspect": aspect.astype("float32")}

    # height above a Gaussian-weighted neighbourhood: gullies and ribs (sigma 50 m), valleys and ridges (sigma 200 m)
    out["tpi"] = quant((z - gaussian_filter(z, 50 / mid, truncate=3))[core], 1 / 8)
    out["tpi_300"] = quant((z - gaussian_filter(z, 200 / mid, truncate=3))[core], 1 / 8)

    s = gaussian_filter(z, 15 / mid, truncate=3)
    p = np.gradient(s)
    zx, zy = p[1] / res, -p[0] / res
    q = np.gradient(zx)
    zxx, zxy = q[1] / res, -q[0] / res
    zyy = -np.gradient(zy, axis=0) / res
    g2 = np.maximum(zx ** 2 + zy ** 2, 1e-4)
    plan = (zxx * zy ** 2 - 2 * zxy * zx * zy + zyy * zx ** 2) / g2       # across the fall line: + = hollow, - = rib
    prof = (zxx * zx ** 2 + 2 * zxy * zx * zy + zyy * zy ** 2) / g2       # down the fall line: + = easing off, - = roll-over
    out["curv_plan"], out["curv_prof"] = (quant(np.clip(v[core] * 100, -50, 50), 1 / 16) for v in (plan, prof))

    # Winstral's Sx: the steepest angle up to terrain within 300 m upwind, averaged over rays at -15, 0, +15 degrees
    zc, rc = z[core], res[m:-m]
    far = 300 / mid
    dist = [k for k in [*range(1, 13), *np.arange(14, 60, 2)] if k <= far] + [far]
    for wind in T.WINDS:
        sx = np.empty((h, w), "float32")
        for r, c, hh, ww in blocks(h, w, 256):      # small pieces stay in the CPU cache
            here, rr = zc[r:r + hh, c:c + ww], rc[r:r + hh]
            tot = np.zeros((hh, ww), "float32")
            for off in (-15, 0, 15):
                best = np.full((hh, ww), -9., "float32")
                for k in dist:
                    zz, n = ray_sample(z, m + r, m + c, hh, ww, wind + off, k)
                    np.maximum(best, (zz - here) * np.float32(1 / n), out=best)
                tot += np.degrees(np.arctan(best / rr))
            sx[r:r + hh, c:c + ww] = tot / 3
        out[f"sx_{wind:03d}"] = quant(sx, 1 / 2)
    if bad[core].any():
        for v in out.values():
            v[bad[core]] = ND
    return args, out


# ------------------------------------------------------------ 4. horizon
def horizon_steps(true_res):
    """Sample distances in 20 m pixels: every pixel nearby, 3 % apart further out."""
    d, out = 1.0, []
    while d * true_res < FAR - true_res:
        out.append(d)
        d = max(d + 1, d * 1.03)
    return out


def horizon_angles(levels, pad, r0, c0, h, w, azimuths, true_res):
    """Skyline angle (degrees) at 20 m pixels for each azimuth. levels: raw DEM and two smoothed copies for far terrain."""
    z0 = levels[0][pad + r0:pad + r0 + h, pad + c0:pad + c0 + w]
    out = np.empty((len(azimuths), h, w), "float32")
    for i, az in enumerate(azimuths):
        best = np.full((h, w), -9., "float32")
        for px in horizon_steps(true_res):
            zz, n = ray_sample(levels[0 if px < 40 else 1 if px < 160 else 2], pad + r0, pad + c0, h, w, az, px)
            d = n * true_res
            drop = 0.87 * d * d / (2 * 6371000)        # curvature of the earth, less usual refraction
            np.maximum(best, (zz - z0 - np.float32(drop)) * np.float32(1 / d), out=best)
        out[i] = np.degrees(np.arctan(best))
    return out


def horizon_block(args):
    r0, c0, h, w = args
    lv = [np.load(p, mmap_mode="r") for p in G["levels"]]
    res = float(cos_rows(PAD + 2 * r0 + h, 1)[0]) * 20
    az = T.AZ0 + T.AZ_STEP * np.arange(T.AZ_N)
    out = np.empty((T.AZ_N, h, w), "uint8")
    for r, c, hh, ww in blocks(h, w, 256):              # pieces that fit in the CPU cache: 5 times faster
        a = horizon_angles(lv, PAD // 2, r0 + r, c0 + c, hh, ww, az, res)
        out[:, r:r + hh, c:c + ww] = np.clip(np.round((a - T.H_MIN) / T.H_RES), 0, 255)
    return args, out


def make_levels(dem_path, out):
    """20 m mean of the padded DEM, plus 3 and 9 pixel box means of it."""
    dem = np.load(dem_path, mmap_mode="r")
    H, W = dem.shape[0] // 2, dem.shape[1] // 2
    z = np.empty((H, W), "float32")
    for r in range(0, H, 1024):
        a = np.array(dem[2 * r:2 * min(r + 1024, H), :2 * W])
        a[a == ND] = 0                                  # holes cast no shadow
        z[r:r + 1024] = a.reshape(-1, 2, W, 2).mean((1, 3))
    paths = []
    for i, n in enumerate((1, 3, 9)):
        p = out / f"lev{i}.npy"
        np.save(p, z if n == 1 else uniform_filter(z, n))
        paths.append(str(p))
    return paths


# ------------------------------------------------------------ 5. solar
def solar_block(args):
    r0, c0, h, w = args
    t = G["g"]["transform"]
    b = (t[2] + c0 * 10, t[5] - (r0 + h) * 10, t[2] + (c0 + w) * 10, t[5] - r0 * 10)
    out = {"solar_winter": T.solar_energy(b, date(2025, 12, 1), date(2026, 2, 28), samples=5, every=2),
           "solar_spring": T.solar_energy(b, date(2026, 3, 15), date(2026, 4, 30), samples=3, every=2)}
    bad = T._read("slope", b) < 0
    for k in out:
        out[k] = np.where(bad, ND, quant(out[k], 1 / 128)).astype("float32")
    return args, out


# ------------------------------------------------------------ plumbing
def blocks(H, W, n=BLOCK):
    return [(r, c, min(n, H - r), min(n, W - c)) for r in range(0, H, n) for c in range(0, W, n)]


def init(state):
    os.nice(5)
    G.update(state)
    if "geo" in state:
        T.GEO = Path(state["geo"])


def run(fn, jobs, state, workers):
    """Results in order, a few at a time so finished blocks don't pile up in memory."""
    with Pool(workers, init, (state,)) as pool:
        for i in range(0, len(jobs), workers * 2):
            yield from pool.imap(fn, jobs[i:i + workers * 2])
            log(f"  {fn.__name__} {min(i + workers * 2, len(jobs))}/{len(jobs)}")


def profile(g, **kw):
    return {"driver": "GTiff", "crs": g["crs"], "transform": Affine(*g["transform"]), "width": g["width"], "height": g["height"],
            "count": 1, "dtype": "float32", "nodata": ND, "tiled": True, "blockxsize": 512, "blockysize": 512,
            "compress": "zstd", "zstd_level": 6, "predictor": 3, "num_threads": 6, "bigtiff": "yes", **kw}


def write_layers(results, g, folder):
    files = {}
    for (r, c, h, w), layers in results:
        for k, a in layers.items():
            if k not in files:
                files[k] = rasterio.open(folder / f".{k}.tmp.tif", "w", **profile(g))
            files[k].write(a, 1, window=Window(c, r, w, h))
    for k, f in files.items():
        f.close()
        finish(folder / f".{k}.tmp.tif", folder / f"{k}.tif", Resampling.average if k == "dem" else Resampling.nearest)


def finish(tmp, final, how):
    with rasterio.Env(GDAL_NUM_THREADS="8", COMPRESS_OVERVIEW="ZSTD", PREDICTOR_OVERVIEW="1" if how == Resampling.average and final.name == "horizon.tif" else "3", BIGTIFF_OVERVIEW="YES"):
        with rasterio.open(tmp, "r+") as ds:
            ds.build_overviews([2, 4, 8, 16, 32], how)
    tmp.replace(final)                                  # readers only ever see finished files
    log("  wrote", final.name, f"{final.stat().st_size / 1e6:.0f} MB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bounds", default=",".join(map(str, terrain_grid.REGION)))
    ap.add_argument("--out", type=Path, default=GEO)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--steps", default="download,dem,grid,horizon,solar")
    a = ap.parse_args()
    region, steps = tuple(map(float, a.bounds.split(","))), a.steps.split(",")
    g = terrain_grid.spec(region)
    work, grid = a.out / "terrain", a.out / "grid"
    work.mkdir(parents=True, exist_ok=True)
    grid.mkdir(parents=True, exist_ok=True)
    if not (grid / "grid.json").exists():
        (grid / "grid.json").write_text(json.dumps(g))
    if json.loads((grid / "grid.json").read_text()) != g:
        sys.exit("grid.json is for another region")
    x0, y0, x1, y1 = g["bounds"]
    pad = PAD * 10
    wide = transform_bounds("EPSG:3857", "EPSG:4269", x0 - pad, y0 - pad, x1 + pad, y1 + pad)
    names = tile_names(wide)
    dem_path = str(work / "dem_pad.npy")
    state = {"g": g, "dem": dem_path, "files": [str(SRC / f"USGS_13_{n}.tif") for n in names], "geo": str(a.out)}
    if "download" in steps:
        download(names)
    if "dem" in steps:
        log("dem", g["width"], "x", g["height"], names)
        shape = (g["height"] + 2 * PAD, g["width"] + 2 * PAD)
        np.lib.format.open_memmap(dem_path, mode="w+", dtype="float32", shape=shape).flush()
        hole, left = np.sum(list(run(dem_block, blocks(*shape), state, a.workers)), axis=0)
        log(f"  filled from Canada: {hole} px, still empty: {left} px")
    if "grid" in steps:
        log("grid")
        write_layers(run(grid_block, blocks(g["height"], g["width"]), state, a.workers), g, grid)
    if "horizon" in steps:
        log("horizon")
        state["levels"] = make_levels(dem_path, work)
        H, W = -(-g["height"] // 2), -(-g["width"] // 2)
        t = g["transform"]
        tmp = work / ".horizon.tmp.tif"
        prof = profile(g, transform=Affine(20, 0, t[2], 0, -20, t[5]), width=W, height=H, count=T.AZ_N, dtype="uint8", nodata=None,
                       blockxsize=256, blockysize=256, interleave="pixel", predictor=1)
        with rasterio.open(tmp, "w", **prof) as ds:
            for (r, c, h, w), v in run(horizon_block, blocks(H, W, 1024), state, a.workers):
                ds.write(v, window=Window(c, r, w, h))
        finish(tmp, work / "horizon.tif", Resampling.average)
        for p in state["levels"]:
            Path(p).unlink()
    if "solar" in steps:
        log("solar")
        write_layers(run(solar_block, blocks(g["height"], g["width"]), state, a.workers), g, grid)
    if a.steps == ap.get_default("steps"):
        Path(dem_path).unlink()                         # 4 GB, and quick to make again with --steps dem
    log("done")


if __name__ == "__main__":
    main()
