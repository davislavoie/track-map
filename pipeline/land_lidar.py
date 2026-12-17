"""Vermont lidar (spring 2023, leaf-off, QL1) + 2022 land cover -> GEO_DIR/land/lidar.tif, percentages per 10 m grid cell.

The surface models are read at 1.4 m (CORE) or 2.8 m (the rest) from the statewide cloud-optimised GeoTIFFs, nothing
is kept but the summary. First returns show the crowns; LAST returns show how far a laser pulse gets: in leafless
hardwoods it reaches the ground, in spruce-fir and dense regrowth it gets stuck. That is the basis for openness.
"""
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed

import numpy as np

from land_common import CORE, LAND, REGION, create, finish, grid, tile_bounds, tiles

import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import from_bounds

S3 = "https://vtopendata-prd.s3.us-east-2.amazonaws.com/"
EL, LC = S3 + "Elevation/STATEWIDE_2023_35cm_", S3 + "Landcover/STATEWIDE_2022_50cm_LANDCOVER_"
BANDS = ["first_below_0.5m", "first_0.5_5m", "first_above_3m", "last_above_0.5m", "last_0.5_3m", "last_above_3m", "height_max_m",
         "deciduous", "coniferous", "water", "built", "grass_shrub", "shrubland"]
VT = (-73.45, 42.72, -71.46, 45.02)
DIR = LAND / "lidar_tiles"


def read(url, bounds3857, level):
    with rasterio.open(url, overview_level=level) as d:
        b = transform_bounds("EPSG:3857", d.crs, *bounds3857)
        pad = 4 * d.res[0]
        w = from_bounds(b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad, d.transform).round_offsets().round_lengths()
        full = rasterio.windows.Window(0, 0, d.width, d.height)
        try:
            w = w.intersection(full)
        except rasterio.errors.WindowError:
            return None
        return d.read(1, window=w), d.window_transform(w), d.crs


def to_grid(a, tf, crs, t, how=Resampling.average):
    g = grid()
    b = tile_bounds(t, g)
    out = np.full((t[2], t[3]), np.nan, "f4")
    reproject(a.astype("f4"), out, src_transform=tf, src_crs=crs, dst_transform=from_origin(b[0], b[3], 10, 10), dst_crs=g["crs"],
              src_nodata=np.nan, dst_nodata=np.nan, resampling=how)
    return out


def tile(t, fine=True):
    """fine: surface models at 1.4 m (25 samples a cell); else 2.8 m: a quarter of the download, r = 0.98 with the fine result."""
    out = DIR / f"{t[0]}_{t[1]}.npz"
    if out.exists():
        return t, "cached"
    b = tile_bounds(t)
    res = np.full((len(BANDS), t[2], t[3]), 255, "u1")
    cover = read(LC + "Base.tif", b, 1)
    if cover is not None and (cover[0] > 0).any():
        (a, tf, crs) = cover
        with ThreadPoolExecutor(5) as ex:   # waiting for S3 is the slow part
            canopy, shrub = (ex.submit(read, LC + n + ".tif", b, 1) for n in ("TreeCanopy", "Shrublands"))
            f, l, d = (ex.submit(read, EL + n + ".tif", b, 1 if fine else 2) for n in ("DSMFR", "DSMLR", "DEMHF"))
            canopy, shrub, f, l, d = (x.result() for x in (canopy, shrub, f, l, d))
        valid = to_grid(a > 0, tf, crs, t)
        for k, (src, vals) in enumerate([(canopy, (2,)), (canopy, (1,)), (cover, (4,)), (cover, (5, 6, 7, 8)), (cover, (2, 3)), (shrub, (1,))]):
            pct = to_grid(np.isin(src[0], vals), src[1], src[2], t) * 100
            res[7 + k] = np.where(valid > .5, np.nan_to_num(pct).round(), 255)
        bad = (f[0] < -900) | (l[0] < -900) | (d[0] < -900)
        fh, lh = f[0] - d[0], l[0] - d[0]
        tf, crs = f[1], f[2]
        masks = [fh < .5, (fh >= .5) & (fh < 5), fh >= 3, lh >= .5, (lh >= .5) & (lh < 3), lh >= 3]
        seen = to_grid(~bad, tf, crs, t)
        for k, m in enumerate(masks):
            x = m.astype("f4"); x[bad] = np.nan
            p = to_grid(x, tf, crs, t) * 100
            res[k] = np.where(np.isfinite(p) & (seen > .5), np.nan_to_num(p).round(), 255)
        x = np.clip(fh, 0, 50).astype("f4"); x[bad] = np.nan
        p = to_grid(x, tf, crs, t, Resampling.max)
        res[6] = np.where(np.isfinite(p) & (seen > .5), np.nan_to_num(p).round(), 255)
    tmp = out.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, a=res)
    tmp.replace(out)
    return t, "ok"


def main():
    DIR.mkdir(parents=True, exist_ok=True)
    core = list(tiles(CORE))
    # ponytail: tiles entirely outside VT's bounding box are skipped; those inside NH/NY come back empty (land cover = 0)
    todo = core + [t for t in tiles((max(REGION[0], VT[0]), REGION[1], VT[2], REGION[3])) if t not in set(core)]
    if "--core" in sys.argv:
        todo = core
    bad = 0
    with ProcessPoolExecutor(14) as ex:
        jobs = {ex.submit(tile, t, t in set(core)): t for t in todo}
        for n, j in enumerate(as_completed(jobs), 1):
            try:
                print(n, "/", len(todo), *j.result(), flush=True)
            except Exception as e:
                bad += 1
                print("FAILED", jobs[j], repr(e)[:200], flush=True)
    if bad:
        sys.exit(f"{bad} tiles failed: run again")
    with create("lidar", "uint8", 255, len(BANDS), folder=LAND, interleave="band") as dst:
        pass
    dst = rasterio.open(LAND / "lidar.part.tif", "r+")
    for t in todo:
        dst.write(np.load(DIR / f"{t[0]}_{t[1]}.npz")["a"], window=rasterio.windows.Window(t[1], t[0], t[3], t[2]))
    for i, b in enumerate(BANDS, 1):
        dst.set_band_description(i, b)
    finish(dst, "average", source="VCGI 2023 35 cm QL1 lidar (DSM first/last return, DEM) and 2022 50 cm land cover (VCGI / UVM SAL)",
           vintage="2023 lidar (spring, leaf-off), 2022 land cover")


if __name__ == "__main__":
    main()
