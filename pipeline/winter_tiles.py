#!/usr/bin/env python3
"""Make the Winter map's photo tiles ahead of time, where the hills are, so the map opens at once.

  python pipeline/winter_tiles.py        an hour or two; stop and restart whenever you like

Vermont zoom 15 comes from the state's files on AWS; New Hampshire starts at zoom 14, three requests at a time, to go easy on a
university's server. Zooms 14 and 13 are then put together from those. Everything else is made when somebody looks at it.
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.features import terrain, winter as w  # noqa: E402

HIGH = 420   # metres: tiles with nothing above this can wait


def wanted(z, box):
    import math
    n = 2 ** z
    col = lambda lon: int((lon + 180) / 360 * n)
    row = lambda lat: int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    for x in range(col(box[0]), col(box[2]) + 1):
        for y in range(row(box[3]), row(box[1]) + 1):
            z_, _ = terrain.read_window("dem", w.tile_box(z, x, y)) if inside(z, x, y) else (np.array([np.nan]), 0)
            if np.isfinite(z_).any() and np.nanmax(z_) >= HIGH:
                yield z, x, y


def inside(z, x, y):
    return w.touches(w.lonlat_box(w.tile_box(z, x, y)), w.REGION)


def run(jobs, n, what):
    t, jobs = time.time(), list(jobs)
    print(what, len(jobs), "tiles", flush=True)
    with ThreadPoolExecutor(n) as ex:
        for i, _ in enumerate(ex.map(lambda j: w.tile_bytes(*j), jobs)):
            if i % 1000 == 999:
                print(" ", i + 1, round(time.time() - t), "s", flush=True)
    print("  done", round(time.time() - t), "s", flush=True)


vt = (-73.45, 43.6, -71.46, 45.02)
border = lambda lat: -72.56 + max(0, lat - 43.6) * .72      # roughly the Connecticut River
mid = lambda j: w.lonlat_box(w.tile_box(*j))
run([j for j in wanted(15, vt) if mid(j)[0] < border(mid(j)[1]) + .05], 8, "Vermont, zoom 15")
run([j for j in wanted(14, (-72.4, 43.6, -71.0, 45.02)) if mid(j)[2] > border(mid(j)[1])], 3, "New Hampshire, zoom 14")
run(wanted(14, vt), 6, "zoom 14")
run(wanted(13, w.REGION), 6, "zoom 13")
