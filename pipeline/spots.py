#!/usr/bin/env python3
"""Every plausible descent in REGION, from terrain and forest alone -> GEO_DIR/spots/spots.json.gz (read by app/features/spots.py).

  python pipeline/spots.py [west south east north]     needs grid/* from terrain.py, land_*.py and corridors.py; a C compiler; ~20 min on 8 cores
  python pipeline/spots.py tops                         only add parking_top (nearest lot to each line's top) to the existing file

1. quality 0-1 of each 10 m cell = open enough trees x skiable slope x height. Closed land, the lift-served part of ski areas, deer
   wintering areas, water, mapped streams and rivers, creeks the terrain shows (15 ha draining through), mapped cliffs, buildings,
   ploughed roads and ground over 43 degrees can never be entered; following a smaller drainage costs.
2. spots_trace.c finds the best downhill line from every cell (drop on good ground earns, distance on bad ground costs, and a step
   well off the fall line earns nothing, so no long traverses).
3. The best lines that don't share ground are kept, measured, and described: steepness, trees, shade, wind shelter, land, parking.
Nothing personal goes in here, and nobody has checked these places: they are candidates to look at, not recommendations.
"""
from __future__ import annotations

import ctypes
import gzip
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.windows import Window
from scipy.ndimage import distance_transform_edt, gaussian_filter, maximum_filter, uniform_filter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.features import land, terrain  # noqa: E402

GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
OUT = GEO / "spots"
CORE, MARGIN = 1024, 448      # 10 m cells: a tile, and how far a line may run out of it (3.2 km on the ground)
MIN_DROP = 120                # metres
APART = 8                     # cells either side of a kept line that count as its ground
SHARED = .9                   # a line is dropped when this much of it runs on ground already taken
FAN, FAN_FRAC = 10, .4        # fans: start 100 m out from each top, kept when worth 40% of the top's best line
FALL = .35, .7                # cosine off the fall line that earns nothing / everything (about 70 and 45 degrees)
CREEK_HA = 5, 15              # area draining through a cell: following it starts to cost / it is a creek, never entered
STREAM_M = 8                  # mapped streams and rivers: blocked this far either side
LIFT_M = 150                  # a ski area is closed within this of its lifts and downhill runs; its backcountry stays open
SX = [0, 45, 90, 135, 180, 225, 270, 315]
R_RESORT, R_LIFTS, R_WATER, R_CLIFF, R_DEER, R_MAPPED, R_TRAIL, R_NATURAL = 1, 2, 16, 32, 8, 4, 64, 128


def ramp(x, a, b):
    return np.clip((x - a) / (b - a), 0, 1)


def trees(open_, src):
    """0 = too thick, 1 = comfortable. Mapped ski lines sit mostly above .55 (lidar) or .5 (satellite, which is squashed)."""
    return np.where(src == 1, ramp(open_, .28, .68), ramp(open_, .28, .58))


def steep(s):
    """Skiable slope: nothing below 6 degrees, best 12-32, fading out by 43."""
    return ramp(s, 5, 12) * (1 - .9 * ramp(s, 32, 43))


def build_lib():
    so = Path(tempfile.gettempdir()) / f"spots_trace_{os.getpid()}.so"
    subprocess.run([os.getenv("CC", "cc"), "-O3", "-march=native", "-shared", "-fPIC", "-o", so, Path(__file__).with_name("spots_trace.c"), "-lm"], check=True)
    return str(so)


def read(name, w):
    with rasterio.open(GEO / "grid" / f"{name}.tif") as ds:
        a = ds.read(1, window=w, boundless=True, fill_value=ds.nodata if ds.nodata is not None else 0).astype("f4")
        if ds.nodata is not None:
            a[a == ds.nodata] = np.nan
    return a


def tile(args):
    so, r0, c0 = args
    lib = ctypes.CDLL(so)
    f, i = np.ctypeslib.ndpointer("f4", flags="C"), np.ctypeslib.ndpointer("i4", flags="C")
    lib.trace.argtypes = [f, f, ctypes.c_int, ctypes.c_int, ctypes.c_float, f, i, ctypes.c_float, ctypes.c_float, ctypes.c_float]
    lib.flowacc.argtypes = [f, ctypes.c_int, ctypes.c_int, f]
    n = CORE + 2 * MARGIN
    w = Window(c0 - MARGIN, r0 - MARGIN, n, n)
    with rasterio.open(GEO / "grid/dem.tif") as ds:
        t = ds.window_transform(w)
    dem = read("dem", w)
    if np.isnan(dem).all() or np.nanmax(dem) < 350:
        return []
    k = float(terrain.cos_lat(t.f - 5 * n))
    slope = read("slope", w)
    op, src, acc = read("openness", w), read("openness_src", w), read("access", w)
    flags, ftype, road = np.nan_to_num(read("land_flags", w)).astype(int), read("forest_type", w), read("road_distance", w)
    z = gaussian_filter(np.where(np.isnan(dem), -999, dem), 1).astype("f4")
    tr = trees(np.nan_to_num(op), src)
    # a lone gap in thick woods is not a glade: half the score is the 50 m neighbourhood
    # a cut trail through thick woods: openness averages it away at 10 m, corridor.tif (pipeline/corridors.py, 1.4 m lidar) sees the
    # strip. Not looked at (NaN) = openness alone. The woods either side don't count against it.
    co = read("corridor", w) / 100 if (GEO / "grid/corridor.tif").exists() else np.full((n, n), np.nan)
    cut = np.where(np.isfinite(co), .7 * ramp(np.nan_to_num(co), .5, .75), 0)
    tr = np.maximum(tr, cut)
    ground = steep(slope) * (.45 + .55 * ramp(dem, 300, 700))
    q = np.maximum((.5 * tr + .5 * uniform_filter(tr, 7)) * ground, cut * ground)
    lifts = (flags & R_LIFTS) > 0   # only the lift-served part of a ski area is closed: Big Jay, Bolton's Nebraska side stay open
    resort = (flags & R_RESORT > 0) & (distance_transform_edt(~lifts) * 10 * k < LIFT_M) if lifts.any() else np.zeros_like(lifts)
    bad = np.isnan(dem) | np.isnan(op) | np.isnan(slope) | (slope > 43) | (acc == 3) | resort | (flags & (R_WATER | R_CLIFF | R_DEER) > 0) | (ftype == 6) | (ftype == 7) | (road < 20)
    # mapped streams and rivers, every cell they touch (land_flags has them at 5 m, but a thin band leaks diagonally on the 10 m grid)
    streams = [row[-1].buffer(STREAM_M / k) for row in land.features("stream", (t.c, t.f - n * 10, t.c + n * 10, t.f), ["stream", "river"])]
    if streams:
        bad |= rasterize(streams, out_shape=(n, n), transform=t, fill=0, default_value=1, all_touched=True, dtype="uint8") > 0
    # creeks the map doesn't have: where enough ground drains through, the line stops; following a drainage costs (lines used to
    # run down creek beds, the steepest way down)
    fa = np.empty((n, n), "f4")
    lib.flowacc(np.ascontiguousarray(np.where(np.isnan(dem), np.nan, z).astype("f4")), n, n, fa)
    ha = fa * (10 * k) ** 2 / 1e4
    q = q * (1 - .7 * ramp(ha, *CREEK_HA))
    q = np.where(bad | (ha >= CREEK_HA[1]), -1, q).astype("f4")
    best, nxt = np.empty((n, n), "f4"), np.empty((n, n), "i4")
    if lib.trace(np.ascontiguousarray(z), np.ascontiguousarray(q), n, n, 10 * k, best, nxt, .12, *FALL):
        raise MemoryError
    good = best >= .42 * MIN_DROP
    # starts: the best points of the line map, and every knob or ridge top with a good way down (people start laps there)
    top = good & ((best == maximum_filter(best, 7)) | (z == maximum_filter(np.nan_to_num(z, nan=-1e9), 9)))
    top[:MARGIN] = top[-MARGIN:] = False; top[:, :MARGIN] = top[:, -MARGIN:] = False
    starts = np.flatnonzero(top)
    starts = starts[np.argsort(-best.flat[starts])]
    used, flat, out = np.zeros((n, n), bool), nxt.ravel(), []
    yy, xx = np.mgrid[-APART:APART + 1, -APART:APART + 1]
    disk = yy ** 2 + xx ** 2 <= APART ** 2
    ang = np.radians(np.arange(0, 360, 11.25))
    seg = np.linspace(0, 1, FAN + 1)

    def follow(j):
        p = []
        while j >= 0:
            p.append(j); j = int(flat[j])
        return np.divmod(np.array(p), n)

    def keep(r, c, score):
        for a, b in zip(r[::4], c[::4]):
            if APART <= a < n - APART and APART <= b < n - APART:
                used[a - APART:a + APART + 1, b - APART:b + APART + 1] |= disk
        if dem[r[0], c[0]] - dem[r[-1], c[-1]] >= MIN_DROP:
            out.append((score, t.c + (c + .5) * 10, t.f - (r + .5) * 10))

    for s in starts:
        r, c = follow(int(s))
        if len(r) >= 2 and used[r, c].mean() <= SHARED:
            keep(r, c, float(best.flat[s]))
        # laps fan out from a top: the tracer gives one best line, which from a summit leaves a good lap within 50 m to reach a long
        # run-out. So per compass sector also take the best way down starting FAN cells out, if it is worth at least FAN_FRAC as much
        r0, c0 = int(r[0]), int(c[0])
        rr = np.clip(np.round(r0 - FAN * np.cos(ang)).astype(int), 0, n - 1); cc = np.clip(np.round(c0 + FAN * np.sin(ang)).astype(int), 0, n - 1)
        val = np.where((q[rr, cc] >= 0) & (z[rr, cc] < z[r0, c0]), best[rr, cc] + (z[r0, c0] - z[rr, cc]) * np.maximum(q[rr, cc], 0), -1)
        for sec in range(8):
            m = np.arange(sec * 4, sec * 4 + 4); kb = m[np.argmax(val[m])]
            if val[kb] <= 0 or val[kb] < FAN_FRAC * best[r0, c0]:
                continue
            sr, sc = np.round(r0 + seg * (rr[kb] - r0)).astype(int), np.round(c0 + seg * (cc[kb] - c0)).astype(int)
            if (q[sr, sc] < 0).any():
                continue
            fr, fc = follow(int(rr[kb] * n + cc[kb]))
            fr, fc = np.r_[sr[:-1], fr].astype(int), np.r_[sc[:-1], fc].astype(int)
            if used[fr, fc].mean() <= SHARED:
                keep(fr, fc, float(val[kb]))
    if not out:
        return []
    # the ground around each line
    L = {nm: read(nm, w) for nm in ["aspect", "solar_winter", "forest_type", "loss_year", "canopy_height", "land_type"] + [f"sx_{d:03d}" for d in SX]}
    res = []
    for score, x, y in out:
        r, c = ((t.f - y) / 10).astype(int), ((x - t.c) / 10).astype(int)
        lo = (max(0, r.min() - 16), max(0, c.min() - 16)); win = np.s_[lo[0]:r.max() + 17, lo[1]:c.max() + 17]
        m = np.ones(dem[win].shape, bool); m[r - lo[0], c - lo[1]] = False
        d = distance_transform_edt(m)
        near, zone = d <= 4, (d <= 14) & (q[win] > .45)          # ~30 m either side; good ground within ~100 m
        e, sl, o = dem[r, c], slope[win][near], op[r, c]
        sx, sy = gaussian_filter(x, 2.5, mode="nearest"), gaussian_filter(y, 2.5, mode="nearest")   # the line is a guide, not a grid staircase
        dist = np.r_[0, np.cumsum(np.hypot(np.diff(sx), np.diff(sy)) * k)]
        asp = L["aspect"][r, c]; ok = np.isfinite(asp) & (asp >= 0); rad = np.radians(asp[ok])
        ft = L["forest_type"][r, c]; loss = L["loss_year"][win][near]; loss = loss[(loss > 2000)]
        ac = acc[r, c]; fl = flags[r, c]
        steps = np.hypot(np.diff(x), np.diff(y)) * k; sel = np.r_[0, np.cumsum(steps)]
        res.append({
            "score": score, "x": sx, "y": sy, "e": e, "dist": dist, "top": float(e[0]), "bottom": float(e[-1]), "drop": float(e[0] - e[-1]), "length": float(dist[-1]),
            "slope": [float(v) for v in np.nanpercentile(slope[r, c], [25, 50, 90])], "steep30": float((sl >= 30).mean()), "max_near": float(np.nanpercentile(sl, 99)),
            "open": float(np.nanmedian(o)), "open_lo": float(np.nanpercentile(o, 20)), "thick": float((tr[r, c] < .25).mean()), "src": int(np.nanmedian(src[r, c])), "tree_q": float(tr[r, c].mean()),
            "hectares": float(zone.sum() * (10 * k) ** 2 / 1e4), "aspect": float(np.degrees(np.arctan2(np.sin(rad).mean(), np.cos(rad).mean())) % 360) if ok.any() else None,
            "solar": float(np.nanmean(L["solar_winter"][r, c])), "sx": [float(np.nanmean(L[f"sx_{a:03d}"][r, c])) for a in SX],
            "forest": {int(a): float((ft == a).mean()) for a in np.unique(ft[np.isfinite(ft)])}, "cut": int(np.median(loss)) if len(loss) > .3 * near.sum() else None,
            "access": {int(a): float((ac == a).mean()) for a in np.unique(ac[np.isfinite(ac)])}, "mapped": float((fl & R_MAPPED > 0).mean()), "natural": float((fl & R_NATURAL > 0).mean()),
            "trail": float((fl & R_TRAIL > 0).mean()), "height": float(np.nanmedian(L["canopy_height"][r, c])),
        })
    return res


def merge(found):
    """Best first; drop a line that shares most of its ground with a better one (tiles find the same line from both sides)."""
    taken, keep = set(), []
    for s in sorted(found, key=lambda s: -s["score"]):
        c = {(int(a // 30), int(b // 30)) for a, b in zip(s["x"], s["y"])}
        if len(c & taken) > SHARED * len(c):
            continue
        taken |= c
        keep.append(s)
    return keep


WAY = "north northeast east southeast south southwest west northwest".split()


def top_parking(lat, lon):
    """The nearest winter lot to the top: for lines you reach over the ridge (skin up the front, ski this side, skin back up)."""
    return [{k: p.get(k) for k in ("name", "kind", "lat", "lon", "distance_m")} for p in land.nearest_parking(lat, lon, limit=1, radius=8000)]


def add_top_parking():
    """python pipeline/spots.py tops: add parking_top to an existing spots.json.gz without finding the lines again (~30 s)."""
    f = OUT / "spots.json.gz"
    d = json.loads(gzip.decompress(f.read_bytes()))
    for s in d["spots"]:
        s["parking_top"] = top_parking(s["line"][0][1], s["line"][0][0])
    tmp = f.with_suffix(".part")
    tmp.write_bytes(gzip.compress(json.dumps(d, separators=(",", ":")).encode()))
    tmp.replace(f)
    print(f"{len(d['spots'])} spots: parking at the top added")


def places(s):
    """Name, land, parking and neighbours, from the vector store. Distances are straight lines."""
    lon, lat = np.degrees(s["x"] / terrain.R), np.degrees(np.arctan(np.sinh(s["y"] / terrain.R)))
    mid = len(lat) // 2
    pk = land.nearest("peak", lat[0], lon[0], kinds=("peak",), radius=6000, keep=None, limit=6)
    pk = next((p for p in pk if p["name"]), None)
    if pk:
        # which side of the summit the line is on: from the summit to the middle of the line
        dy, dx = (lat[mid] - pk["lat"]) * 111.2, (lon[mid] - pk["lon"]) * 111.2 * np.cos(np.radians(lat[mid]))
        side = WAY[int((np.degrees(np.arctan2(dx, dy)) % 360 + 22.5) // 45) % 8]
        far = float(np.hypot(dx, dy))
        s["name"] = f"{pk['name']}, {side} side" if far < 2.2 else f"{far / 1.609:.1f} mi {side} of {pk['name']}"
        s["peak"] = pk["name"]
    else:
        s["name"], s["peak"] = f"Unnamed hill at {lat[0]:.3f}, {lon[0]:.3f}", None
    s["parking"] = [{k: p.get(k) for k in ("name", "kind", "lat", "lon", "distance_m", "quality", "winter")} for p in land.nearest_parking(lat[-1], lon[-1], limit=2, radius=8000)]
    for p in s["parking"]:
        p["elev"] = float(terrain.sample("dem", p["lat"], p["lon"])["dem"][0])
        p["to_top_m"] = float(np.hypot((p["lat"] - lat[0]) * 111200, (p["lon"] - lon[0]) * 111200 * np.cos(np.radians(lat[0]))))
    s["parking_top"] = top_parking(lat[0], lon[0])
    near = land.nearest("piste", lat[mid], lon[mid], kinds=("skitour", "backcountry", "glade"), radius=600)
    s["ski_line"] = next(({"name": n["name"], "distance_m": n["distance_m"]} for n in near), None)
    tr = land.nearest(("trail", "route"), lat[0], lon[0], kinds=("path", "track", "bridleway", "hiking", "ski", "catamount"), radius=1500, keep=lambda k, a: a.get("access") not in ("no", "private"))
    s["trail_top"] = next(({"name": n["name"], "distance_m": n["distance_m"]} for n in tr), None)
    s["land"] = [{k: u[k] for k in ("name", "type", "holder", "access_note")} for u in land.owner(lat[mid], lon[mid])["units"][:2]]
    cut = np.r_[np.arange(0, len(lat) - 1, max(1, len(lat) // 60)), len(lat) - 1]
    s["line"] = [[round(float(a), 5), round(float(b), 5)] for a, b in zip(lon[cut], lat[cut])]
    s["profile"] = [[round(float(s["dist"][i])), round(float(s["e"][i]))] for i in cut]
    s["id"] = f"{lat[0]:.4f}_{-lon[0]:.4f}"
    for k in ("x", "y", "e", "dist"):
        s.pop(k)
    return {k: (round(v, 3) if isinstance(v, float) else [round(x, 2) for x in v] if k in ("sx", "slope") else v) for k, v in s.items()}


def main():
    t0 = time.time()
    with rasterio.open(GEO / "grid/dem.tif") as ds:
        t, H, W = ds.transform, ds.height, ds.width
    box = [float(v) for v in sys.argv[1:5]] if len(sys.argv) > 4 else None
    jobs, so = [], build_lib()
    for r in range(0, H, CORE):
        for c in range(0, W, CORE):
            lon0, lat1 = terrain.lonlat(t.c + c * 10, t.f - r * 10); lon1, lat0 = terrain.lonlat(t.c + (c + CORE) * 10, t.f - (r + CORE) * 10)
            if not box or (lon1 > box[0] and lon0 < box[2] and lat1 > box[1] and lat0 < box[3]):
                jobs.append((so, r, c))
    with ProcessPoolExecutor(8) as ex:
        found = []
        for i, res in enumerate(ex.map(tile, jobs)):
            found += res
            if i % 50 == 49:
                print(f"{i + 1}/{len(jobs)} tiles, {len(found)} lines, {time.time() - t0:.0f} s", flush=True)
        keep = merge(found)
        print(f"{len(found)} lines, {len(keep)} after merging, {time.time() - t0:.0f} s", flush=True)
        spots = list(ex.map(places, keep, chunksize=20))
    os.unlink(so)
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / ("spots.json.gz" if not box else "test.json.gz")
    tmp = f.with_suffix(".part")
    tmp.write_bytes(gzip.compress(json.dumps({"made": time.time(), "region": box, "spots": spots}, separators=(",", ":")).encode()))
    tmp.replace(f)
    print(f"{len(spots)} spots -> {f} ({f.stat().st_size / 1e6:.1f} MB), {time.time() - t0:.0f} s")


if __name__ == "__main__":
    add_top_parking() if sys.argv[1:2] == ["tops"] else main()
