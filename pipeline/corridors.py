"""Narrow clear strips in thick woods (cut glades, trails, old roads) from the Vermont lidar -> GEO_DIR/grid/corridor.tif, 0-100 per 10 m cell.

  python pipeline/corridors.py                      high ground in Vermont (resumable: every block is cached)
  python pipeline/corridors.py west south east north  only that box

openness.tif averages the lidar over 10 m cells, so a 4 m wide cut trail through spruce reads as thick. Here the surfaces are read at
1.4 m: where the LAST return reaches the ground (within half a metre) a skier has room. A cell's score is how much clearer its best
3 m x 20 m strip (8 directions) is than the ground 17 m around it: a cut trail stands out from its woods, an open wood does not need to.
Best of several strip shapes at telling real ski lines in thick woods from random thick woods (Bolton, AUC .65; openness alone .53).
255 = not looked at (low ground, or no lidar): the finder then goes by openness alone.
Only 1 km blocks that reach 450 m with 150 m of relief around them are read: nothing lower holds a ski line, and it saves two thirds of
the download.
"""
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject
from rasterio.windows import Window
from scipy.ndimage import convolve, maximum_filter, minimum_filter, uniform_filter

from land_common import GRID, LAND, create, finish, grid
from land_lidar import EL, VT, read

B = 100                      # block: 100 x 100 cells of the 10 m grid
TOP, RELIEF, SLOPE = 450, 150, 10
DIR = LAND / "corridor_blocks"
STRIP, WIDTH, AROUND = 7, 2, 25   # 1.4 m pixels: half the strip's length, its width, the square it is compared with
KERNELS = []
for th in np.arange(0, np.pi, np.pi / 8):
    k = np.zeros((2 * STRIP + 1,) * 2, "f4")
    for i in np.linspace(-STRIP, STRIP, 4 * STRIP + 1):
        k[int(round(STRIP + i * np.sin(th))), int(round(STRIP + i * np.cos(th)))] = 1
    KERNELS.append(k / k.sum())


def blocks(box=None):
    """(row, col) of the 1 km blocks worth reading."""
    def reduce(name, how):
        with rasterio.open(GRID / f"{name}.tif") as ds:
            h, w = ds.height // B * B, ds.width // B * B
            a = ds.read(1, window=Window(0, 0, w, h)).astype("f4")
            if ds.nodata is not None:
                a[a == ds.nodata] = np.nan
            t = ds.transform
        with np.errstate(all="ignore"):
            import warnings
            warnings.simplefilter("ignore", RuntimeWarning)
            return how(how(a.reshape(h // B, B, w // B, B), axis=3), axis=1), t
    (top, t), (low, _), (steep, _) = reduce("dem", np.nanmax), reduce("dem", np.nanmin), reduce("slope", np.nanmax)
    relief = maximum_filter(np.nan_to_num(top, nan=-1e4), 3) - minimum_filter(np.nan_to_num(low, nan=1e4), 3)
    r, c = np.mgrid[0:top.shape[0], 0:top.shape[1]]
    from pyproj import Transformer
    lon, lat = Transformer.from_crs(grid()["crs"], 4326, always_xy=True).transform(t.c + (c + .5) * B * 10, t.f - (r + .5) * B * 10)
    w, s, e, n = box or VT
    ok = np.isfinite(top) & (top >= TOP) & (relief >= RELIEF) & (steep >= SLOPE) & (lon > w) & (lon < e) & (lat > s) & (lat < n)
    return [(int(a), int(b)) for a, b in zip(r[ok], c[ok])]


def block(rc):
    f = DIR / f"{rc[0]}_{rc[1]}.npy"
    if f.exists():
        return rc
    g = grid()
    x0, y1 = g["transform"].c + rc[1] * B * 10, g["transform"].f - rc[0] * B * 10
    b = (x0 - 40, y1 - B * 10 - 40, x0 + B * 10 + 40, y1 + 40)
    out = np.full((B, B), 255, "u1")
    with ThreadPoolExecutor(2) as ex:
        l, d = ex.submit(read, EL + "DSMLR.tif", b, 1), ex.submit(read, EL + "DEMHF.tif", b, 1)
        l, d = l.result(), d.result()
    if l is not None and d is not None and l[0].shape == d[0].shape:
        bad = (l[0] < -900) | (d[0] < -900)
        clear = np.where(bad, 0, l[0] - d[0] < .5).astype("f4")
        c = uniform_filter(clear, WIDTH)
        strip = np.max([convolve(c, k, mode="nearest") for k in KERNELS], axis=0) - uniform_filter(c, AROUND)
        strip[bad] = np.nan
        p = np.full((B, B), np.nan, "f4")
        reproject(strip, p, src_transform=l[1], src_crs=l[2], dst_transform=from_origin(x0, y1, 10, 10), dst_crs=g["crs"],
                  src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.max)
        out = np.where(np.isfinite(p), (np.clip(np.nan_to_num(p), 0, 1) * 100).round(), 255).astype("u1")
    tmp = f.with_suffix(".part.npy")
    np.save(tmp, out)
    os.replace(tmp, f)
    return rc


def main():
    DIR.mkdir(parents=True, exist_ok=True)
    box = [float(v) for v in sys.argv[1:5]] if len(sys.argv) > 4 else None
    todo, t0, bad = blocks(box), time.time(), 0
    print(len(todo), "blocks", flush=True)
    with ProcessPoolExecutor(14) as ex:
        jobs = {ex.submit(block, rc): rc for rc in todo}
        for n, j in enumerate(as_completed(jobs), 1):
            try:
                j.result()
            except Exception as e:
                bad += 1
                print("FAILED", jobs[j], repr(e)[:200], flush=True)
            if n % 200 == 0:
                print(f"{n}/{len(todo)}, {time.time() - t0:.0f} s", flush=True)
    if bad:
        sys.exit(f"{bad} blocks failed: run again")
    g = grid()
    a = np.full((g["height"], g["width"]), 255, "u1")
    for f in DIR.glob("*_*.npy"):
        if ".part" in f.name:
            continue
        r, c = (int(v) for v in f.stem.split("_"))
        a[r * B:(r + 1) * B, c * B:(c + 1) * B] = np.load(f)
    dst = create("corridor", "uint8", 255)
    dst.write(a, 1)
    finish(dst, "average", source="VCGI 2023 35 cm QL1 lidar, last return within 0.5 m of the ground, 3 m x 20 m strips against their surroundings")
    print(f"done, {time.time() - t0:.0f} s; cells looked at: {(a != 255).mean():.1%}")


if __name__ == "__main__":
    main()
