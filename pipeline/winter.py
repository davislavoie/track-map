#!/usr/bin/env python3
"""A winter view of REGION from space -> GEO_DIR/grid/winter.tif (RGB, 10 m), the far-out half of the Winter base map.

  python pipeline/winter.py        ~3 GB of downloads, ~10 minutes

Sentinel-2 true colour from one clear day with snow everywhere (14 March 2025), so there are no seams in the light or the snow line;
the one tile without it uses its own best day. Reflectance is toned so that open snow is white but keeps its shading.
Close up, app/features/winter.py switches to Vermont's leaf-off aerial photos.
"""
import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window

from land_common import LAND, create, finish, grid, tiles
from land_s2 import fetch

DAY = "2025-03-14"
DIR = LAND / "winter"


def band(code, item, name):
    out = DIR / f"{code}-{name}.tif"
    if not out.exists():
        a = item["assets"][name]
        tmp = out.with_suffix(".part")
        with fetch(a["href"]) as m:
            tmp.write_bytes(m.read())
        tmp.replace(out)
    return out


def tone(a):
    """Reflectance 0-1.1 -> 0-255: lifts the grey of leafless woods, rolls off towards white on open snow."""
    x = np.clip((a - .01) / 1.0, 0, 1.2)
    return 255 * np.clip(1.08 * x ** .62 / (1 + .1 * x), 0, 1)


def main():
    DIR.mkdir(parents=True, exist_ok=True)
    g, src = grid(), []
    for code, items in sorted(json.loads((LAND / "s2/scenes.json").read_text()).items()):
        it = next((i for i in items if i["properties"]["datetime"].startswith(DAY)), items[0])
        rb = it["assets"]["red"]["raster:bands"][0]
        with ThreadPoolExecutor(3) as ex:
            files = list(ex.map(lambda n: band(code, it, n), ("red", "green", "blue")))
        print(code, it["properties"]["datetime"][:10], flush=True)
        src.append((it["properties"]["datetime"].startswith(DAY), rb["scale"], rb.get("offset", 0),
                    [WarpedVRT(rasterio.open(f), crs=g["crs"], transform=g["transform"], width=g["width"], height=g["height"], resampling=Resampling.bilinear, src_nodata=0, nodata=0) for f in files]))
    src.sort(key=lambda s: not s[0])     # the common day wins where tiles overlap
    dst = create("winter", "uint8", 0, 3)
    for r, c, h, w in tiles():
        win, out = Window(c, r, w, h), np.zeros((3, h, w), "f4")
        for _, scale, off, vs in src:
            if (out[0] > 0).all():
                break
            raw = np.stack([v.read(1, window=win).astype("f4") for v in vs])
            use = (raw > 0).all(0) & (out[0] == 0)
            out[:, use] = np.clip(tone(raw[:, use] * scale + off), 1, 255)
        dst.write(out.round().astype("u1"), window=win)
    finish(dst, "average", source="Copernicus Sentinel-2 L2A (Earth Search on AWS)", vintage=DAY)
    print("done")


if __name__ == "__main__":
    main()
