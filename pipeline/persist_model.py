#!/usr/bin/env python3
"""Where spring snow outlasts similar ground -> GEO_DIR/grid/snow_persist.tif, snow_persist_n.tif, GEO_DIR/powder/persist_patches.json.

  python pipeline/persist_s2.py                        first: the satellite scenes
  python pipeline/persist_model.py [melt] [fit] [patches] [check]        all four steps, or only those named
  python pipeline/persist_model.py --bbox -73.0,44.2,-72.6,44.65 --tag pilot       a small area; writes powder/persist/pilot_* only

melt     Per 20 m pixel and spring, the day the snow was gone. Each pixel is its own yardstick: snow index in late March (snow under the
         trees as far as it shows) against its index in late May (none). A pixel where the two look alike cannot be seen into.
fit      The melt-out day expected from height, slope, sun, aspect, trees and valley position: boosted trees, one model per spring,
         predicting only 10 km squares it was not fitted on. What is left over, less its ~12 km average (a warmer valley, a snowier
         range, a storm that missed), averaged over the springs, is the result.
patches  The strongest, most consistent patches of half a hectare or more, 8-38 degrees, outside ski areas.
check    Honest numbers: wind shelter, known drifts, spring against spring -> powder/persist/report.json
"""
import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from datetime import date

os.environ["GDAL_CACHEMAX"] = "200"
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import numpy as np
import rasterio
import rasterio.warp
from affine import Affine
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window
from scipy import ndimage, stats

from land_common import GEO, GRID, LAND, REGION, create, finish, grid, tiles

DIR = GEO / "powder/persist"
SCENES = DIR / "scenes"
YEARS = list(range(2018, 2027))
MIN_ELEV = 450
DAY0 = 60            # stored melt day = day of year - DAY0
GONE = .4            # snow index, on the pixel's own scale, under which the snow counts as gone
MIN_RANGE = .30      # NDSI between snow and no snow; less = trees hide the ground
WORKERS = 6
FEATURES = ("elev", "slope", "north", "east", "solar", "canopy", "height", "shade", "conifer", "forest", "valley")


# ------------------------------------------------------------------ melt-out day (pure functions)
def yardstick(x, day):
    """(bare, snowy) NDSI of every pixel from all its views. x [time, ...] with nan, day = day of year of each view."""
    late, early = x[day >= 135], x[day <= 96]
    with np.errstate(all="ignore"):
        bare = np.nanmedian(late, 0) if len(late) else np.full(x.shape[1:], np.nan)
        snowy = np.nanpercentile(early, 70, 0) if len(early) else np.full(x.shape[1:], np.nan)
    return np.minimum(bare, -.15), snowy      # where June still has snow, bare ground is taken as ordinary ground


def melt_day(f, day):
    """Day the snow went, and the length of the gap between views around it, from snow index f [time, ...] (1 snow, 0 bare, nan
    unseen) on ascending days. The step that fits all views best wins, so one late storm or one missed cloud does not move it.
    nan where snow was never seen, was still there in the last view, or the pixel was seen fewer than 3 times."""
    f = np.asarray(f, "f4")
    day = np.asarray(day, "f4")
    T = len(day)
    seen = np.isfinite(f)
    w = np.where(seen, np.clip((f - GONE) / GONE, -1, 1), 0)
    score = np.concatenate([np.zeros((1, *f.shape[1:]), "f4"), np.cumsum(w, 0)])      # score[k]: snow in the first k views, none after
    k = T - np.argmax(score[::-1], 0)                                                 # the last of equal bests
    idx = np.arange(T).reshape(-1, *[1] * (f.ndim - 1))
    before, after = seen & (idx < k), seen & (idx >= k)
    i0 = T - 1 - np.argmax(before[::-1], 0)
    i1 = np.argmax(after, 0)
    f0, f1 = (np.take_along_axis(f, i[None], 0)[0] for i in (i0, i1))
    d0, d1 = day[i0], day[i1]
    with np.errstate(all="ignore"):
        u = np.where((f0 > GONE) & (f1 < GONE), (np.minimum(f0, 1.2) - GONE) / (np.minimum(f0, 1.2) - np.maximum(f1, -.2)), .5)
    ok = before.any(0) & after.any(0) & (seen.sum(0) >= 3)
    return np.where(ok, d0 + u * (d1 - d0), np.nan), np.where(ok, d1 - d0, np.nan)


# ------------------------------------------------------------------ boosted trees in numpy
class Boost:
    """Gradient boosted regression trees on binned features (squared error, depth-wise, histogram splits)."""

    def __init__(self, trees=110, depth=6, rate=.12, leaf=200, bins=64, lam=20.0, seed=0, sample=.35):
        self.p = trees, depth, rate, leaf, bins, lam
        self.sample = sample
        self.rng = np.random.default_rng(seed)

    def bin(self, X):
        return np.stack([np.searchsorted(e, X[:, j]) for j, e in enumerate(self.edges)], 1).astype("u1")

    def fit(self, X, y, w=None):
        trees, depth, rate, leaf, bins, lam = self.p
        w = np.ones(len(y)) if w is None else np.asarray(w, float)
        self.edges = [np.unique(np.quantile(X[:, j], np.linspace(0, 1, bins + 1)[1:-1])) for j in range(X.shape[1])]
        B, F = self.bin(X), X.shape[1]
        self.base = float(np.average(y, weights=w))
        pred = np.full(len(y), self.base)
        self.trees = []
        self.gain = np.zeros(F)
        for _ in range(trees):
            use = np.flatnonzero(self.rng.random(len(y)) < self.sample)
            b, ww = B[use], w[use]
            g = (y[use] - pred[use]) * ww
            node = np.zeros(len(use), int)
            feat, cut = np.zeros(2 ** depth - 1, int), np.full(2 ** depth - 1, 255)
            for d in range(depth):
                first, n = 2 ** d - 1, 2 ** d
                best = np.zeros(n)
                for j in range(F):
                    at = node * bins + b[:, j]
                    G, H, C = (np.bincount(at, v, n * bins).reshape(n, bins).cumsum(1) for v in (g, ww, None))
                    gt, ht, ct = G[:, -1:], H[:, -1:], C[:, -1:]
                    s = G ** 2 / (H + lam) + (gt - G) ** 2 / (ht - H + lam) - gt ** 2 / (ht + lam)
                    s[(C < leaf) | (ct - C < leaf)] = 0
                    i = s.argmax(1)
                    v = s[np.arange(n), i]
                    up = v > best
                    self.gain[j] += (v - best)[up].sum()
                    best[up] = v[up]; feat[first:first + n][up] = j; cut[first:first + n][up] = i[up]
                node = node * 2 + (b[np.arange(len(b)), feat[first + node]] > cut[first + node])
            val = np.bincount(node, g, 2 ** depth) / (np.bincount(node, ww, 2 ** depth) + lam) * rate
            t = feat.astype("i8"), cut.astype("u1"), val.astype("f4")
            self.trees.append(t)
            pred += self._tree(B, t)
        return self

    def _tree(self, B, t):
        feat, cut, val = t
        node = np.zeros(len(B), "i8")
        row = np.arange(len(B))
        for d in range(self.p[1]):
            at = node + 2 ** d - 1
            node = node * 2 + (B[row, feat[at]] > cut[at])
        return val[node]

    def predict(self, X):
        out = np.full(len(X), self.base, "f4")
        for a in range(0, len(X), 65536):       # small pieces stay in the processor's cache
            B = self.bin(X[a:a + 65536])
            for t in self.trees:
                out[a:a + 65536] += self._tree(B, t)
        return out


def combine(res, gap, own=4.0):
    """Residuals of several springs [year, ...] -> (mean days later, years seen, share of them later). A spring with a long gap between
    views says less, so it weighs less, and so does one the model fitted badly (own: its error in days, one per year or for all);
    the mean is pulled towards 0 when few springs were seen."""
    own = np.asarray(own, "f4").reshape(-1, *[1] * (np.ndim(res) - 1))
    with np.errstate(all="ignore"):
        w = np.where(np.isfinite(res), 1 / (own ** 2 + gap ** 2 / 12), 0)
        n = np.isfinite(res).sum(0)
        mean = np.nansum(res * w, 0) / (w.sum(0) + .25 / np.median(own) ** 2)
        share = (np.where(np.isfinite(res), res, -1) > 0).sum(0) / n
    return np.where(n > 0, mean, np.nan), n, share


# ------------------------------------------------------------------ the 20 m grid (every second line of the 10 m one)
def half():
    g = grid()
    t = g["transform"]
    return g["crs"], Affine(20, 0, t.c, 0, -20, t.f), g["width"] // 2, g["height"] // 2


def read(name, r, c, h, w, resampling=Resampling.average, folder=GRID, band=1, pad=0):
    """A window of a 10 m layer at 20 m (r, c, h, w in 20 m pixels), nan = no data; pad adds pixels all round (nan outside)."""
    with rasterio.open(folder / f"{name}.tif") as d:
        r0, c0 = r - pad, c - pad
        H, W = h + 2 * pad, w + 2 * pad
        a0, b0 = max(0, r0), max(0, c0)
        a1, b1 = min(d.height // 2, r0 + H), min(d.width // 2, c0 + W)
        z = d.read(band, window=Window(b0 * 2, a0 * 2, (b1 - b0) * 2, (a1 - a0) * 2), out_shape=(a1 - a0, b1 - b0), resampling=resampling, masked=True)
        out = np.full((H, W), np.nan, "f4")
        out[a0 - r0:a1 - r0, b0 - c0:b1 - c0] = z.astype("f4").filled(np.nan)
    return out


def units(bbox):
    return [(r // 2, c // 2, h // 2, w // 2) for r, c, h, w in tiles(bbox)]


def new(path, dtype, nodata, count):
    crs, t, W, H = half()
    return rasterio.open(path, "w", driver="GTiff", crs=crs, transform=t, width=W, height=H, count=count, dtype=dtype, nodata=nodata, tiled=True,
                         blockxsize=512, blockysize=512, compress="deflate", bigtiff="if_safer", interleave="band", sparse_ok=True)


# ------------------------------------------------------------------ step 1
def melt_stack(x, keys, up):
    """x [view, 2 (NDSI, green as stored), rows, cols] on one grid, keys = the views' dates -> melt day - DAY0 and gap per spring
    (uint8, 0 = unknown), NDSI contrast snow - bare and snowy NDSI (x 100, 0 = low ground)."""
    doy = np.array([date.fromisoformat(k).timetuple().tm_yday for k in keys])
    yr = np.array([int(k[:4]) for k in keys])
    h, w = up.shape
    ndsi, green = x[:, 0] / np.float32(100) - 1, x[:, 1] / np.float32(200)
    ndsi[(x[:, 0] == 0) | ((green > .2) & (ndsi < .3))] = np.nan           # bright but not snow: cloud or haze that got through
    del green
    parts = [np.s_[:, a:a + 32] for a in range(0, h, 32)]
    bare, snowy = (np.concatenate(z) for z in zip(*(yardstick(ndsi[s], doy) for s in parts)))
    rng = snowy - bare
    rng[~np.isfinite(rng)] = 0
    melt, gap = np.zeros((len(YEARS), h, w), "u1"), np.zeros((len(YEARS), h, w), "u1")
    ok = up & (rng >= MIN_RANGE)
    for i, y in enumerate(YEARS):
        k = np.flatnonzero(yr == y)
        if len(k) < 3:
            continue
        k = k[np.argsort(doy[k], kind="stable")]
        f = (ndsi[k] - bare) / np.where(ok, rng, 1)
        m, g = melt_day(f, doy[k])
        keep = ok & np.isfinite(m)
        melt[i] = np.where(keep, np.clip(np.round(np.nan_to_num(m) - DAY0), 1, 255), 0)
        gap[i] = np.where(keep, np.clip(np.nan_to_num(g), 1, 255), 0)
    return melt, gap, np.stack([np.where(up, np.clip(np.round(rng * 100), 1, 254), 0), np.where(up, np.clip(np.round((np.nan_to_num(snowy) + 1) * 100), 1, 254), 0)]).astype("u1")


ROWS = 128


def melt_strip(job):
    """One strip of an S2 tile, on its own 20 m grid: no resampling of the views."""
    code, r0 = job
    with rasterio.open(DIR / f"high_{code}.tif") as d:
        up = d.read(1, window=Window(0, r0, d.width, min(ROWS, d.height - r0))) > 0
    cols = np.flatnonzero(up.any(0))
    if not len(cols):
        return job, None
    c0, c1 = cols[0], cols[-1] + 1
    up = up[:, c0:c1]
    views = {}
    for p in sorted(SCENES.glob(f"{code}_*.tif")):
        with rasterio.open(p) as d:
            a = d.read((1, d.count), window=Window(c0, r0, c1 - c0, up.shape[0]))
        a[:, ~up] = 0
        if not a[0].any():
            continue
        key = p.stem.split("_")[1]
        if key in views:
            fill = views[key][0] == 0
            views[key][:, fill] = a[:, fill]
        else:
            views[key] = a
    if len(views) < 20:
        return job, None
    keys = sorted(views)
    x = np.stack([views.pop(k) for k in keys])
    return job, (c0, *melt_stack(x, keys, up))


def melt(bbox, tag):
    """Each S2 tile on its own grid (melt_<tile>.tif), then all of them onto the 20 m map grid, where tiles overlap the one that saw
    more springs."""
    from pyproj import Transformer
    codes = []
    for p in sorted(DIR.glob("high_*.tif")):
        with rasterio.open(p) as d:
            b = rasterio.warp.transform_bounds(d.crs, 4326, *d.bounds)
        if b[0] < bbox[2] and b[2] > bbox[0] and b[1] < bbox[3] and b[3] > bbox[1]:
            codes.append(p.stem[5:])
    for code in codes:
        out = DIR / f"melt_{code}.tif"
        if out.exists():
            continue
        with rasterio.open(DIR / f"high_{code}.tif") as d:
            prof = dict(driver="GTiff", crs=d.crs, transform=d.transform, width=d.width, height=d.height, dtype="uint8", nodata=0, tiled=True,
                        blockxsize=256, blockysize=256, compress="deflate", interleave="band")
            H = d.height
        dst = rasterio.open(out.with_suffix(".part"), "w", count=2 * len(YEARS) + 2, **prof)
        with ProcessPoolExecutor(WORKERS) as ex:
            for (c, r0), a in ex.map(melt_strip, [(code, r) for r in range(0, H, ROWS)]):
                if a is None:
                    continue
                c0, m, g, rg = a
                dst.write(np.concatenate([m, g, rg]), window=Window(c0, r0, m.shape[2], m.shape[1]))
        dst.update_tags(bands=f"1-{len(YEARS)} melt day - {DAY0} for {YEARS[0]}-{YEARS[-1]}; next {len(YEARS)} the gap in days between views around it; then NDSI contrast and snowy NDSI x 100")
        dst.close()
        out.with_suffix(".part").replace(out)
        print("melt", code, flush=True)
    outs = new(DIR / f"{tag}melt.part", "uint8", 0, len(YEARS)), new(DIR / f"{tag}gap.part", "uint8", 0, len(YEARS)), new(DIR / f"{tag}range.part", "uint8", 0, 2)
    crs, t0, W, H = half()
    srcs = [rasterio.open(DIR / f"melt_{c}.tif") for c in codes]
    for r, c, h, w in units(bbox):
        t = t0 * Affine.translation(c, r)
        best = None
        for s in srcs:
            with WarpedVRT(s, crs=crs, transform=t, width=w, height=h, resampling=Resampling.nearest) as v:
                a = v.read()
            if not a.any():
                continue
            if best is None:
                best = a
                continue
            score = lambda z: (z[:len(YEARS)] > 0).sum(0) * 1000 + z[-2]
            take = score(a) > score(best)
            best[:, take] = a[:, take]
        if best is None:
            continue
        win = Window(c, r, w, h)
        n = len(YEARS)
        outs[0].write(best[:n], window=win); outs[1].write(best[n:2 * n], window=win); outs[2].write(best[2 * n:], window=win)
    for d, name in zip(outs, ("melt", "gap", "range")):
        d.close()
        (DIR / f"{tag}{name}.part").replace(DIR / f"{tag}{name}.tif")


# ------------------------------------------------------------------ step 2
def tree_shade(height, px):
    """Steepest angle (degrees) from a pixel's treetops up to the treetops south of it, 1-4 pixels away: a forest edge shades a clearing."""
    z = np.nan_to_num(height)
    best = np.zeros_like(z)
    for dy, dx in ((1, 0), (2, 0), (3, 0), (4, 0), (1, 1), (2, 2), (3, 3), (1, -1), (2, -2), (3, -3)):
        s = np.zeros_like(z)                       # rows grow to the south
        H, W = z.shape
        s[:H - dy, max(0, -dx):W - max(0, dx)] = z[dy:, max(0, dx):W - max(0, -dx)]
        best = np.maximum(best, np.degrees(np.arctan2(s - z, px * np.hypot(dy, dx))))
    return best


def ground(u):
    """Feature table [pixel, FEATURES], and the mask of pixels where a late melt would mean snow rather than mischief."""
    r, c, h, w = u
    crs, t, W, H = half()
    y = t.f - 20 * (r + np.arange(h) + .5)
    x = t.c + 20 * (c + np.arange(w) + .5)
    lat = np.degrees(np.arctan(np.sinh(y / 6378137.0)))[:, None] + np.zeros((1, w))
    px = 20 * np.cos(np.radians(lat.mean()))
    near = Resampling.nearest
    dem = read("dem", *u, pad=200)
    inner = np.s_[200:-200, 200:-200]
    fin = np.isfinite(dem)
    z0 = np.nan_to_num(dem)
    wide = ndimage.uniform_filter(z0, 301) / np.maximum(ndimage.uniform_filter(fin.astype("f4"), 301), .01)   # 4 km: valley floor or ridge, not gullies
    slope, asp = read("slope", *u), np.radians(read("aspect", *u, near))
    tall = read("canopy_height", *u, pad=4)
    s2 = read("s2", *u, folder=LAND) / 100 - 1
    ft = np.nan_to_num(read("forest_type", *u, near))
    F = {"elev": dem[inner], "slope": slope, "north": np.sin(np.radians(slope)) * np.cos(asp), "east": np.sin(np.radians(slope)) * np.sin(asp),
         "solar": read("solar_spring", *u), "canopy": read("canopy", *u), "height": tall[4:-4, 4:-4], "shade": tree_shade(tall, px)[4:-4, 4:-4],
         "conifer": s2, "forest": ft, "valley": (dem - wide)[inner]}
    X = np.stack([np.nan_to_num(F[k], nan=-1).astype("f4") for k in FEATURES], -1)
    with rasterio.open(GRID / "land_flags.tif") as d:
        fl = d.read(1, window=Window(c * 2, r * 2, w * 2, h * 2))
    fl = np.bitwise_or.reduce(fl.reshape(h, 2, w, 2), axis=(1, 3))
    piste = ndimage.binary_dilation(fl & 2 > 0, iterations=2) | (fl & 1 > 0)
    loss = np.nan_to_num(read("loss_year", *u, Resampling.nearest))
    cut = ndimage.binary_dilation(loss >= 2014, iterations=1)
    road = np.nan_to_num(read("road_distance", *u, Resampling.nearest), nan=9999) < 35
    field = (ft == 5) & (dem[inner] < 750) & (slope < 15)
    ok = (dem[inner] >= MIN_ELEV) & np.isfinite(slope) & ~piste & ~cut & ~road & ~field & ~np.isin(ft, (6, 7, 8)) & (fl & 16 == 0)
    return X, ok


def fold(u, shape):
    """Which of 5 groups of squares of about 7 km a unit's pixels belong to."""
    r, c = u[0] + np.arange(shape[0])[:, None], u[1] + np.arange(shape[1])[None]
    a, b = r // 512, c // 512
    return (a * 7 + b * 3 + (a * b) % 5) % 5


def table(u, tag="", every=1):
    """Pixels of one unit that were seen: features, melt day per year (nan), gap, fold, position."""
    win = Window(u[1], u[0], u[3], u[2])
    with rasterio.open(DIR / f"{tag}melt.tif") as d:
        m = d.read(window=win)
    if not m.any():
        return None
    with rasterio.open(DIR / f"{tag}gap.tif") as d:
        g = d.read(window=win)
    X, ok = ground(u)
    at = np.flatnonzero((m > 0).any(0))
    if every > 1:
        at = at[ok.ravel()[at]]
        at = at[np.random.default_rng(u[0] * 100003 + u[1]).random(len(at)) < 1 / every]
    if not len(at):
        return None
    m, g = m.reshape(len(m), -1)[:, at].astype("f4"), g.reshape(len(g), -1)[:, at].astype("f4")
    m[m == 0] = np.nan
    m[g > 30] = np.nan
    return X.reshape(-1, X.shape[-1])[at], m + DAY0, g, fold(u, X.shape[:2]).ravel()[at], at, ok.ravel()[at]


def _fit(job):
    i, k, tag = job
    d = np.load(DIR / f"{tag}train.npz")
    X, y, g, f = d["X"], d["m"][i], d["g"][i], d["f"]
    tr = np.isfinite(y) & (f != k)
    te = np.isfinite(y) & (f == k)
    if tr.sum() < 5000:
        return i, k, None, None
    b = Boost(seed=k).fit(X[tr], y[tr], 1 / (1 + g[tr] ** 2 / 12 / 16))
    e = y[te] - b.predict(X[te])
    return i, k, b, (int(te.sum()), float(np.sum(e ** 2)), float(np.sum((y[te] - np.average(y[tr])) ** 2)), b.gain / b.gain.sum())


_models = None


def _load(tag):
    global _models
    import pickle
    _models = pickle.loads((DIR / f"{tag}models.pkl").read_bytes())


def _apply(job):
    u, tag = job
    t = table(u, tag)
    if t is None:
        return u, None
    X, m, g, f, at, ok = t
    res = np.full_like(m, np.nan)
    for i in range(len(YEARS)):
        for k in range(5):
            s = np.isfinite(m[i]) & (f == k)
            if s.any() and _models.get((i, k)):
                res[i, s] = m[i, s] - _models[i, k].predict(X[s])
    n = u[2] * u[3]
    full = np.full((len(YEARS), n), np.nan, "f4"); full[:, at] = res
    gaps = np.full((len(YEARS), n), np.nan, "f4"); gaps[:, at] = g
    mask = np.zeros(n, bool); mask[at] = ok
    return u, (full.reshape(-1, *u[2:]), gaps.reshape(-1, *u[2:]), mask.reshape(u[2:]))


def fit(bbox, tag):
    import pickle
    us = units(bbox)
    with ProcessPoolExecutor(WORKERS) as ex:
        rows = [t for t in ex.map(table, us, [tag] * len(us), [4 if tag else 12] * len(us)) if t]
    X, f = np.concatenate([t[0] for t in rows]), np.concatenate([t[3] for t in rows])
    m, g = np.concatenate([t[1] for t in rows], 1), np.concatenate([t[2] for t in rows], 1)
    keep = np.sort(np.random.default_rng(1).permutation(len(X))[:900_000])
    np.savez(DIR / f"{tag}train.npz", X=X[keep], m=m[:, keep], g=g[:, keep], f=f[keep])
    print("training pixels", len(keep), "of", len(X), flush=True)
    with ProcessPoolExecutor(WORKERS) as ex:
        done = list(ex.map(_fit, [(i, k, tag) for i in range(len(YEARS)) for k in range(5)]))
    models = {(i, k): b for i, k, b, _ in done if b}
    (DIR / f"{tag}models.pkl").write_bytes(pickle.dumps(models))
    cv = {}
    for i, y in enumerate(YEARS):
        s = [q for a, _, _, q in done if a == i and q]
        if s:
            n, sse, sst = (sum(q[j] for q in s) for j in range(3))
            cv[y] = {"pixels": n, "rmse_days": round((sse / n) ** .5, 2), "r2": round(1 - sse / sst, 3), "importance": {a: round(float(v), 3) for a, v in zip(FEATURES, np.mean([q[3] for q in s], 0))}}
            print(y, cv[y], flush=True)
    (DIR / f"{tag}cv.json").write_text(json.dumps(cv, indent=1))
    small = new(DIR / f"{tag}resid.part", "int8", -128, len(YEARS))
    with ProcessPoolExecutor(WORKERS, initializer=_load, initargs=(tag,)) as ex:
        for u, a in ex.map(_apply, [(u, tag) for u in us]):
            if a is not None:
                res, gap, ok = a
                r, c, h, w = u
                small.write(np.where(np.isfinite(res) & ok, np.clip(np.round(np.nan_to_num(res)), -127, 127), -128).astype("i1"), window=Window(c, r, w, h))
    small.close()
    (DIR / f"{tag}resid.part").replace(DIR / f"{tag}resid.tif")
    persist(bbox, tag)


def persist(bbox, tag):
    """resid.tif -> snow_persist.tif and snow_persist_n.tif (rerun alone to try another SIGMA_M)."""
    us = units(bbox)
    cv = {int(k): v for k, v in json.loads((DIR / f"{tag}cv.json").read_text()).items()}
    own = [cv.get(y, {}).get("rmse_days", 15) for y in YEARS]
    field = regional(us, tag)
    days, years = (create(n, dt, nd, k, folder=DIR if tag else GRID, interleave="band") for n, dt, nd, k in ((f"{tag}snow_persist", "int8", -128, 1), (f"{tag}snow_persist_n", "uint8", 255, 3)))
    rs, gs, ss = (rasterio.open(DIR / f"{tag}{n}.tif") for n in ("resid", "gap", "range"))
    for u in us:
        r, c, h, w = u
        win, win2 = Window(c, r, w, h), Window(c * 2, r * 2, w * 2, h * 2)
        see = ss.read(1, window=win)
        if not see.any():
            continue
        raw = rs.read(window=win).astype("f4")
        ok = (raw != -128).any(0)
        res = np.where(raw == -128, np.nan, raw - field(u))
        gap = gs.read(window=win).astype("f4")
        mean, n, share = combine(res, gap, own)
        good = ok & (n >= 3)
        big = lambda z: np.repeat(np.repeat(z, 2, 0), 2, 1)
        days.write(big(np.where(good, np.clip(np.round(np.nan_to_num(mean)), -127, 127), -128).astype("i1")), 1, window=win2)
        years.write(big(np.where(ok, n, np.where(see == 0, 255, 0)).astype("u1")), 1, window=win2)
        years.write(big(np.where(good, np.round(np.nan_to_num(share) * 100), 255).astype("u1")), 2, window=win2)
        years.write(big(np.where(see == 0, 255, see).astype("u1")), 3, window=win2)
    src = "Copernicus Sentinel-2 L2A (Earth Search on AWS)"
    finish(days, "average", source=src, vintage="springs 2018-2026", units="days the snow lasts longer (+) or shorter (-) than on ground of the same height, slope, sun and trees",
           masked="ski areas, pistes, roads, fields, cuts since 2014, water, below 450 m, and evergreens too thick to see into")
    finish(years, "nearest", source=src, vintage="springs 2018-2026", bands="1 springs seen (0 = cannot tell); 2 % of them later than expected; 3 NDSI contrast snow - bare x 100 (under 30 = cannot see the ground)")


CELL, SIGMA_M = 16, 12000    # the regional field: 320 m cells, smoothed over about 12 km of ground


def smooth_field(tot, cnt, sigma):
    """Weighted Gaussian mean of cell sums; where there is little data nearby, a four times wider one takes over."""
    if not cnt.any():
        return np.zeros_like(tot)
    g = lambda z, s: ndimage.gaussian_filter(z, s, mode="nearest")
    with np.errstate(all="ignore"):
        w1, w2 = g(cnt, sigma), g(cnt, 4 * sigma)
        f1, f2 = g(tot, sigma) / w1, g(tot, 4 * sigma) / w2
        f2 = np.where(w2 > 1e-6, f2, tot.sum() / cnt.sum())
        a = w1 / (w1 + .1 * cnt.max())
    return np.where(w1 > 1e-6, a * f1 + (1 - a) * f2, f2)


def regional(us, tag):
    """What a whole hillside or range does in a spring (warmer valley, a snowier range, a storm that missed): the residual smoothed
    over ~12 km, per spring. Taken off so a patch is compared with its own neighbourhood, and the model needs no map position."""
    crs, t, W, H = half()
    Hc, Wc = -(-H // CELL), -(-W // CELL)
    tot, cnt = np.zeros((len(YEARS), Hc, Wc), "f4"), np.zeros((len(YEARS), Hc, Wc), "f4")
    with rasterio.open(DIR / f"{tag}resid.tif") as d:
        for r, c, h, w in us:
            a = d.read(window=Window(c, r, w, h)).astype("f4")
            v = a != -128
            hh, ww = -(-h // CELL) * CELL, -(-w // CELL) * CELL
            pa, pv = np.zeros((len(YEARS), hh, ww), "f4"), np.zeros((len(YEARS), hh, ww), "f4")
            pa[:, :h, :w], pv[:, :h, :w] = np.where(v, a, 0), v
            sl = np.s_[:, r // CELL:r // CELL + hh // CELL, c // CELL:c // CELL + ww // CELL]
            tot[sl] += pa.reshape(len(YEARS), hh // CELL, CELL, ww // CELL, CELL).sum((2, 4))
            cnt[sl] += pv.reshape(len(YEARS), hh // CELL, CELL, ww // CELL, CELL).sum((2, 4))
    lat = np.radians(44.4)
    sigma = SIGMA_M / np.cos(lat) / 20 / CELL
    F = np.stack([smooth_field(tot[i], cnt[i], sigma) for i in range(len(YEARS))])
    np.save(DIR / f"{tag}field.npy", F.astype("f2"))

    def at(u):
        r, c, h, w = u
        rr = (r + np.arange(h) + .5) / CELL - .5
        cc = (c + np.arange(w) + .5) / CELL - .5
        R, C = np.meshgrid(rr, cc, indexing="ij")
        return np.stack([ndimage.map_coordinates(F[i], [R, C], order=1, mode="nearest") for i in range(len(YEARS))])
    return at


# ------------------------------------------------------------------ steps 3 and 4 share this
def everything(bbox, tag, names):
    """Whole layers at 20 m over bbox: {name: array}, and the row and column of the corner."""
    us = units(bbox)
    r0, c0 = min(u[0] for u in us), min(u[1] for u in us)
    h, w = max(u[0] + u[2] for u in us) - r0, max(u[1] + u[3] for u in us) - c0
    out = {}
    for n in names:
        rs = Resampling.nearest if n in ("aspect", "forest_type", "access", "land_flags") else Resampling.average
        out[n] = read(n, r0, c0, h, w, rs)
    with rasterio.open((DIR / f"{tag}snow_persist.tif") if tag else GRID / "snow_persist.tif") as d:
        a = d.read(1, window=Window(c0 * 2, r0 * 2, w * 2, h * 2))[::2, ::2].astype("f4")
    a[a == -128] = np.nan
    with rasterio.open((DIR / f"{tag}snow_persist_n.tif") if tag else GRID / "snow_persist_n.tif") as d:
        b = d.read(window=Window(c0 * 2, r0 * 2, w * 2, h * 2))[:, ::2, ::2]
    out.update(days=a, years=b[0], share=b[1], see=b[2])
    return out, r0, c0


def patches(bbox, tag, keep=300):
    L, r0, c0 = everything(bbox, tag, ("slope", "aspect", "dem", "forest_type", "access", "canopy", "sx_270", "sx_315"))
    crs, t, W, H = half()
    with rasterio.open(GRID / "land_flags.tif") as f:      # how far to the nearest ski area: snowmaking and grooming spill over edges
        fl = f.read(1, window=Window(c0 * 2, r0 * 2, L["dem"].shape[1] * 2, L["dem"].shape[0] * 2))[::2, ::2]
    to_ski = ndimage.distance_transform_edt((fl & 3) == 0) * 20 * np.cos(np.radians(44.4))
    d = L["days"]
    ok = np.isfinite(d)
    # average over 3 x 3 pixels that could be seen; a patch must hold together in space, year after year
    tot = ndimage.uniform_filter(np.nan_to_num(d), 3); cnt = ndimage.uniform_filter(ok.astype("f4"), 3)
    sh = ndimage.uniform_filter(np.where(ok, L["share"], 0).astype("f4"), 3)
    with np.errstate(all="ignore"):
        smooth, share = tot / cnt, sh / cnt
    base = ok & (cnt > .5) & (L["slope"] >= 8) & (L["slope"] <= 38) & (L["years"] >= 5) & (share >= 70)
    with rasterio.open(DIR / f"{tag}resid.tif") as f:
        resid = f.read(window=Window(c0, r0, d.shape[1], d.shape[0]))
    found, taken = [], np.zeros(d.shape, bool)
    for cut in (20, 16, 13, 10, 8, 6, 5):            # the strongest cores first, so one big weak area doesn't swallow them
        lab, n = ndimage.label(base & (smooth >= cut) & ~taken)
        for i, box in enumerate(ndimage.find_objects(lab), 1):
            m = lab[box] == i
            lat = np.degrees(np.arctan(np.sinh((t.f - 20 * (r0 + (box[0].start + box[0].stop) / 2)) / 6378137.0)))
            px = 400 * np.cos(np.radians(lat)) ** 2
            if m.sum() * px < 5000:
                continue
            if taken[max(0, box[0].start - 3):box[0].stop + 3, max(0, box[1].start - 3):box[1].stop + 3].any() and \
                    (ndimage.binary_dilation(np.pad(m, 3), iterations=3) & taken_at(taken, box, 3)).any():
                continue                               # the skirt of a patch already listed
            taken[box] |= m
            v = {k: L[k][box][m] for k in ("slope", "aspect", "dem", "forest_type", "access", "canopy", "sx_270", "sx_315", "days")}
            yr = resid[(slice(None), *box)][:, m].astype("f4"); yr[yr == -128] = np.nan
            enough = np.isfinite(yr).mean(1) > .4
            with np.errstate(all="ignore"):
                med = np.nanmedian(yr[enough], 1) if enough.any() else np.array([])
            if len(med) < 5 or (med > 0).mean() < .7:
                continue
            rr, cc = np.nonzero(m)
            j = np.argmin((rr - rr.mean()) ** 2 + (cc - cc.mean()) ** 2)      # a pixel of the patch, near its middle
            row, col = box[0].start + rr[j] + r0 + .5, box[1].start + cc[j] + c0 + .5
            x, y = t * (col, row)
            a = np.radians(v["aspect"][v["aspect"] >= 0])
            asp = float(np.degrees(np.arctan2(np.sin(a).mean(), np.cos(a).mean())) % 360) if len(a) else None
            nr = lambda q: None if np.isnan(q).all() else round(float(np.nanmean(q)), 1)
            mode = lambda q: int(np.bincount(np.nan_to_num(q).astype(int)).argmax())
            se = float(np.std(med, ddof=1) / len(med) ** .5)
            found.append({"lat": round(float(np.degrees(np.arctan(np.sinh(y / 6378137.0)))), 5), "lon": round(float(np.degrees(x / 6378137.0)), 5),
                          "hectares": round(float(m.sum() * px / 1e4), 2), "days_later": round(float(v["days"].mean()), 1), "days_se": round(se, 1),
                          "years_seen": len(med), "years_consistent": int((med > 0).sum()), "slope": round(float(np.nanmean(v["slope"])), 1),
                          "aspect": None if asp is None else round(asp), "elev_m": round(float(v["dem"].mean())), "forest": mode(v["forest_type"]),
                          "canopy_pct": None if np.isnan(v["canopy"]).all() else round(float(np.nanmean(v["canopy"]))), "access": mode(v["access"]),
                          "shelter_w": nr(v["sx_270"]), "shelter_nw": nr(v["sx_315"]),
                          "ski_area_m": round(float(to_ski[box][m].min()), -1)})
    for p in found:      # the lowest the effect could plausibly be, with a nod to size
        p["score"] = round((p["days_later"] - p["days_se"]) * p["years_consistent"] / p["years_seen"] * min(1.5, p["hectares"] ** .15), 2)
    found.sort(key=lambda p: -p["score"])
    out = DIR / f"{tag}patches.json" if tag else GEO / "powder/persist_patches.json"
    out.write_text(json.dumps(found[:keep], indent=0))
    print("patches", len(found), "kept", len(found[:keep]))


def taken_at(taken, box, pad):
    H, W = taken.shape
    out = np.zeros((box[0].stop - box[0].start + 2 * pad, box[1].stop - box[1].start + 2 * pad), bool)
    a, b = box[0].start - pad, box[1].start - pad
    s = taken[max(0, a):box[0].stop + pad, max(0, b):box[1].stop + pad]
    out[max(0, -a):max(0, -a) + s.shape[0], max(0, -b):max(0, -b) + s.shape[1]] = s
    return out


PLACES = {  # famous drifts, west, south, east, north; and ground that should be ordinary or scoured
    "Tuckerman Ravine headwall and bowl": (-71.304, 44.257, -71.293, 44.264), "Huntington Ravine": (-71.297, 44.272, -71.285, 44.279),
    "Great Gulf headwall": (-71.318, 44.274, -71.304, 44.284), "King Ravine": (-71.294, 44.322, -71.284, 44.334),
    "Oakes Gulf head": (-71.317, 44.250, -71.303, 44.258), "Mansfield, below the ridge on the east": (-72.815, 44.530, -72.806, 44.556),
    "Alpine Garden and Bigelow Lawn (windswept)": (-71.300, 44.264, -71.291, 44.272)}


def spear(a, b, cap=200_000):
    s = np.flatnonzero(np.isfinite(a) & np.isfinite(b))
    if len(s) > cap:
        s = np.random.default_rng(0).choice(s, cap, replace=False)
    return (round(float(stats.spearmanr(a[s], b[s]).statistic), 3), len(s)) if len(s) > 200 else (None, len(s))


STEP = 2


def check(bbox, tag):
    L, r0, c0 = everything(bbox, tag, ("slope", "aspect", "dem", "forest_type", "canopy", "solar_spring", "tpi", "tpi_300", "curv_plan", "curv_prof", *(f"sx_{k:03d}" for k in range(0, 360, 45))))
    # every other pixel: all of southern Vermont at full size went past 61 GB (killed 28 Dec); a report needs no more
    full_h, full_w = L["dem"].shape
    L = {k: np.ascontiguousarray(v[..., ::STEP, ::STEP]) for k, v in L.items()}
    d, ft = L["days"].ravel(), np.nan_to_num(L["forest_type"]).ravel()
    with rasterio.open(DIR / f"{tag}resid.tif") as f:
        R = f.read(window=Window(c0, r0, full_w, full_h))[:, ::STEP, ::STEP].astype("f4").reshape(len(YEARS), -1)
    R[R == -128] = np.nan
    with rasterio.open(DIR / f"{tag}melt.tif") as f:
        M = f.read(window=Window(c0, r0, full_w, full_h))[:, ::STEP, ::STEP].astype("f4").reshape(len(YEARS), -1)
    M[M == 0] = np.nan
    ok = np.isfinite(d)
    up = L["dem"].ravel() >= MIN_ELEV
    groups = {"all": ok, "hardwood": ok & (ft == 1), "mixed": ok & (ft == 2), "softwood": ok & (ft == 3), "young": ok & (ft == 4), "open": ok & (ft == 5), "above 1000 m": ok & (L["dem"].ravel() > 1000),
              "steeper than 15": ok & (L["slope"].ravel() > 15)}
    rep = {"cv": json.loads((DIR / f"{tag}cv.json").read_text()), "every_nth_pixel": STEP}
    rep["coverage"] = {k: {"pixels": int((up & (ft == i)).sum()), "can_tell": round(float((ok & (ft == i)).sum() / max(1, (up & (ft == i)).sum())), 3)} for i, k in ((1, "hardwood"), (2, "mixed"), (3, "softwood"), (4, "young"), (5, "open"))}
    rep["spread_days"] = {k: round(float(np.std(d[g])), 2) for k, g in groups.items() if g.sum() > 200}
    rep["spearman"] = {k: {n: spear(np.where(g, d, np.nan), L[n].ravel())[0] for n in ("sx_270", "sx_315", "sx_225", "sx_000", "sx_045", "sx_090", "sx_135", "sx_180", "tpi", "tpi_300", "curv_plan", "curv_prof", "solar_spring", "dem", "canopy")} for k, g in groups.items()}
    yy = {}
    for k in ("all", "hardwood", "softwood", "open"):
        g = np.flatnonzero(groups[k])
        g = np.random.default_rng(2).choice(g, min(len(g), 400_000), replace=False)
        c = [spear(R[i][g], R[j][g])[0] for i in range(len(YEARS)) for j in range(i)]
        c = [v for v in c if v is not None]
        odd, even = np.nanmean(R[::2][:, g], 0), np.nanmean(R[1::2][:, g], 0)
        yy[k] = {"mean_between_two_springs": round(float(np.mean(c)), 3) if c else None, "min": min(c, default=None), "max": max(c, default=None), "odd_against_even_springs": spear(odd, even)[0]}
    rep["between_years"] = yy
    # does the regression take out shade, height and cold valleys? raw melt-out anomaly against what is left
    raw = np.nanmean(M - np.nanmean(np.where(ok, M, np.nan), 1)[:, None], 0)
    rep["removed"] = {n: {"before": spear(np.where(ok, raw, np.nan), L[n].ravel())[0], "after": spear(d, L[n].ravel())[0]} for n in ("dem", "solar_spring", "slope", "canopy")}
    a = L["aspect"].ravel(); st = ok & (L["slope"].ravel() > 12) & (a >= 0)
    rep["by_aspect"] = {nm: {"before": round(float(np.mean(raw[s])), 1), "after": round(float(np.mean(d[s])), 2)} for i, nm in enumerate("N NE E SE S SW W NW".split()) for s in [st & (((a + 22.5) // 45) % 8 == i)] if s.sum() > 100}
    for nm in ("sx_270", "sx_315"):
        s = L[nm].ravel(); e = [-90, -10, -5, 0, 5, 10, 15, 20, 30, 90]
        rep[f"days_by_{nm}"] = {f"{lo}..{hi}": [round(float(np.mean(d[q])), 2), int(q.sum())] for lo, hi in zip(e, e[1:]) for q in [ok & (s >= lo) & (s < hi)] if q.sum() > 100}
    crs, t, W, H = half()
    from pyproj import Transformer
    tf = Transformer.from_crs(4326, 3857, always_xy=True)
    place = {}
    D = L["days"]
    for nm, (w, s, e, n) in PLACES.items():
        x0, y0 = tf.transform(w, s); x1, y1 = tf.transform(e, n)
        (ca, ra), (cb, rb) = ~t * (x0, y1), ~t * (x1, y0)
        sl = np.s_[(int(ra) - r0) // STEP:(int(rb) - r0) // STEP, (int(ca) - c0) // STEP:(int(cb) - c0) // STEP]
        if int(ra) < r0 or int(ca) < c0 or int(rb) - r0 > full_h or int(cb) - c0 > full_w:
            continue
        v = D[sl]; q = v[np.isfinite(v)]
        if len(q):
            place[nm] = {"pixels": v.size, "can_tell": round(len(q) / v.size, 2), "mean": round(float(q.mean()), 1), "median": round(float(np.median(q)), 1), "p90": round(float(np.percentile(q, 90)), 1),
                         "share_over_5_days": round(float((q > 5).mean()), 2), "rank_of_mean_pct": round(float((d[ok] < q.mean()).mean() * 100), 1)}
    rep["places"] = place
    (DIR / f"{tag}report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: v for k, v in rep.items() if k != "cv"}, indent=1))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("steps", nargs="*", default=[])
    p.add_argument("--bbox", default=",".join(map(str, REGION)))
    p.add_argument("--tag", default="")
    a = p.parse_args()
    bbox, tag = tuple(map(float, a.bbox.split(","))), a.tag + "_" if a.tag else ""
    for s in a.steps or ("melt", "fit", "patches", "check"):
        print("==", s, flush=True)
        {"melt": melt, "fit": fit, "persist": persist, "patches": patches, "check": check}[s](bbox, tag)


if __name__ == "__main__":
    main()
