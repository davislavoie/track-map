"""Combine lidar, satellite and land cover -> grid/{canopy,canopy_height,forest_type,openness,openness_src,loss_year}.tif, then validate.

Openness (0-1) answers: with no leaves on and snow on the ground, how much room is there between the trees?

VERMONT, from the 2023 leaf-off lidar (openness_src = 1)
    openness = (1 - B) * (1 - 0.6 * max(0, S - 0.15) / 0.85), averaged over 3 x 3 cells (about 21 m across)
    B = share of the cell where even the LAST laser return stays more than 0.5 m above the ground (needles, dense stems, blowdown)
    S = share of the cell where the first return is 0.5-5 m up (saplings, brush, regrowth)
    Bare hardwoods let nearly every pulse through; spruce-fir and thickets do not.
NEW HAMPSHIRE, NEW YORK (openness_src = 2): no comparable free product, so the Vermont result is predicted from things that cover
    everything: late-winter Sentinel-2 (NDVI, snow index, red brightness), Meta canopy height, tree cover. Quadratic least squares
    fitted on Vermont cells, tested on Vermont tiles that were left out of the fit. The same goes for the conifer share of the canopy.

How far to trust it (land/validation.json has the numbers): it separates skiable hardwoods from spruce-fir and thickets very well. It does
NOT find glades that someone thinned: in Vermont ski areas, cells on mapped glades beat other woods at the same elevation only 59 % of the
time, and a classifier on every band we have reached 64 % on ski areas it had not seen. In NH/NY the estimate is squeezed towards the middle
(hardwoods mostly 0.5-0.65), so compare it within a state, or use a lower threshold there.

What it cannot see: thin whips and hobblebush under 0.5 m, deadfall under the snow, ledges, and whether anyone thinned the place.

  python land_openness.py            build, then validate         python land_openness.py validate     only the report
"""
import json
import pickle
import sys

import numpy as np
import rasterio
from rasterio.windows import Window
from scipy.ndimage import uniform_filter

from land_common import GRID, LAND, create, finish, grid, tiles

COEF = LAND / "openness_model.json"


class Stack:
    """Windows of the input rasters as float32 with NaN for missing."""
    def __init__(self):
        o = lambda n, d=LAND: rasterio.open(d / f"{n}.tif")
        self.lidar, self.s2, self.p95, self.mean, self.tcc, self.nlcd, self.loss = (o(n) for n in ("lidar", "s2", "chm_p95", "chm_mean", "tcc", "nlcd", "loss"))

    def read(self, t, pad=1):
        r, c, h, w = t
        win = Window(c - pad, r - pad, w + 2 * pad, h + 2 * pad)
        def get(d, bands=None, none=255):
            a = d.read(bands, window=win, boundless=True, fill_value=none).astype("f4")
            a[a == none] = np.nan
            return a
        s = get(self.s2, none=0) / 100 - 1
        return {"lidar": get(self.lidar), "s2": s, "p95": get(self.p95, 1), "mean": get(self.mean, 1), "tcc": get(self.tcc, 1), "nlcd": get(self.nlcd, 1), "loss": get(self.loss, 1)}


def from_lidar(L):
    b, s = L[3] / 100, L[1] / 100
    return (1 - b) * (1 - .6 * np.maximum(0, s - .15) / .85)


def design(d):
    """Predictors for the satellite estimate: 6 numbers, their squares and products."""
    ndvi, ndsi, red = d["s2"]
    x = [ndvi, ndsi, red, np.minimum(d["mean"], 30) / 20, np.minimum(d["p95"], 35) / 25, np.minimum(d["tcc"], 100) / 100]
    cols = [np.ones_like(ndvi)] + x + [x[i] * x[j] for i in range(6) for j in range(i, 6)]
    return np.stack(cols, -1)


def fit():
    """Least squares on every 4th Vermont tile-checkerboard square held out for testing."""
    st, rng = Stack(), np.random.default_rng(1)
    train, test = [], []
    for k, t in enumerate(tiles()):
        d = st.read(t, 0)
        o = uniform_filter(from_lidar(d["lidar"]), 3)   # NaN spreads: only full neighbourhoods are used
        L = d["lidar"]
        can = (L[7] + L[8]) / 100
        con = np.where(can > .2, L[8] / 100 / np.maximum(can, .01), np.nan)
        X = design(d)
        ok = np.isfinite(o) & np.isfinite(X).all(-1) & (L[9] < 5) & (L[10] < 10)
        i = np.nonzero(ok.ravel())[0]
        if len(i) < 1000:
            continue
        i = rng.choice(i, min(len(i), 12000), replace=False)
        rows = np.column_stack([X.reshape(-1, X.shape[-1])[i], o.ravel()[i], con.ravel()[i]])
        (test if (t[0] // 1024 + t[1] // 1024 * 2) % 4 == 0 else train).append(rows)
    A, B = np.concatenate(train), np.concatenate(test)
    rep, coef = {"train_cells": len(A), "test_cells": len(B)}, {}
    for name, col in (("openness", -2), ("conifer", -1)):
        a, b = A[np.isfinite(A[:, col])], B[np.isfinite(B[:, col])]
        x, y = a[:, :-2].astype("f8"), a[:, col].astype("f8")
        c = np.linalg.solve(x.T @ x + 1e-3 * len(x) * np.diag([0] + [1e-3] * (x.shape[1] - 1)), x.T @ y)
        p, yb = np.clip(b[:, :-2] @ c, 0, 1), b[:, col]
        rep[name] = {"r2": round(float(1 - ((yb - p) ** 2).sum() / ((yb - yb.mean()) ** 2).sum()), 3), "mean_abs_error": round(float(np.abs(yb - p).mean()), 3), "r": round(float(np.corrcoef(yb, p)[0, 1]), 3)}
        forest = b[:, 6] > .6   # tree cover above 60 %: the hard part
        rep[name]["r2_in_forest"] = round(float(1 - ((yb - p)[forest] ** 2).sum() / ((yb[forest] - yb[forest].mean()) ** 2).sum()), 3)
        coef[name] = c.tolist()
    COEF.write_text(json.dumps({"coef": coef, "test": rep}))
    print("satellite model, tested on held-out Vermont tiles:", json.dumps(rep), flush=True)


def build():
    st, g = Stack(), grid()
    coef = {k: np.array(v) for k, v in json.loads(COEF.read_text())["coef"].items()}
    tag = lambda d: d.tags().get("vintage", "")
    out = {"canopy": create("canopy", "uint8", 255), "canopy_height": create("canopy_height", "uint8", 255), "forest_type": create("forest_type", "uint8", 0),
           "openness": create("openness", "float32", -1, predictor=1), "openness_src": create("openness_src", "uint8", 0), "loss_year": create("loss_year", "uint16", None)}
    for t in tiles():
        d = st.read(t)
        cut = np.s_[1:-1, 1:-1]
        L = d["lidar"]
        vt = np.isfinite(L[7])
        # openness
        o = from_lidar(L)
        lid = np.isfinite(o)
        X = design(d)
        sat = np.clip(X @ coef["openness"], 0, 1)
        src = np.where(lid, 1, np.where(np.isfinite(sat), 2, 0))
        v = np.where(lid, o, sat)
        w = np.isfinite(v).astype("f4")
        v = uniform_filter(np.nan_to_num(v), 3) / np.maximum(uniform_filter(w, 3), 1e-3)
        # forest
        lc = d["nlcd"]
        can = np.where(vt, np.minimum(L[7] + L[8], 100), d["tcc"])
        share = np.where(vt, L[8] / np.maximum(L[7] + L[8], 1), np.clip(X @ coef["conifer"], 0, 1))
        hgt = np.where(np.isfinite(L[6]), L[6], d["p95"])
        water = np.where(vt, L[9] > 50, lc == 11)
        built = np.where(vt, L[10] > 40, (lc >= 22) & (lc <= 24))
        shrub = np.where(vt, L[12] > 40, np.isin(lc, (51, 52)))
        young = (can >= 25) & (hgt < 7)
        bare = np.where(vt, can < 25, (can < 25) | (d["mean"] < 1.5) & (d["p95"] < 4))
        ft = np.where(share < .25, 1, np.where(share > .67, 3, 2))
        ft = np.where(young | (bare & shrub), 4, np.where(bare, 5, ft))
        ft = np.where((lc == 95) & bare, 8, ft)
        ft = np.where(built, 6, np.where(water, 7, ft))
        known = vt | (lc >= 11) & (lc <= 95)   # NLCD stops at the Canadian border, and so do we
        ft = np.where(known & (np.isfinite(can) & np.isfinite(share) | water | built), ft, 0)
        v = np.where((src == 0) | ~known | water | built, -1, v.clip(0, 1).round(2))
        src = np.where(v < 0, 0, src)
        can = np.where(known, can, np.nan)
        loss = np.where(np.nan_to_num(d["loss"]) > 0, d["loss"] + 2000, 0)
        win = Window(t[1], t[0], t[3], t[2])
        put = lambda n, a, none=None: out[n].write((np.where(np.isfinite(a), a, none) if none is not None else a)[cut].astype(out[n].dtypes[0]), 1, window=win)
        put("canopy", can.round() if hasattr(can, "round") else can, 255)
        put("canopy_height", hgt, 255)
        put("forest_type", ft); put("openness", v); put("openness_src", src); put("loss_year", np.nan_to_num(loss))
    VT = "VT: VCGI 35 cm lidar (spring 2023)"
    s2 = "Sentinel-2 winters " + tag(st.s2)
    finish(out["openness"], "average", vintage=f"{VT}. NH, NY: estimated from {s2}", model=json.dumps(json.loads(COEF.read_text())["test"]), method="see pipeline/land_openness.py")
    finish(out["openness_src"], "nearest", classes="1 lidar; 2 satellite estimate", vintage=f"{VT}; {s2}")
    finish(out["canopy"], "average", vintage=f"VT 2022 (VCGI / UVM SAL 50 cm tree canopy); NH, NY {tag(st.tcc)} (USFS NLCD tree canopy cover 30 m)", units="%")
    finish(out["canopy_height"], "average", vintage="VT: highest lidar return per cell, spring 2023 (VCGI); NH, NY: Meta/WRI CHMv2 95th percentile, imagery about 2019", units="m")
    finish(out["forest_type"], "mode", vintage=f"VT 2022 (VCGI / UVM SAL); NH, NY: conifer share estimated from {s2}, NLCD {tag(st.nlcd)}",
           classes="1 hardwood; 2 mixed; 3 softwood; 4 young growth or brush; 5 open; 6 built; 7 water; 8 wetland")
    finish(out["loss_year"], "nearest", vintage="2001-2025 (Hansen/UMD Global Forest Change v1.13)", units="year of loss, 0 = none")


# ------------------------------------------------------------ validation
def auc(a, b):
    """Chance that a random value of a is above a random value of b."""
    from scipy.stats import rankdata
    r = rankdata(np.concatenate([a, b]))
    return float((r[:len(a)].sum() - len(a) * (len(a) + 1) / 2) / len(a) / len(b))


def validate():
    """Openness where skiers have mapped glades and trails, against the forest around them."""
    import shapely
    from pyproj import Transformer
    from rasterio.features import rasterize
    g = grid()
    tf = Transformer.from_crs(4326, 3857, always_xy=True)
    merc = lambda s: shapely.transform(s, lambda a: np.column_stack(tf.transform(a[:, 0], a[:, 1])))
    feats = pickle.load(open(LAND / "osm.pkl", "rb"))["features"]
    P = {"glade": [], "skitour": [], "piste": [], "resort": [], "lift": []}
    for k, i, t, s in feats:
        ty = t.get("piste:type", "")
        if t.get("landuse") == "winter_sports" and "Polygon" in s.geom_type: P["resort"].append(merc(s))
        if s.geom_type != "LineString": continue
        if t.get("gladed") == "yes" and "downhill" in ty: P["glade"].append(merc(s))
        elif "skitour" in ty: P["skitour"].append(merc(s))
        elif "downhill" in ty and t.get("piste:grooming") != "backcountry": P["piste"].append(merc(s))
        elif "aerialway" in t: P["lift"].append(merc(s))
    mask = lambda shapes: rasterize([(s, 1) for s in shapes], out_shape=(g["height"], g["width"]), transform=g["transform"], dtype="uint8").astype(bool)
    glade = mask([s.buffer(8) for s in P["glade"]])
    piste = mask([s.buffer(12) for s in P["piste"]])
    skitour = mask([s.buffer(8) for s in P["skitour"]])
    near = mask([s.buffer(60) for n in ("glade", "piste", "skitour", "lift") for s in P[n]])
    resort = mask(P["resort"])
    rd = lambda n: rasterio.open(GRID / f"{n}.tif").read(1)
    o, src, ft, can = rd("openness"), rd("openness_src"), rd("forest_type"), rd("canopy")
    dem = rd("dem") if (GRID / "dem.tif").exists() else None
    woods = (ft >= 1) & (ft <= 3) & (can != 255) & (can >= 50) & (o >= 0)
    rep = {}
    def show(title, m, of=None):
        v = o[m & (o >= 0)]
        if len(v) < 50: return print(f"  {title:46s} too few cells ({len(v)})")
        v = np.random.default_rng(0).choice(v, min(len(v), 200000), replace=False)
        q = np.percentile(v, [10, 25, 50, 75, 90])
        rep[title] = {"cells": int(m.sum()), "p10_25_50_75_90": q.round(2).tolist(), "share_above_0.62": round(float((v >= .62).mean()), 3)}
        print(f"  {title:46s} n={int(m.sum()):9d}  p10 {q[0]:.2f}  p25 {q[1]:.2f}  median {q[2]:.2f}  p75 {q[3]:.2f}  p90 {q[4]:.2f}  above 0.62: {100 * (v >= .62).mean():.0f}%")
        return v
    for name, s in (("Vermont, lidar", src == 1), ("NH/NY, satellite estimate", src == 2)):
        print(name)
        a = show("mapped glades", glade & s)
        show("mapped glades, only cells under trees", glade & s & woods)
        show("mapped backcountry ski lines", skitour & s)
        show("resort trails", piste & s)
        w = show("all forest", woods & s)
        show("hardwood forest", woods & s & (ft == 1)); show("mixed forest", woods & s & (ft == 2)); show("softwood forest", woods & s & (ft == 3))
        show("young growth and brush", (ft == 4) & s)
        hi = None
        if dem is not None:
            hi = show("softwood above 900 m", woods & s & (ft == 3) & (dem > 900))
        # the fair test: glades against other woods in the same ski areas
        c = show("other woods in the same ski areas", resort & woods & ~near & s)
        for t, x, y in (("glades above other woods in the same ski areas", a, c), ("glades above all forest", a, w), ("glades above softwood over 900 m", a, hi)):
            if x is not None and y is not None:
                rep[f"{name}: P({t})"] = round(auc(x, y), 3); print(f"  P({t}) = {auc(x, y):.2f}")
    (LAND / "validation.json").write_text(json.dumps(rep, indent=1))


if __name__ == "__main__":
    if "validate" not in sys.argv:
        fit(); build()
    validate()
