#!/usr/bin/env python3
"""Make the Winter map's photo tiles ahead of time, where the hills are, so the map opens at once.

  python pipeline/winter_tiles.py        a few hours; stop and restart whenever you like

Vermont's photos come from the state's files on AWS at zoom 15; New Hampshire's at zoom 14, three requests at a time, to go easy on a
university's server. winter_gain.py then evens out their brightness, and the finished tiles for zoom 11-15 are made from them, plus
zoom 16 where there are hills. Closer than that is made when somebody looks at it.
"""
import math
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path

import numpy as np

os.environ.setdefault("GDAL_CACHEMAX", "200")      # MB per process. GDAL's own default, 5% of the memory each, once filled the machine
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.features import terrain, winter as w  # noqa: E402

HIGH = 420   # metres: closer than zoom 15 only where there is something to ski
VT = (-73.45, 43.6, -71.46, 45.02)


def wanted(z, box, ok=None):
    n = 2 ** z
    col = lambda lon: int((lon + 180) / 360 * n)
    row = lambda lat: int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    for x in range(col(box[0]), col(box[2]) + 1):
        for y in range(row(box[3]), row(box[1]) + 1):
            if inside(z, x, y) and (ok is None or ok((z, x, y))):
                yield z, x, y


@cache
def top(z, x, y):
    a, _ = terrain.read_window("dem", w.tile_box(z, x, y))
    return float(np.nanmax(a)) if np.isfinite(a).any() else 0.


def high(j):
    return top(13, j[1] >> j[0] - 13, j[2] >> j[0] - 13) >= HIGH


@cache
def have(z):
    return {(z, int(p.parts[-2]), int(p.stem)) for p in (w.CACHE / w.RAW / str(z)).glob("*/*.jpg")}


def inside(z, x, y):
    return w.touches(w.lonlat_box(w.tile_box(z, x, y)), w.REGION)


def run(jobs, n, what, fn=w.raw):
    t, jobs = time.time(), list(jobs)
    print(what, len(jobs), "tiles", flush=True)
    with ProcessPoolExecutor(n) as ex:       # processes, not threads: each keeps the big files open, and toning is real work
        for i, _ in enumerate(ex.map(job, [(fn.__name__, *j) for j in jobs], chunksize=8)):
            if i % 1000 == 999:
                print(" ", i + 1, round(time.time() - t), "s", flush=True)
    print("  done", round(time.time() - t), "s", flush=True)


def job(a):
    try:
        getattr(w, a[0])(*a[1:])
    except Exception as e:
        print("  failed", a, repr(e)[:120], flush=True)


if __name__ == "__main__":
    border = lambda lat: -72.56 + max(0, lat - 43.6) * .72      # roughly the Connecticut River
    mid = lambda j: w.lonlat_box(w.tile_box(*j))
    run(wanted(15, VT, lambda j: mid(j)[0] < border(mid(j)[1]) + .05), 8, "Vermont photos, zoom 15")
    run(wanted(14, (-72.4, 43.6, -71.0, 45.02), lambda j: mid(j)[2] > border(mid(j)[1])), 3, "New Hampshire photos, zoom 14")
    run(wanted(14, w.REGION), 8, "photos, zoom 14")
    subprocess.run([sys.executable, str(Path(__file__).with_name("winter_gain.py"))], check=True)
    for z in (15, 8, 13, 12, 11):
        run(wanted(z, w.REGION, (lambda j: j in have(15)) if z == 15 else None), 8, f"finished, zoom {z}", w.make)
    run(wanted(16, w.REGION, lambda j: high(j) and mid(j)[0] < border(mid(j)[1])), 8, "finished, zoom 16, the hills of Vermont", w.make)
