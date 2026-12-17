#!/usr/bin/env python3
"""How much lighter or darker each place of the aerial photos should be to match the satellite picture -> GEO_DIR/grid/winter_gain.tif

  python pipeline/winter_gain.py        after winter_tiles.py has made the photo tiles; a minute

Both pictures are compared as they look from far away (a 200 m blur), in brightness only. Stored as gain x 100; 0 = no photo.
"""
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
from affine import Affine
from PIL import Image
from scipy.ndimage import gaussian_filter

os.environ.setdefault("GDAL_CACHEMAX", "200")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.features import winter as w  # noqa: E402
from land_common import GRID  # noqa: E402

N = 32          # a zoom 14 tile is 2446 m of map, sampled as 32 x 32 boxes of 76


def one(p):
    z, x, y = int(p.parts[-3]), int(p.parts[-2]), int(p.stem)
    b, light = w.tile_box(z, x, y), np.array([.35, .5, .15])
    a = np.asarray(Image.open(p).resize((N, N), Image.Resampling.BOX)).astype("f4") @ light
    s = w.satellite(b)
    if s is None:
        return None
    f = w.far(s, w.relief(b)[0]) @ light
    k = w.SIZE // N
    return x, y, a, f.reshape(N, k, N, k).mean((1, 3))


def main():
    files = sorted((w.CACHE / w.RAW / "14").glob("*/*.jpg"))
    with ProcessPoolExecutor(8) as ex:
        res = [r for r in ex.map(one, files, chunksize=32) if r]
    x0, y0 = min(r[0] for r in res), min(r[1] for r in res)
    W, H = (max(r[0] for r in res) - x0 + 1) * N, (max(r[1] for r in res) - y0 + 1) * N
    photo, sat, have = (np.zeros((H, W), "f4") for _ in range(3))
    for x, y, a, f in res:
        i = np.s_[(y - y0) * N:(y - y0 + 1) * N, (x - x0) * N:(x - x0 + 1) * N]
        photo[i], sat[i], have[i] = a, f, 1
    sig = 200 / (76 * .72)
    blur = lambda a: gaussian_filter(a * have, sig)
    gain = np.clip((blur(sat) + 25 * blur(have)) / (blur(photo) + 25 * blur(have) + 1e-6), .65, 1.7)
    b = w.tile_box(14, x0, y0)
    px = (b[2] - b[0]) / N
    t = Affine(px, 0, b[0], 0, -px, b[3])
    tmp = GRID / "winter_gain.part.tif"
    with rasterio.open(tmp, "w", driver="GTiff", crs="EPSG:3857", transform=t, width=W, height=H, count=1, dtype="uint8", nodata=0, tiled=True, compress="deflate") as d:
        d.write(np.where(have > 0, (gain * 100).round(), 0).astype("u1"), 1)
    tmp.replace(GRID / "winter_gain.tif")
    print(len(res), "tiles; gain 5/50/95%:", np.percentile(gain[have > 0], [5, 50, 95]).round(2))


if __name__ == "__main__":
    main()
