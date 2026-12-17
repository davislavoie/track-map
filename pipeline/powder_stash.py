#!/usr/bin/env python3
"""Where wind-blown powder collects and keeps: a 0-1 "stash" index on the 10 m grid -> GEO_DIR/grid/powder_stash.tif

  python pipeline/powder_stash.py      ~10 minutes on 6 cores; rerun after powder_load.py / persist_model.py have run

Geometric mean of the things that make a stash, each 0-1 (weights in W):
  shelter  lee from the winds that moved snow last winter (shares from GEO_DIR/powder/season_2526.json, else W/NW), sx rasters
  pitch    steep enough to ski powder, not so steep it slides: best 17-28 degrees
  trees    open enough trees (openness), as pipeline/spots.py
  height   colder and snowier higher up
  crest    a short way below the upwind ridge (where the wind drops its load), not far down the slope
  cool     little winter sun, so it stays soft
  feed     a big windward slope or ridge behind it to blow snow in
When grid/powder_load_mean.tif and powder_days_mean.tif (four winters of storms and drift, pipeline/powder_load.py) and grid/snow_persist.tif (snow lasting longer in spring, seen from space)
exist, they multiply in. Nothing here is personal; it is physics plus last winter's weather.
"""
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window
from scipy.ndimage import uniform_filter

os.environ.setdefault("GDAL_CACHEMAX", "200")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from land_common import GEO, create, finish  # noqa: E402
from spots import ramp, read, trees  # noqa: E402

CORE, M = 1024, 448
W = dict(shelter=.28, pitch=.2, trees=.2, height=.12, crest=.08, cool=.06, feed=.06)
SECTORS = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}


def drift_weights():
    """Share of last winter's drifting by the direction the wind came FROM."""
    try:
        d = json.loads((GEO / "powder/season_2526.json").read_text())["summary"]["drift_from_pct"]
        tot = sum(d.values())
        return {SECTORS[k]: v / tot for k, v in d.items() if v / tot >= .02}
    except (OSError, KeyError, ValueError):
        return {225: .2, 270: .45, 315: .35}


def shift(a, dr, dc):
    """the value dr rows up and dc columns left (NaN off the edge)"""
    o = np.full_like(a, np.nan)
    H, Wd = a.shape
    o[max(0, dr):H + min(0, dr), max(0, dc):Wd + min(0, dc)] = a[max(0, -dr):H - max(0, dr), max(0, -dc):Wd - max(0, dc)]
    return o


def parts(f, k, wind):
    """f: rasters of one window; k: ground metres per map metre; wind: {from_deg: share}."""
    s, dem = f["slope"], f["dem"]
    sx = sum(w * f[f"sx_{d:03d}"] for d, w in wind.items()) / sum(wind.values())
    # the upwind ridge, on a 20 m grid: the highest ground within 900 m towards where the wind came from
    z = np.nan_to_num(dem, nan=0.).astype("f4")
    H, Wd = z.shape
    z = z[:H // 2 * 2, :Wd // 2 * 2].reshape(H // 2, 2, Wd // 2, 2).mean((1, 3))
    cell, ridges, low = 20 * k, [], np.zeros(z.shape, "f4")
    main = sorted(wind, key=wind.get, reverse=True)[:3]
    for ang in main:
        sa, ca = np.sin(np.radians(ang)), np.cos(np.radians(ang))
        best = np.full(z.shape, -1e9, "f4")
        for dist in range(30, 901, 45):
            q = np.nan_to_num(shift(z, int(round(ca * dist / cell)), int(round(-sa * dist / cell))), nan=-1e9)
            best = np.maximum(best, q)
        for dist in (2000, 2500, 3000):
            low += np.nan_to_num(shift(z, int(round(ca * dist / cell)), int(round(-sa * dist / cell))), nan=0) / (3 * len(main))
        ridges.append(best)
    ridge = np.median(ridges, 0)
    up = lambda a: np.pad(np.repeat(np.repeat(a, 2, 0), 2, 1), ((0, H % 2), (0, Wd % 2)), mode="edge")
    crest, rise = up(ridge - z), up(ridge - low)
    smooth = lambda v: uniform_filter(np.nan_to_num(v), 5) / np.maximum(uniform_filter(np.isfinite(v).astype("f4"), 5), .2)
    p = dict(shelter=ramp(smooth(sx), 4, 20), pitch=ramp(s, 10, 17) * (1 - ramp(s, 28, 38)), trees=trees(np.nan_to_num(smooth(f["openness"])), f["openness_src"]),
             height=ramp(dem, 400, 740), crest=ramp(crest, -5, 25) * (1 - .6 * ramp(crest, 260, 520)), cool=1 - .8 * ramp(smooth(f["solar_winter"]), 1.9, 3.0),
             feed=.4 + .6 * ramp(rise, 80, 400))
    v = np.exp(sum(W[n] * np.log(np.maximum(p[n], .02)) for n in W))
    # evidence from the weather and from space: % extra snow from drifting (4 winters' mean), days of soft snow, later melt-out.
    # Powder days is a regional signal: it barely helps (or slightly hurts) picking one slope over its neighbours, but it is what
    # lifts the snowier areas up a region-wide list, which is how the list is used.
    for extra, lo, hi in (("powder_load_mean", 0, 10), ("powder_days_mean", 15, 55), ("snow_persist", -5, 15)):
        if extra in f:
            e = ramp(f[extra], lo, hi)
            v = v * np.where(np.isfinite(e), .5 + .5 * e, 1)
    bad = np.isnan(dem) | (s > 45) | (f["access"] == 3) | (np.nan_to_num(f["land_flags"]).astype(int) & (1 | 16) > 0)
    return np.where(bad, np.nan, v)


def tile(job):
    r0, c0, wind, extras = job
    w = Window(c0 - M, r0 - M, CORE + 2 * M, CORE + 2 * M)
    names = ["dem", "slope", "openness", "openness_src", "solar_winter", "access", "land_flags"] + [f"sx_{d:03d}" for d in wind] + extras
    f = {n: read(n, w) for n in names}
    if np.isnan(f["dem"]).all() or np.nanmax(f["dem"]) < 300:
        return r0, c0, None
    with rasterio.open(GEO / "grid/dem.tif") as d:
        lat = 44.3
        y = d.window_transform(w).f - 5 * (CORE + 2 * M)
        lat = float(np.degrees(np.arctan(np.sinh(y / 6378137))))
    v = parts(f, float(np.cos(np.radians(lat))), wind)[M:M + CORE, M:M + CORE]
    return r0, c0, np.where(np.isnan(v), 255, np.clip(v * 200, 0, 200)).round().astype("u1")


def main():
    t0, wind = time.time(), drift_weights()
    extras = [n for n in ("powder_load_mean", "powder_days_mean", "snow_persist") if (GEO / f"grid/{n}.tif").exists()]
    print("wind shares", {k: round(v, 2) for k, v in wind.items()}, "extra evidence", extras, flush=True)
    with rasterio.open(GEO / "grid/dem.tif") as d:
        H, Wd = d.height, d.width
    jobs = [(r, c, wind, extras) for r in range(0, H, CORE) for c in range(0, Wd, CORE)]
    dst = create("powder_stash", "uint8", 255)
    with ProcessPoolExecutor(6) as ex:
        for i, (r, c, a) in enumerate(ex.map(tile, jobs)):
            if a is not None:
                h, wd = min(CORE, H - r), min(CORE, Wd - c)
                dst.write(a[:h, :wd], 1, window=Window(c, r, wd, h))
            if i % 100 == 99:
                print(f"{i + 1}/{len(jobs)} {time.time() - t0:.0f} s", flush=True)
    finish(dst, "average", source="pipeline/powder_stash.py: terrain, openness, last winter's drift directions" + (" + " + ", ".join(extras) if extras else ""),
           scale="value/200 = 0-1 stash index", wind=json.dumps(wind))
    print("done", round(time.time() - t0), "s")


if __name__ == "__main__":
    main()
