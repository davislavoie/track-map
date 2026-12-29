"""Where the wind put last winter's snow, and where it stayed soft: the drift model on the 10 m grid.

  python -m pipeline.powder_load tables 2526 2425 2324 2223    hourly snow budget per 3 km cell and height -> GEO_DIR/powder/tables_<winter>.npz
  python -m pipeline.powder_load grid                          GEO_DIR/grid/powder_load.tif, powder_days.tif and the 4-winter versions
  python -m pipeline.powder_load stats                         which terrain collected most, stability between winters, known places

How it works
 1. Every hour, at every cell and height: new dry snow joins a loose pool. Wind above the threshold of Li & Pomeroy (1997) carries part of it
    (Pomeroy & Gray's transport law, over a 300 m fetch), booked under the direction it came from. Thaw or rain locks the pool. Snow also
    stops being loose by itself after a day or two.
 2. Every 10 m pixel: how exposed is the ground upwind (shelter angle sx below zero, few trees)? That snow is picked up. How sheltered is the
    pixel itself? That is where it lands, more in hollows. And while it is snowing, a ridge's lee side gets more even above forest.
 3. Extra snow = sum over the 8 wind directions, each hour's snow weighted by how long it then stayed dry.
 4. Powder days: a separate hourly count of soft new snow, ended by thaw, rain, sun on that slope, wind in the open, or age.
The constants come from the literature or are set by judgement. Nothing here was fitted to measured drifts.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sys
import time
from multiprocessing import get_context

import numpy as np
from numba import njit, prange

from app.features import terrain as T
from pipeline import land_common as L
from pipeline import powder_weather as W

log = logging.getLogger("powder")
OUT = W.OUT
WINTERS = ["2526", "2425", "2324", "2223"]
LEVELS = np.array([100, 300, 500, 700, 900, 1100, 1300, 1500, 1700, 1900], "float32")
SUN_W, SUN_S = np.array([0, 1, 2, 3, 4.5], "float32"), np.array([0, 1.5, 3, 4.5, 6], "float32")   # clear-sky beam on the slope, kWh/m2/day: Dec-Feb and mid Mar-Apr

FETCH = 300.0          # m of open ground that feeds a drift
LOOSE_H = 36.0         # new snow stays easy to move for about this long
THAW_C, THAW_H, RAIN_MM = 1.0, 3, 1.0
LIFE_H = 7 * 24        # snow that stayed dry this long counts fully
POWDER_CM = 10.0       # this much soft new snow makes a powder day
GAIN = 3.0             # a drift zone is about a third as wide as the ground that feeds it
CLING = .25            # extra snow from the sky itself on a lee slope in wind (preferential deposition, measured at 10-40 %)


# ------------------------------------------------------------ rules for one hour
@njit(cache=True)
def threshold(t):
    """Wind (10 m, m/s) that starts to move dry snow at t C. Li & Pomeroy 1997."""
    t = min(t, 0.)
    return 9.43 + .18 * t + .0033 * t * t


@njit(cache=True)
def carry(u, t):
    """mm of water per hour that a wind can take off FETCH metres of open ground. Pomeroy & Gray / Pomeroy, Gray & Landine."""
    return 0. if u < threshold(t) else u ** 4.04 / 458800. * 3600. / FETCH


@njit(cache=True)
def sectors(deg):
    """(sector, next sector, share of the next one) for a wind direction, 8 sectors."""
    p = (deg % 360.) / 45.
    i = int(p)
    return i % 8, (i + 1) % 8, p - i


@njit(cache=True)
def budget(temp, rain, snow, swe, wind, deg):
    """One place, all hours. Returns moved[8], lee[8] (cm, weighted by life), snow weighted by life, plain moved[8], plain snow, life per hour."""
    n = len(temp)
    life = np.zeros(n)
    warm, wet_mm, dry = 0, 0., 0.
    spoiled = np.zeros(n, np.bool_)
    for i in range(n):
        warm = warm + 1 if temp[i] >= THAW_C else 0
        wet_mm = wet_mm + rain[i] if rain[i] > .05 else wet_mm * .7
        spoiled[i] = warm >= THAW_H or wet_mm >= RAIN_MM
    for i in range(n - 1, -1, -1):
        dry = 0. if spoiled[i] else dry + 1
        life[i] = min(dry, LIFE_H) / LIFE_H
    moved, lee, plain = np.zeros(8), np.zeros(8), np.zeros(8)
    tot, tot_plain, cm, mm = 0., 0., 0., 0.
    keep = math.exp(-1 / LOOSE_H)
    for i in range(n):
        if spoiled[i] or temp[i] >= THAW_C:
            cm = mm = 0.
        a, b, f = sectors(deg[i])
        s = snow[i]
        if s > 0:
            cm, mm = cm + s, mm + swe[i]
            tot += s * life[i]
            tot_plain += s
            g = s * life[i] * min(max((wind[i] - 4) / 10, 0.), 1.)
            lee[a] += g * (1 - f)
            lee[b] += g * f
        if mm > .05:
            c = carry(wind[i], temp[i])
            if c > 0:
                share = 1 - math.exp(-c / mm)
                d = cm * share
                moved[a] += d * life[i] * (1 - f)
                moved[b] += d * life[i] * f
                plain[a] += d * (1 - f)
                plain[b] += d * f
                cm, mm = cm - d, mm * (1 - share)
        cm, mm = cm * keep, mm * keep
    return moved, lee, tot, plain, tot_plain, life


SUN_A, SUN_B = 3.0, 3.0


def sun_warming(beam):
    """How much warmer than the air (C) the surface of new snow gets, from the day's direct sun on it in kWh/m2: snow a day old absorbs
    some 20 % of it over about five hours, loses ~75 W/m2 to a clear sky and ~15 W/m2 per degree to the air. So a south slope in
    February sun (4 kWh/m2) crusts at about -6 C air, a north slope (under 1) only when the air thaws."""
    return np.maximum(SUN_A * np.asarray(beam) - SUN_B, 0)


@njit(cache=True)
def powder_days(temp, rain, snow, wind, swe, day_beam, exposed):
    """Days with POWDER_CM or more of soft new snow. day_beam: warming by the sun per day (C), applied to the day's warmest sunny hour."""
    n = len(temp)
    pool, mm, warm, wet_mm, good, top = 0., 0., 0, 0., 0, -99.
    for i in range(n):
        h = i % 24
        warm = warm + 1 if temp[i] >= THAW_C else 0
        wet_mm = wet_mm + rain[i] if rain[i] > .05 else wet_mm * .7
        pool += snow[i]
        mm += swe[i]
        if warm >= THAW_H or wet_mm >= RAIN_MM:
            pool = mm = 0.
        if 15 <= h <= 20:               # 10 am to 4 pm
            top = max(top, temp[i])
        if h == 21:
            w = day_beam[i // 24]
            if w > 0 and top + w >= THAW_C:
                pool = mm = 0.
            top = -99.
        if exposed and mm > .05:
            k = math.exp(-carry(wind[i], temp[i]) / mm)
            pool, mm = pool * k, mm * k
        tau = 24 * (3 + 3 * min(max((-temp[i] - 1) / 7, 0.), 1.))    # it settles and ages: 3 days near freezing, 6 in real cold
        k = math.exp(-1 / tau)
        pool, mm = pool * k, mm * k
        if pool >= POWDER_CM:
            good += 1
    return good / 24


# ------------------------------------------------------------ tables
def sun_of_day(time_, sun):
    """(position between the Dec-Feb and the mid Mar-Apr solar layers, cloud factor per day and cell)."""
    doy = np.array([time.gmtime(int(t)).tm_yday for t in time_[::24]])
    dec = -23.44 * np.cos(2 * np.pi * (doy + 10) / 365.25)
    pos = np.clip((dec + 18.5) / (6. + 18.5), 0, 1.35)
    day = sun.reshape(len(doy), 24, -1).mean(1)
    clear = np.array([np.percentile(day[max(0, i - 10):i + 11], 98) for i in range(len(doy))])     # the sunniest days around that date
    return pos.astype("float32"), np.clip((day / clear[:, None] - .25) / .6, 0, 1).astype("float32")


@njit(parallel=True, cache=True)
def _run(temp, rain, snow, swe, wind, deg, pos, cloud, sun_w, sun_s, full):
    n = temp.shape[1]
    moved, lee, plain, tot, tot_plain = np.zeros((n, 8)), np.zeros((n, 8)), np.zeros((n, 8)), np.zeros(n), np.zeros(n)
    days = np.zeros((n, len(sun_w), len(sun_s), 2))
    for p in prange(n):
        moved[p], lee[p], tot[p], plain[p], tot_plain[p], _ = budget(temp[:, p], rain[:, p], snow[:, p], swe[:, p], wind[:, p], deg[:, p])
        if not full[p]:
            continue
        for a in range(len(sun_w)):
            for b in range(len(sun_s)):
                beam = np.zeros(len(pos))
                for d in range(len(pos)):
                    beam[d] = max(SUN_A * max(sun_w[a] + (sun_s[b] - sun_w[a]) * pos[d], 0.) * cloud[d, p] - SUN_B, 0.)
                for e in range(2):
                    days[p, a, b, e] = powder_days(temp[:, p], rain[:, p], snow[:, p], wind[:, p], swe[:, p], beam, e == 1)
    return moved, lee, plain, tot, tot_plain, days


def tables(winter: str):
    import numba
    numba.set_num_threads(8)
    s = W.Season(winter)
    H, C = s.ground.shape
    rr, cc = (x.ravel().astype("float32") for x in np.mgrid[:H, :C])
    pos, cloud = sun_of_day(s.time, s.f["sun"].reshape(len(s.time), -1))
    full = np.ones(H * C, bool)
    out = {k: [] for k in ("moved", "lee", "plain", "tot", "tot_plain", "days")}
    p = {k: np.asarray(v).reshape(len(v), -1) for k, v in s.f.items()}
    for z in LEVELS:
        w = W.at_height(p, s.ground.ravel()[None], np.full((1, H * C), z, "float32"))
        r = _run(*(np.asfortranarray(w[k].astype("float32")) for k in ("temp", "rain", "snow", "swe", "wind", "dir")), pos, cloud, SUN_W, SUN_S, full)
        for k, v in zip(out, r):
            out[k].append(v.reshape(H, C, *v.shape[1:]).astype("float32"))
        log.info("%s %d m: snow %.0f cm, moved %.0f cm, powder days in the shade %.0f", winter, z, r[4].mean(), r[2].sum(1).mean(), r[5][:, 0, 0, 0].mean())
    np.savez_compressed(OUT / f"tables_{winter}.npz", levels=LEVELS, sun_w=SUN_W, sun_s=SUN_S, **{k: np.stack(v) for k, v in out.items()})


# ------------------------------------------------------------ the 10 m grid
STEPS = np.array([20, 45, 80, 120, 170, 230, 300, 390, 500, 640, 800], "float32")        # m upwind
_edges = np.r_[0, (STEPS[1:] + STEPS[:-1]) / 2, 880]
SHARE = (np.diff(_edges) * np.exp(-STEPS / 300)).astype("float32")             # near ground feeds a drift more than far ground; snow in suspension goes far
SHARE /= SHARE.sum()
PAD = 128              # pixels around a tile: 900 m on the ground


def roughness(canopy, height, openness):
    """1 = wind at the snow like in the open, ~0.05 under closed softwood. canopy %, height m, openness 0-1 (leafless)."""
    cover = np.clip(canopy / 100, 0, 1) * np.clip((height - 1.5) / 3.5, 0, 1)
    return (1 - cover) + cover * (.05 + .2 * np.clip(openness, 0, 1))


@njit(cache=True)
def _clip01(x):
    return min(max(x, 0.), 1.)


@njit(cache=True, fastmath=True)
def _pixels(z, sx, rough, tpi, slope, beam_w, beam_s, row0, rowx, rowy, col0, colx, coly, share, steps, res, pad, moved, lee, days, levels, sun_w, sun_s, load, pdays):
    """sx [8, rows, cols] etc. include the padding; load and pdays [winter, rows, cols] don't. moved, lee: [winter, level, row, col, 8], already divided by the snow."""
    H, C = load.shape[1:]
    nw = load.shape[0]
    off = np.zeros((8, len(steps), 2), np.int64)
    for d in range(8):
        for k in range(len(steps)):
            off[d, k, 0] = int(round(-math.cos(math.radians(d * 45)) * steps[k] / res))
            off[d, k, 1] = int(round(math.sin(math.radians(d * 45)) * steps[k] / res))
    dep, cling = np.zeros(8), np.zeros(8)
    for y in range(H):
        for x in range(C):
            i, j = y + pad, x + pad
            if not z[i, j] > -900:
                continue
            hold = 1 - _clip01((slope[i, j] - 42) / 18)                 # very steep ground sheds it
            hollow = 1 + .5 * _clip01(-tpi[i, j] / 10)
            rise, bare = 0., 0.
            for d in range(8):
                s = sx[d, i, j]
                feed = 0.
                for k in range(len(steps)):
                    a, b = i + off[d, k, 0], j + off[d, k, 1]
                    feed += share[k] * _clip01((2 - sx[d, a, b]) / 12) * rough[a, b]
                catch = _clip01(s / 15)
                out = _clip01((2 - s) / 12) * rough[i, j]
                dep[d] = GAIN * feed * catch * hollow * hold - .8 * out
                cling[d] = CLING * hold * (_clip01((s - 3) / 17) - .6 * _clip01((2 - s) / 12))
            # cell position, height between levels
            r = row0 + rowx * x + rowy * y
            c = col0 + colx * x + coly * y
            r, c = min(max(r, 0.), moved.shape[2] - 1.001), min(max(c, 0.), moved.shape[3] - 1.001)
            r0, c0 = int(r), int(c)
            fr, fc = r - r0, c - c0
            bw, bs = beam_w[i, j], beam_s[i, j]
            a0, b0 = 0, 0
            while a0 < len(sun_w) - 2 and bw > sun_w[a0 + 1]:
                a0 += 1
            while b0 < len(sun_s) - 2 and bs > sun_s[b0 + 1]:
                b0 += 1
            fa, fb = _clip01((bw - sun_w[a0]) / (sun_w[a0 + 1] - sun_w[a0])), _clip01((bs - sun_s[b0]) / (sun_s[b0 + 1] - sun_s[b0]))
            here = min(max((z[i, j] - levels[0]) / 200., 0.), len(levels) - 1.001)
            l0 = int(here)
            fl = here - l0
            for w in range(nw):
                tot, blown, all_ = 0., 0., 1e-9
                for d in range(8):
                    # the wind that loads a slope is the one at the crest above it
                    up = min(max((z[i, j] + 200 * math.tan(math.radians(max(sx[d, i, j], 0.))) - levels[0]) / 200., 0.), len(levels) - 1.001)
                    m0 = int(up)
                    fm = up - m0
                    mv = le = 0.
                    for q in range(4):
                        rr, cc = r0 + (q >> 1), c0 + (q & 1)
                        g = (fr if q >> 1 else 1 - fr) * (fc if q & 1 else 1 - fc)
                        mv += g * (moved[w, m0, rr, cc, d] * (1 - fm) + moved[w, m0 + 1, rr, cc, d] * fm)
                        le += g * (lee[w, m0, rr, cc, d] * (1 - fm) + lee[w, m0 + 1, rr, cc, d] * fm)
                    tot += mv * dep[d] + le * cling[d]
                    blown += mv * _clip01((2 - sx[d, i, j]) / 12)
                    all_ += mv
                load[w, y, x] = max(tot, -.95)
                e = _clip01(blown / all_ * rough[i, j])
                v = 0.
                for q in range(4):
                    rr, cc = r0 + (q >> 1), c0 + (q & 1)
                    g = (fr if q >> 1 else 1 - fr) * (fc if q & 1 else 1 - fc)
                    for t in range(8):
                        lv, aa, bb = l0 + (t >> 2), a0 + (t >> 1 & 1), b0 + (t & 1)
                        h = g * (fl if t >> 2 else 1 - fl) * (fa if t >> 1 & 1 else 1 - fa) * (fb if t & 1 else 1 - fb)
                        if h > 0:
                            v += h * (days[w, lv, rr, cc, aa, bb, 0] * (1 - e) + days[w, lv, rr, cc, aa, bb, 1] * e)
                pdays[w, y, x] = v


G: dict = {}


def _init():
    os.nice(5)
    G.update(read_tables())


def read_tables(winters=None):
    ws = winters or [w for w in WINTERS if (OUT / f"tables_{w}.npz").exists()]
    t = [np.load(OUT / f"tables_{w}.npz") for w in ws]
    tot = [np.maximum(x["tot"], 5)[..., None] for x in t]
    return {"winters": ws, "moved": np.stack([x["moved"] / s for x, s in zip(t, tot)]), "lee": np.stack([x["lee"] / s for x, s in zip(t, tot)]),
            "days": np.stack([x["days"] for x in t])}


def tile(job, tab=None):
    """(load, powder days) for one tile: float32 [winter, rows, cols], NaN where there is no terrain."""
    r, c, h, w = job
    tab = tab or G
    g = L.grid()
    tr = g["transform"]
    b = (tr.c + (c - PAD) * 10, tr.f - (r + h + PAD) * 10, tr.c + (c + w + PAD) * 10, tr.f - (r - PAD) * 10)
    read = lambda k: T.read_window(k, b)[0]
    z = read("dem")
    sx = np.stack([np.nan_to_num(read(f"sx_{d:03d}"), nan=5.) for d in T.WINDS])
    open_ = read("openness")
    ht, cov = read("canopy_height"), read("canopy")
    rough = roughness(np.nan_to_num(cov, nan=80), np.nan_to_num(ht, nan=10), np.nan_to_num(open_, nan=.4)).astype("float32")
    water = read("forest_type") == 7
    light = np.where(np.isfinite(open_), .1 + .85 * np.clip(open_, 0, 1), .5).astype("float32")     # what the trees let through
    bw, bs = (np.nan_to_num(np.maximum(read(k), 0)) * light for k in ("solar_winter", "solar_spring"))
    load, days = (np.full((len(tab["winters"]), h, w), np.nan, "float32") for _ in range(2))
    # tile pixel -> HRRR cell: straight enough over 7 km for a plane through three corners
    pos = lambda px, py: W.cell(T.lonlat(tr.c + (c + px + .5) * 10, tr.f - (r + py + .5) * 10)[1], T.lonlat(tr.c + (c + px + .5) * 10, tr.f - (r + py + .5) * 10)[0])
    (ra, ca), (rb, cb), (rc, cc) = pos(0, 0), pos(w, 0), pos(0, h)
    res = 10 * float(T.cos_lat((b[1] + b[3]) / 2))
    _pixels(np.nan_to_num(z, nan=-9999), sx.astype("float32"), rough, np.nan_to_num(read("tpi")), np.nan_to_num(read("slope")), bw.astype("float32"), bs.astype("float32"),
            float(ra), float(rb - ra) / w, float(rc - ra) / h, float(ca), float(cb - ca) / w, float(cc - ca) / h, SHARE, STEPS, res, PAD,
            tab["moved"], tab["lee"], tab["days"], LEVELS, SUN_W, SUN_S, load, days)
    wet = water[PAD:-PAD, PAD:-PAD]
    load[:, wet] = np.nan
    return load, days


def _job(job):
    load, days = tile(job)
    return job, load, days


def grid(workers=6):
    from rasterio.windows import Window
    tab = read_tables()
    ws = tab["winters"]
    del tab
    span = lambda w: f"20{w[:2]}-11-01/20{w[2:]}-04-30"
    how = "model: HRRR analyses, wind transport, terrain shelter; pipeline/powder_load.py"
    d1 = L.create("powder_load", "int16", -32768)
    d2 = L.create("powder_days", "uint8", 255)
    d3 = L.create("powder_load_mean", "int16", -32768, count=2)
    d4 = L.create("powder_days_mean", "uint8", 255, count=2)
    jobs, t0, done = list(L.tiles()), time.time(), 0
    cc = []
    q = lambda a, lo, hi, nd, t: np.where(np.isfinite(a), np.clip(np.rint(np.nan_to_num(a)), lo, hi), nd).astype(t)
    with get_context("forkserver").Pool(workers, _init) as pool:
        for (r, c, h, w), load, days in pool.imap_unordered(_job, jobs):
            win = Window(c, r, w, h)
            load = load * 100
            d1.write(q(load[0], -95, 900, -32768, "int16"), 1, window=win)
            d2.write(q(days[0], 0, 250, 255, "uint8"), 1, window=win)
            d3.write(q(load.mean(0), -95, 900, -32768, "int16"), 1, window=win)
            d3.write(q(load.min(0), -95, 900, -32768, "int16"), 2, window=win)
            d4.write(q(days.mean(0), 0, 250, 255, "uint8"), 1, window=win)
            d4.write(q(days.min(0), 0, 250, 255, "uint8"), 2, window=win)
            yy, xx = np.mgrid[16:h:32, 16:w:32]
            cc.append(np.concatenate([(yy + r).reshape(1, -1), (xx + c).reshape(1, -1), load[:, 16::32, 16::32].reshape(len(ws), -1), days[:, 16::32, 16::32].reshape(len(ws), -1)]).T)
            done += 1
            if done % 60 == 0:
                log.info("%d of %d tiles, %.0f s", done, len(jobs), time.time() - t0)
    np.save(OUT / "sample_years.npy", np.concatenate(cc).astype("float32"))      # row, col, load per winter (x100), days per winter
    (OUT / "sample_years.json").write_text(json.dumps({"winters": ws}))
    L.finish(d1, source=how, period=span(ws[0]), units="extra snow from wind and shelter, % of what fell there (0 = flat ground out of the wind)")
    L.finish(d2, source=how, period=span(ws[0]), units="days with at least 10 cm of soft new snow")
    b = {"winters": ",".join(ws), "source": how}
    L.finish(d3, **b, units="%, band 1 mean over the winters, band 2 lowest winter")
    L.finish(d4, **b, units="days, band 1 mean over the winters, band 2 lowest winter")


# ------------------------------------------------------------ the storm table for the page
AREAS = {"Mansfield-Bolton": [(44.544, -72.814), (44.47, -72.84), (44.42, -72.85)], "Jay": [(44.925, -72.525), (44.87, -72.57)],
         "Worcester Range": [(44.50, -72.56), (44.43, -72.59)], "Camels Hump-Mad River": [(44.32, -72.886), (44.20, -72.92), (44.13, -72.91)],
         "Northeast Kingdom": [(44.57, -71.89), (44.67, -71.95), (44.74, -71.72)], "Whites": [(44.27, -71.30), (44.16, -71.64), (44.21, -71.41), (44.10, -71.36)]}
BANDS = (400, 700, 1000, 1300)
TOP = {"Mansfield-Bolton": 1300, "Whites": 1300}
ASPECTS = {"N": 0, "E": 90, "S": 180, "W": 270}


def typical_sun(n=400000, seed=1):
    """Median clear-sky beam (kWh/m2/day, Dec-Feb and spring) on 20-35 degree slopes facing N, E, S, W, from the solar layers."""
    rng = np.random.default_rng(seed)
    lat, lon = rng.uniform(L.REGION[1] + .02, L.REGION[3] - .02, n), rng.uniform(L.REGION[0] + .2, L.REGION[2] - .1, n)   # the whole area (it once stopped at 43.7)
    v = T.sample(["slope", "aspect", "solar_winter", "solar_spring"], lat, lon)
    out = {}
    for k, a in ASPECTS.items():
        m = (v["slope"] >= 20) & (v["slope"] <= 35) & (abs((v["aspect"] - a + 180) % 360 - 180) < 22.5)
        out[k] = (float(np.nanmedian(v["solar_winter"][m])), float(np.nanmedian(v["solar_spring"][m])), int(m.sum()))
    return out


def _vec_dir(deg, w):
    r = np.radians(deg)
    x, y = (w * np.sin(r)).sum(), (w * np.cos(r)).sum()
    return (math.degrees(math.atan2(x, y)) % 360, math.hypot(x, y) / max(w.sum(), 1e-9)) if w.sum() > 0 else (None, None)


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(int(t)))


def storms(winter: str = "2526") -> dict:
    from app.features._snow_point import compass
    s = W.Season(winter)
    ts = s.time
    pts = [(a, p) for a, ps in AREAS.items() for p in ps]
    r, c = W.cell(np.array([p[0] for _, p in pts]), np.array([p[1] for _, p in pts]))
    wx = {z: s.at(r, c, z) for z in BANDS}
    area_ix = {a: [i for i, (b, _) in enumerate(pts) if b == a] for a in AREAS}
    hi = {a: TOP.get(a, 1000) for a in AREAS}
    ridge = {k: np.stack([wx[1000][k][:, i] for i in range(len(pts))], 1) for k in wx[1000]}
    series = np.mean([wx[hi[a]]["snow"][:, area_ix[a]].mean(1) for a in AREAS], 0)
    sun = typical_sun()
    pos, cloud = sun_of_day(ts, s.pick("sun", r, c))
    from app.features import _snow_grids as sg
    gx, gy = sg.merc(np.array([p[1] for _, p in pts]), np.array([p[0] for _, p in pts]))
    gc, gr = ((gx - sg.TRANSFORM.c) / sg.RES).astype(int), ((sg.TRANSFORM.f - gy) / sg.RES).astype(int)
    nohrsc = np.load(W.WX / winter / "snowfall.npy") if (W.WX / winter / "snowfall.npy").exists() else None
    snodas = np.load(W.WX / winter / "snodas.npz")["depth"] if (W.WX / winter / "snodas.npz").exists() else None
    found = []
    for a, b in W.split_storms(series, .1, 9):
        tot = {ar: {str(z): round(float(wx[z]["snow"][a:b, area_ix[ar]].sum(0).mean()), 1) for z in BANDS if z <= TOP.get(ar, 1000)} for ar in AREAS}
        if max(t[str(hi[ar])] for ar, t in tot.items()) < 8:
            continue
        sn, sw = wx[1000]["snow"][a:b].sum(), wx[1000]["swe"][a:b].sum()
        wsn = ridge["snow"][a:b]
        during = _vec_dir(ridge["dir"][a:b], wsn)
        e = min(b + 48, len(ts))
        u, t = ridge["wind"][b:e], ridge["temp"][b:e]
        thr = np.vectorize(threshold)(t)
        q = np.where(u >= thr, u ** 3, 0)
        after = _vec_dir(ridge["dir"][b:e], q)
        lo = wx[700]
        # what ended it at 700 m: the first thaw (3 h at 1 C) or rain spell after it
        end, kind = None, None
        warm = 0
        for i in range(b, len(ts)):
            tt, rr = lo["temp"][i].mean(), lo["rain"][i].mean()
            warm = warm + 1 if tt >= THAW_C else 0
            if rr >= .5 or warm >= THAW_H:
                end, kind = i, "rain" if rr >= .5 else "thaw"
                break
            if series[i] >= .1 and i > b + 12:
                end, kind = i, "next storm"
                break
        pdays = {}
        for z in (700, 1000):
            pdays[str(z)] = {}
            for asp, (bw, bs, _) in sun.items():
                vals = []
                for i in range(len(pts)):
                    if z > TOP.get(pts[i][0], 1000):
                        continue
                    w_ = wx[z]
                    only = np.zeros(len(ts), "float32")
                    only[a:b] = w_["snow"][a:b, i]
                    sw_ = np.zeros(len(ts), "float32")
                    sw_[a:b] = w_["swe"][a:b, i]
                    beam = sun_warming(np.maximum(bw + (bs - bw) * pos, 0) * .6 * cloud[:, i])       # .6: open hardwood glade
                    vals.append(powder_days(w_["temp"][:, i], w_["rain"][:, i], only, w_["wind"][:, i], sw_, beam.astype("float64"), False))
                pdays[str(z)][asp] = round(float(np.mean(vals)), 1)
        d0, d1 = int((ts[a] - 3600 - ts[0]) // 86400), int((ts[b - 1] - ts[0] - 12 * 3600) // 86400) + 1     # 24 h analyses end at 12Z
        extra = {}
        if nohrsc is not None:
            extra["nohrsc_cm"] = {ar: round(float(np.nanmean(nohrsc[d0:d1 + 1, gr[area_ix[ar]], gc[area_ix[ar]]].astype(float).sum(0))), 1) for ar in AREAS}
        if snodas is not None:
            sd0, sd1 = snodas[max(d0 - 1, 0)], snodas[min(d1 + 1, len(snodas) - 1)]
            extra["snodas_depth_cm"] = {ar: [round(float(np.nanmean(x[gr[area_ix[ar]], gc[area_ix[ar]]].astype(float)))) for x in (sd0, sd1)] for ar in AREAS}
        found.append({"start": _iso(ts[a] - 3600), "end": _iso(ts[b - 1]), "hours": b - a, "snow_cm": tot, **extra,
                      "ratio": round(float(sn / sw * 10), 1) if sw > 0 else None, "temp_c_1000m": round(float((ridge["temp"][a:b] * wsn).sum() / max(wsn.sum(), 1e-9)), 1),
                      "temp_c_700m": round(float((lo["temp"][a:b] * lo["snow"][a:b]).sum() / max(lo["snow"][a:b].sum(), 1e-9)), 1),
                      "wind_during": {"from_deg": during[0] and round(during[0]), "from": during[0] and compass(during[0]), "steadiness": during[1] and round(during[1], 2),
                                      "mean_ms": round(float((ridge["wind"][a:b] * wsn).sum() / max(wsn.sum(), 1e-9)), 1)},
                      "wind_after_48h": {"from_deg": after[0] and round(after[0]), "from": after[0] and compass(after[0]), "mean_ms": round(float(u.mean()), 1), "max_ms": round(float(u.max()), 1),
                                         "drift_hours": round(float((q > 0).mean(1).sum()), 1), "equiv_hours_12ms": round(float((q / 12 ** 3).mean(1).sum()), 1)},
                      "ended_by": kind, "ended": end and _iso(ts[end]), "dry_hours_after": end and int(end - b + 1),
                      "powder_days": pdays})
    # season
    tab = np.load(OUT / f"tables_{winter}.npz")
    lv = list(tab["levels"])
    high = [lv.index(z) for z in (900, 1100)]
    rr, cc = np.clip(np.rint(r).astype(int), 0, tab["moved"].shape[1] - 1), np.clip(np.rint(c).astype(int), 0, tab["moved"].shape[2] - 1)
    mv = tab["plain"][high][:, rr, cc].sum((0, 1))
    tot_moved = tab["plain"][high][:, rr, cc].sum(-1).mean()
    sector = {compass(i * 45): round(float(100 * x / mv.sum()), 1) for i, x in enumerate(mv)}
    load_by = {compass(i * 45 + 180): v for i, v in enumerate(mv)}
    summary = {"storms": len(found), "season_snow_cm": {ar: {str(z): round(float(wx[z]["snow"][:, area_ix[ar]].sum(0).mean())) for z in BANDS if z <= TOP.get(ar, 1000)} for ar in AREAS},
               "season_rain_mm_700m": round(float(wx[700]["rain"].sum(0).mean())),
               "moved_by_wind_pct_900_1100m": round(float(100 * tot_moved / tab["tot_plain"][high][:, rr, cc].mean()), 1),
               "drift_from_pct": sector, "loaded_aspects": [k for k, _ in sorted(load_by.items(), key=lambda x: -x[1])][:3],
               "biggest": sorted(({"start": f["start"], "cm": max(t[str(hi[ar])] for ar, t in f["snow_cm"].items())} for f in found), key=lambda x: -x["cm"])[:5],
               "ended_by": {k: sum(f["ended_by"] == k for f in found) for k in ("rain", "thaw", "next storm")},
               "powder_days_season": {}}
    for z in (700, 900, 1100):
        sub = tab["days"][lv.index(z)][rr, cc]           # [point, sun_w, sun_s, exposed]
        summary["powder_days_season"][str(z)] = {asp: round(float(np.mean([np.interp(bw * .6, SUN_W, np.array([np.interp(bs * .6, SUN_S, sub[p, k, :, 0]) for k in range(len(SUN_W))]))
                                                                               for p in range(len(pts))])), 1) for asp, (bw, bs, _) in sun.items()}
        summary["powder_days_season"][str(z)]["open_windward"] = round(float(sub[:, 0, 0, 1].mean()), 1)
    out = {"winter": f"20{winter[:2]}-11-01/20{winter[2:]}-04-30", "storms": found, "summary": summary,
           "areas": {a: [list(p) for p in ps] for a, ps in AREAS.items()}, "units": {"snow": "cm", "wind": "m/s", "temp": "C", "time": "UTC ISO 8601", "powder_days": "days with >= 10 cm of soft new snow"},
           "sources": ["NOAA HRRR analyses and 1-6 h forecasts via the University of Utah hrrrzarr archive on AWS",
                       "snowfall corrected per area with NWS co-op and CoCoRaHS stations via ACIS", "NOHRSC National Snowfall Analysis v2 (nohrsc_cm, for comparison)",
                       "SNODAS snow depth before and after (NSIDC G02158; 1 km, so it smooths mountain tops)", "wind checked against Mount Washington Observatory and airport reports (Iowa Environmental Mesonet)",
                       "drift and powder rules: pipeline/powder_load.py (Li & Pomeroy 1997 threshold, Pomeroy & Gray transport)"],
           "check": json.loads((OUT / f"check_{winter}.json").read_text()) if (OUT / f"check_{winter}.json").exists() else None,
           "made": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())}
    (OUT / f"season_{winter}.json").write_text(json.dumps(out, indent=1))
    return out


# ------------------------------------------------------------ what collected the most
KNOWN = {"Tuckerman Ravine bowl": (44.2595, -71.2980), "Huntington Ravine gullies": (44.2715, -71.2920), "Mansfield east face below the Chin": (44.5435, -72.8115),
         "Smugglers' Notch gullies (east wall)": (44.5560, -72.7905), "Mansfield west slope (windward)": (44.5440, -72.8200), "Camels Hump summit (windward west)": (44.3195, -72.8880),
         "Great Gulf headwall": (44.2840, -71.3070), "Jay Peak east bowl": (44.9240, -72.5230), "Washington Alpine Garden": (44.2650, -71.2850)}


def stats() -> dict:
    import rasterio
    a = np.load(OUT / "sample_years.npy")
    ws = json.loads((OUT / "sample_years.json").read_text())["winters"]
    n = len(ws)
    rows, cols, load, days = a[:, 0], a[:, 1], a[:, 2:2 + n], a[:, 2 + n:2 + 2 * n]
    ok = np.isfinite(load).all(1) & np.isfinite(days).all(1)
    rows, cols, load, days = rows[ok], cols[ok], load[ok], days[ok]
    tr = L.grid()["transform"]
    x, y = tr.c + (cols + .5) * 10, tr.f - (rows + .5) * 10
    lon, lat = np.degrees(x / T.R), np.degrees(np.arctan(np.sinh(y / T.R)))
    v = T.sample(["dem", "aspect", "slope", "tpi_300", "canopy", "forest_type"], lat, lon)
    out = {"points": int(len(lat)), "winters": ws}
    # stability: how alike are the winters' patterns?
    cor = np.corrcoef(load.T)
    out["load_correlation_between_winters"] = {f"{ws[i]}-{ws[j]}": round(float(cor[i, j]), 3) for i in range(n) for j in range(i + 1, n)}
    out["days_correlation_between_winters"] = {f"{ws[i]}-{ws[j]}": round(float(np.corrcoef(days[:, i], days[:, j])[0, 1]), 3) for i in range(n) for j in range(i + 1, n)}
    top = load[:, 0] >= np.percentile(load[:, 0], 95)
    out["top5pct_last_winter_also_top10pct_every_winter"] = round(float((load[top] >= np.percentile(load, 90, axis=0)).all(1).mean()), 3)
    l0, d0 = load[:, 0], days[:, 0]
    asp = np.where(v["slope"] < 5, -1, v["aspect"])
    out["by_aspect"] = {}
    for k, c in {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}.items():
        m = (asp >= 0) & (abs((asp - c + 180) % 360 - 180) < 22.5)
        out["by_aspect"][k] = {"load_pct_mean": round(float(l0[m].mean()), 1), "load_pct_p90": round(float(np.percentile(l0[m], 90)), 1), "powder_days": round(float(d0[m].mean()), 1), "n": int(m.sum())}
    out["by_elevation"] = {}
    for lo_, hi_ in ((0, 300), (300, 500), (500, 700), (700, 900), (900, 1100), (1100, 1300), (1300, 2000)):
        m = (v["dem"] >= lo_) & (v["dem"] < hi_)
        if m.sum() > 50:
            out["by_elevation"][f"{lo_}-{hi_}"] = {"load_pct_mean": round(float(l0[m].mean()), 1), "load_pct_p90": round(float(np.percentile(l0[m], 90)), 1), "powder_days": round(float(d0[m].mean()), 1), "n": int(m.sum())}
    pos = np.select([v["tpi_300"] > 25, v["tpi_300"] < -25], ["ridge or upper slope", "hollow, gully or valley"], "mid slope")
    out["by_position"] = {k: {"load_pct_mean": round(float(l0[pos == k].mean()), 1), "load_pct_p90": round(float(np.percentile(l0[pos == k], 90)), 1), "powder_days": round(float(d0[pos == k].mean()), 1)} for k in np.unique(pos)}
    cover = np.where(v["forest_type"] == 3, "softwood", np.where(v["forest_type"] == 5, "open", np.where(np.isin(v["forest_type"], (1, 2)), "hardwood or mixed", "other")))
    out["by_cover"] = {k: {"load_pct_mean": round(float(l0[cover == k].mean()), 1), "powder_days": round(float(d0[cover == k].mean()), 1)} for k in np.unique(cover)}
    hi = (v["dem"] > 700)
    out["above_700m_top_load_aspects"] = {k: round(float(((l0 >= np.percentile(l0[hi], 90)) & hi & (asp >= 0) & (abs((asp - c + 180) % 360 - 180) < 22.5)).sum() / ((l0 >= np.percentile(l0[hi], 90)) & hi).sum() * 100), 1)
                                          for k, c in {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}.items()}
    with rasterio.open(L.GRID / "powder_load.tif") as d1, rasterio.open(L.GRID / "powder_days.tif") as d2, rasterio.open(L.GRID / "powder_load_mean.tif") as d3:
        out["known_places"] = {}
        for name, (la, lo_) in KNOWN.items():
            xx, yy = T.merc(lo_, la)
            r_, c_ = int((tr.f - yy) / 10), int((xx - tr.c) / 10)
            w = rasterio.windows.Window(c_ - 5, r_ - 5, 11, 11)
            p1, p2, p3 = d1.read(1, window=w).astype(float), d2.read(1, window=w).astype(float), d3.read(window=w).astype(float)
            p1[p1 == -32768] = np.nan
            p3[p3 == -32768] = np.nan
            p2[p2 == 255] = np.nan
            out["known_places"][name] = {"load_pct_max_within_50m": float(np.nanmax(p1)), "load_pct_here": float(p1[5, 5]), "powder_days": float(p2[5, 5]),
                                         "load_mean_winters": float(p3[0, 5, 5]), "load_lowest_winter": float(p3[1, 5, 5]),
                                         "percentile_in_region": round(float((l0 < p1[5, 5]).mean() * 100), 1)}
    (OUT / "stats.json").write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    if sys.argv[1] == "tables":
        for w_ in sys.argv[2:] or WINTERS:
            tables(w_)
    elif sys.argv[1] == "grid":
        grid()
    elif sys.argv[1] == "storms":
        for w_ in sys.argv[2:] or ["2526"]:
            o = storms(w_)
            print(json.dumps(o["summary"], indent=1))
    elif sys.argv[1] == "stats":
        print(json.dumps(stats(), indent=1))
