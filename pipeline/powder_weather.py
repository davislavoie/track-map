"""Weather of past winters (1 Nov - 30 Apr) for the region, hour by hour at mountain height, and how good it is.

  python -m pipeline.powder_weather fetch 2526 [2425 ...]   HRRR analyses, station wind, snowfall analysis, stations
  python -m pipeline.powder_weather check 2526 ...          compare with Mount Washington, airports, snow stations

Sources (all free, whole region or fixed stations, never a personal spot):
  HRRR 3 km analyses, f00, every hour: temperature (2 m, 925, 850 hPa), wind (10 m, 80 m, 925, 850 hPa), height of 850 hPa;
  HRRR f01-f06 of the 00/06/12/18Z runs: precipitation and sunshine (an analysis has neither).
    From the University of Utah's Zarr copy (hrrrzarr on AWS): the region is a single chunk, so one small file per hour and variable.
  NOHRSC National Snowfall Analysis v2, 24 h to 12Z; SNODAS depth and water; ACIS stations (with the Mount Mansfield stake);
  Iowa Environmental Mesonet archive of airport and Mount Washington hourly reports.

Everything is in GEO_DIR/powder/wx/<winter>/. Arrays are [hour, row, col] on the HRRR's own 3 km cells (row 0 = south).
"""
from __future__ import annotations

import csv
import io
import json
import logging
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

import numpy as np
import requests

from app.features import _snow_grids as g
from app.features import _snow_obs as obs
from app.features import _snow_point as sp
from pipeline.land_common import GEO, HEADERS

log = logging.getLogger("powder")
OUT = GEO / "powder"
WX = OUT / "wx"
ZARR = "https://hrrrzarr.s3.amazonaws.com/sfc/{0:%Y%m%d}/{0:%Y%m%d_%H}z_{1}.zarr/{2}/{3}/{2}/{3}/{4}"
J0, J1, I0, I1 = 801, 874, 1524, 1606     # HRRR rows and columns that cover REGION; all inside chunk 5.10 (rows 750-899, columns 1500-1649)
X0, Y0, DX = -2697520.1425, -1587306.1526, 3000.0
ANL = {"t2m": ("2m_above_ground", "TMP"), "t925": ("925mb", "TMP"), "t850": ("850mb", "TMP"), "z850": ("850mb", "HGT"),
       "u10": ("10m_above_ground", "UGRD"), "v10": ("10m_above_ground", "VGRD"), "u80": ("80m_above_ground", "UGRD"), "v80": ("80m_above_ground", "VGRD"),
       "u925": ("925mb", "UGRD"), "v925": ("925mb", "VGRD"), "u850": ("850mb", "UGRD"), "v850": ("850mb", "VGRD")}
FCST = {"precip": "APCP_1hr_acc_fcst", "sun": "DSWRF"}
ASOS = {"MWN": "Mount Washington summit", "MPV": "Montpelier", "BTV": "Burlington", "MVL": "Morrisville", "HIE": "Whitefield", "EFK": "Newport", "1P1": "Plymouth"}


def hours(winter: str) -> np.ndarray:
    """Unix time of every hour of a winter; '2526' = 1 Nov 2025 to 30 Apr 2026 (UTC)."""
    y = 2000 + int(winter[:2])
    a, b = (int(datetime(*t, tzinfo=timezone.utc).timestamp()) for t in ((y, 11, 1), (y + 1, 5, 1)))
    return np.arange(a, b, 3600)


@lru_cache(1)
def _lcc():
    from pyproj import Transformer
    return Transformer.from_crs(4326, "+proj=lcc +lat_0=38.5 +lon_0=-97.5 +lat_1=38.5 +lat_2=38.5 +R=6371229", always_xy=True)


def cell(lat, lon):
    """Fractional (row, col) in our arrays."""
    x, y = _lcc().transform(lon, lat)
    return (np.asarray(y) - Y0) / DX - J0, (np.asarray(x) - X0) / DX - I0


@lru_cache(1)
def cell_lonlat():
    i, j = np.meshgrid(np.arange(I0, I1), np.arange(J0, J1))
    return _lcc().transform(X0 + i * DX, Y0 + j * DX, direction="INVERSE")


# ------------------------------------------------------------ HRRR
_session = requests.Session()
_session.mount("https://", requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=64))


def _chunk(url: str, shape):
    """One Zarr chunk cut to our window, or None when it isn't there."""
    from numcodecs.blosc import decompress
    for wait in (1, 4, 15, None):
        try:
            r = _session.get(url, headers=HEADERS, timeout=60)
            if r.status_code in (403, 404):
                return None
            r.raise_for_status()
            raw = decompress(r.content)
            a = np.frombuffer(raw, "<f4" if len(raw) == 4 * math.prod(shape) else "<f2").astype("float32").reshape(shape)[..., J0 - 750:J1 - 750, I0 - 1500:I1 - 1500]   # older years are float16
            return np.where(a <= -9000, np.nan, a)
        except (requests.RequestException, RuntimeError, ValueError):
            if wait is None:
                return None
            time.sleep(wait)


def _store(winter: str, name: str, create=False):
    p = WX / winter / f"{name}.npy"
    if not p.exists() and create:
        p.parent.mkdir(parents=True, exist_ok=True)
        a = np.lib.format.open_memmap(p, "w+", "float16", (len(hours(winter)), J1 - J0, I1 - I0))
        a[:] = np.nan
        return a
    return np.lib.format.open_memmap(p, "r+" if create else "r")


def fetch_hrrr(winter: str):
    """Fills in the hours that are still missing, so it can be stopped and run again."""
    ts = hours(winter)
    when = [datetime.fromtimestamp(int(t), timezone.utc) for t in ts]
    with ThreadPoolExecutor(48) as pool:
        for name, (level, var) in ANL.items():
            a = _store(winter, name, True)
            todo = [i for i in range(len(ts)) if np.isnan(a[i, 0, 0])]

            def one(i):
                c = _chunk(ZARR.format(when[i], "anl", level, var, "5.10"), (150, 150))
                if c is not None:
                    a[i] = c - (273.15 if name[0] == "t" else 0)
                return c is not None
            t0, ok = time.time(), sum(pool.map(one, todo))
            a.flush()
            log.info("%s %s: %d of %d hours fetched, %d still missing (%.0f s)", winter, name, ok, len(todo), np.isnan(a[:, 0, 0]).sum(), time.time() - t0)
        # hour h of these is stamped at its end: precip[i] fell in the hour before ts[i]
        for name, var in FCST.items():
            a = _store(winter, name, True)
            runs = sorted({int(t - 3600) // 21600 * 21600 for i, t in enumerate(ts) if np.isnan(a[i, 0, 0])})

            def run(t):
                c = _chunk(ZARR.format(datetime.fromtimestamp(t, timezone.utc), "fcst", "surface", var, "0.5.10"), (48, 150, 150))
                if c is None:
                    return False
                for k in range(6):
                    i = (t - int(ts[0])) // 3600 + k + 1
                    if 0 <= i < len(ts):
                        a[i] = c[k]
                return True
            with ThreadPoolExecutor(16) as few:
                ok = sum(few.map(run, runs))
                a.flush()
            # a missing run: take hours 7-12 of the one before it
            gaps = sorted({int(t - 3600) // 21600 * 21600 for i, t in enumerate(ts) if np.isnan(a[i, 0, 0])})
            for t in gaps:
                c = _chunk(ZARR.format(datetime.fromtimestamp(t - 21600, timezone.utc), "fcst", "surface", var, "0.5.10"), (48, 150, 150))
                for k in range(6):
                    i = (t - int(ts[0])) // 3600 + k + 1
                    if c is not None and 0 <= i < len(ts):
                        a[i] = c[k + 6]
            a.flush()
            log.info("%s %s: %d of %d runs, %d hours still missing", winter, name, ok, len(runs), np.isnan(a[:, 0, 0]).sum())
    a = _store(winter, "sun", True)
    todo = [i for i in range(len(ts)) if np.isnan(a[i, 0, 0])]
    if todo:      # before 2024 the archive keeps no forecast sunshine: the analysis has it too, as the value at that hour

        def anl_sun(i):
            c = _chunk(ZARR.format(when[i], "anl", "surface", "DSWRF", "5.10"), (150, 150))
            if c is not None:
                a[i] = c
        with ThreadPoolExecutor(48) as pool:
            list(pool.map(anl_sun, todo))
        a.flush()
        log.info("%s sun from analyses: %d hours still missing", winter, np.isnan(a[:, 0, 0]).sum())
    p = WX / "ground.npy"
    if not p.exists():
        np.save(p, _chunk(ZARR.format(datetime(2026, 1, 15, 6), "anl", "surface", "HGT", "5.10"), (150, 150)))


def load(winter: str, name: str) -> np.ndarray:
    """float32 [hour, row, col], short gaps filled in (precipitation: zero)."""
    a = np.array(_store(winter, name), "float32")
    bad = np.isnan(a[:, 0, 0])
    if bad.any():
        if name == "precip":
            a[bad] = 0
        else:
            good = np.flatnonzero(~bad)
            for i in np.flatnonzero(bad):
                k = np.searchsorted(good, i)
                lo, hi = good[max(k - 1, 0)], good[min(k, len(good) - 1)]
                f = 0 if hi == lo else (i - lo) / (hi - lo)
                a[i] = a[lo] * (1 - f) + a[hi] * f
    return np.nan_to_num(a)


def ground() -> np.ndarray:
    return np.load(WX / "ground.npy").astype("float32")


# ------------------------------------------------------------ stations and snowfall maps
def fetch_asos(winter: str):
    y = 2000 + int(winter[:2])
    for s in ASOS:
        p = WX / winter / f"asos_{s}.csv"
        if p.exists():
            continue
        q = {"station": s, "data": ["tmpf", "drct", "sknt", "gust"], "year1": y, "month1": 11, "day1": 1, "year2": y + 1, "month2": 5, "day2": 1, "tz": "UTC",
             "format": "onlycomma", "missing": "M", "trace": "T", "direct": "no", "report_type": 3}
        for wait in (10, 30, 60):
            try:
                r = requests.get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py", params=q, headers=HEADERS, timeout=180)
                if r.ok and r.text.startswith("station"):
                    p.write_text(r.text)
                    break
            except requests.RequestException as e:
                log.info("%s: %s", s, type(e).__name__)
            time.sleep(wait)
        time.sleep(6)


def asos(winter: str, s: str) -> dict:
    """Hourly reports put on our hours (nearest within 30 min): temp C, wind m/s, direction."""
    ts = hours(winter)
    out = {k: np.full(len(ts), np.nan) for k in ("temp", "wind", "dir")}
    p = WX / winter / f"asos_{s}.csv"
    if not p.exists():
        return out
    num = lambda v: float(v) if v not in ("M", "") else np.nan
    for r in csv.DictReader(io.StringIO(p.read_text())):
        t = datetime.strptime(r["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()
        i = round((t - ts[0]) / 3600)
        if 0 <= i < len(ts):
            out["temp"][i], out["wind"][i], out["dir"][i] = (num(r["tmpf"]) - 32) / 1.8, num(r["sknt"]) * .5144, num(r["drct"])
    return out


def fetch_snowfall(winter: str):
    """NOHRSC 24 h to 12Z for every day: snowfall.npy [day, 500 m grid of _snow_grids] in cm, plus days.json."""
    p = WX / winter / "snowfall.npy"
    if p.exists():
        return
    days = [datetime.fromtimestamp(int(t), timezone.utc) for t in hours(winter)[12::24]]

    def one(d):
        for wait in (2, 10, None):
            try:
                return g._nohrsc_file(f"sfav2_CONUS_24h_{d:%Y%m%d}12.nc", f"{d:%Y%m}")[0]
            except requests.HTTPError as e:
                if e.response.status_code == 404:
                    return None
            except Exception:
                pass
            if wait is None:
                return None
            time.sleep(wait)
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(one, days))
    np.save(p, np.stack([np.full(g.SHAPE, np.nan) if a is None else a for a in got]).astype("float16"))
    (WX / winter / "days.json").write_text(json.dumps([f"{d:%Y-%m-%d}" for d in days]))
    log.info("%s snowfall analysis: %d of %d days", winter, sum(a is not None for a in got), len(days))


def fetch_snodas(winter: str, step: int = 1):
    p = WX / winter / "snodas.npz"
    if p.exists():
        return
    days = [datetime.fromtimestamp(int(t), timezone.utc) for t in hours(winter)[12::24 * step]]

    def one(d):
        for wait in (3, 10, None):
            try:
                r = g.snodas_raw(d)
                return [g._to_grid(r[k][0] * s, r[k][1], "EPSG:4326", g.Resampling.nearest).astype("float16") for k, s in (("depth", .1), ("swe", 1))]
            except requests.HTTPError as e:
                if e.response.status_code == 404:
                    return None
            except Exception:
                pass
            if wait is None:
                return None
            time.sleep(wait)
    with ThreadPoolExecutor(3) as pool:
        got = list(pool.map(one, days))
    none = np.full(g.SHAPE, np.nan, "float16")
    np.savez_compressed(p, days=[f"{d:%Y-%m-%d}" for d in days], depth=np.stack([x[0] if x else none for x in got]), swe=np.stack([x[1] if x else none for x in got]))
    log.info("%s SNODAS: %d of %d days", winter, sum(x is not None for x in got), len(days))


def fetch_stations(winter: str):
    p = WX / winter / "stations.json"
    if not p.exists():
        y = 2000 + int(winter[:2])
        p.write_text(json.dumps(obs.stations(date(y + 1, 4, 30), (date(y + 1, 4, 30) - date(y, 11, 1)).days + 1, ttl=86400)))


def fetch(winter: str):
    (WX / winter).mkdir(parents=True, exist_ok=True)
    for f in (fetch_stations, fetch_hrrr, fetch_asos, fetch_snowfall):
        try:
            f(winter)
        except Exception as e:
            log.warning("%s %s: %s: %s", winter, f.__name__, type(e).__name__, e)


# ------------------------------------------------------------ weather at any height
class Season:
    """Hourly weather of one winter at points: at(rows, cols, elev) -> {name: [hour, point]}."""

    def __init__(self, winter: str, gain: bool = True):
        self.winter, self.time = winter, hours(winter)
        self.f = {k: load(winter, k) for k in [*ANL, *FCST]}
        turn = np.radians((cell_lonlat()[0] + 97.5) * math.sin(math.radians(38.5))).astype("float32")      # HRRR winds follow its own grid: some 16 degrees off here
        for k in ("10", "80", "925", "850"):
            u, v = self.f["u" + k], self.f["v" + k]
            self.f["u" + k], self.f["v" + k] = u * np.cos(turn) + v * np.sin(turn), v * np.cos(turn) - u * np.sin(turn)
        self.ground = ground()
        self.f["gain"] = np.broadcast_to(snow_gain(winter, self) if gain else np.float32(1), (1, *self.ground.shape))

    def pick(self, name, r, c):
        a = self.f[name]
        r, c = np.clip(np.atleast_1d(r), 0, a.shape[1] - 1.001), np.clip(np.atleast_1d(c), 0, a.shape[2] - 1.001)
        r0, c0 = r.astype(int), c.astype(int)
        fr, fc = (r - r0).astype("float32"), (c - c0).astype("float32")
        return (a[:, r0, c0] * (1 - fc) + a[:, r0, c0 + 1] * fc) * (1 - fr) + (a[:, r0 + 1, c0] * (1 - fc) + a[:, r0 + 1, c0 + 1] * fc) * fr

    def at(self, r, c, elev) -> dict[str, np.ndarray]:
        p = {k: self.pick(k, r, c) for k in self.f}
        self.f["ground"] = self.ground[None]
        z0 = self.pick("ground", r, c)
        del self.f["ground"]
        return at_height(p, z0, np.atleast_1d(np.asarray(elev, "float32"))[None])


def at_height(p: dict, z0, elev) -> dict[str, np.ndarray]:
    """HRRR values over ground it thinks is at z0, moved to elev (m). The same rules as app/features/_snow_point.at_height, for whole arrays.
    wind = free flow near a ridge at that height; inside a valley (below the model's ground) the model's own 10 m wind."""
    zb = p["z850"]
    za = zb - 29.27 * (273.15 + (p["t850"] + p["t925"]) / 2) * np.log(925 / 850)      # thickness of the layer between

    def air(z):
        return p["t925"] + (p["t850"] - p["t925"]) * np.clip((z - za) / (zb - za), 0, 1) - sp.LAPSE * (np.maximum(z - zb, 0) + np.minimum(z - za, 0))
    t = p["t2m"] + air(elev) - air(z0)
    pr = np.maximum(p["precip"], 0)
    frac = np.clip((2 - t) / 2, 0, 1)
    aloft = np.maximum(np.where(za > elev + 100, p["t925"], -99), np.where(zb > elev + 100, p["t850"], -99))
    glaze = (t <= 0) & (aloft > 1) & (pr > 0)                                           # cold here, warm above: freezing rain or pellets
    swe = np.where(glaze, 0, pr * frac)
    f = np.clip((elev - za) / (zb - za), 0, 1)
    h80 = np.clip((elev - z0) / 80, 0, 1)
    k = np.clip((elev - z0 - 80) / 220, 0, 1)
    uv = []
    for c in "uv":
        low = p[c + "10"] + (p[c + "80"] - p[c + "10"]) * h80
        uv.append(low + (p[c + "925"] + (p[c + "850"] - p[c + "925"]) * f - low) * k)
    u, v = uv
    # Above 850 hPa we have no level to go to: the Mount Washington summit (460 m above it on average) blows 1.5 times the 850 hPa wind
    up = 1 + SUMMIT_GAIN * np.clip((elev - zb) / 460, 0, 1)
    u, v = u * up, v * up
    return {"temp": t, "swe": swe, "rain": pr - swe, "snow": swe * sp.snow_ratio(t).astype("float32") * p.get("gain", 1), "wind": np.hypot(u, v),
            "dir": np.degrees(np.arctan2(-u, -v)) % 360, "sun": p["sun"]}


SUMMIT_GAIN = .5


def station_days(winter: str, season, skip_over=1300):
    """[(station, measured cm per day, model cm per day)]: a station's day runs to about 7 am. Windblown summits can't measure snowfall: left out."""
    out = []
    for x in json.loads((WX / winter / "stations.json").read_text()):
        if x["elev"] is None or x["elev"] > skip_over or x["missing_days"] > 60 or (x["snow_cm"] or 0) < 50:
            continue
        m = season.at(*cell(x["lat"], x["lon"]), x["elev"])["snow"][:, 0]
        days = np.array([np.nan if d["snow_cm"] is None else d["snow_cm"] for d in x["days"]])
        out.append((x, days, np.array([m[max(0, i * 24 - 11):i * 24 + 13].sum() for i in range(len(days))])))
    return out


def smooth_gain(lat, lon, ratio, at_lat, at_lon, km=25., w0=1.):
    """Measured / modelled snowfall, spread out: near stations decide, the median of all where there are none."""
    lr, mid = np.log(np.clip(ratio, .4, 2.5)), np.log(np.median(ratio))
    d2 = ((np.asarray(at_lat)[..., None] - lat) * 111.2) ** 2 + ((np.asarray(at_lon)[..., None] - lon) * 79.6) ** 2
    w = np.exp(-d2 / km ** 2)
    return np.exp(((w * lr).sum(-1) + w0 * mid) / (w.sum(-1) + w0))


def ratios(winter, season):
    rows = [(x["lat"], x["lon"], np.nansum(d), m[np.isfinite(d)].sum()) for x, d, m in station_days(winter, season)]
    r = np.array([q for q in rows if q[3] > 20])
    return r[:, 0], r[:, 1], r[:, 2] / r[:, 3]


def snow_gain(winter: str, season=None) -> np.ndarray:
    """The HRRR with our cm-per-mm rule gives too little snow in northern Vermont: one factor per cell and winter, from some 100 stations."""
    p = WX / winter / "gain.npy"
    if not p.exists():
        season.f["gain"] = np.ones((1, *season.ground.shape), "float32")
        la, lo, r = ratios(winter, season)
        lon, lat = cell_lonlat()
        np.save(p, smooth_gain(la, lo, r, lat, lon).astype("float32"))
    return np.load(p)


# ------------------------------------------------------------ how good is it?
PLACES = {"MWN": (44.2708, -71.3035, 1910), "MPV": (44.2036, -72.5623, 343), "BTV": (44.47, -73.15, 104), "MVL": (44.5346, -72.614, 223),
          "HIE": (44.3659, -71.5522, 319), "EFK": (44.8888, -72.2292, 283), "1P1": (43.7792, -71.7536, 154)}


def check(winter: str) -> dict:
    s, raw, out = Season(winter), Season(winter, gain=False), {"wind": {}, "snow": {}}
    for k, (la, lo, e) in PLACES.items():
        o, m = asos(winter, k), s.at(*cell(la, lo), e)
        ok = np.isfinite(o["wind"])
        if ok.sum() < 500:
            continue
        d = ok & np.isfinite(o["dir"]) & (o["wind"] > 5)
        dd = (m["dir"][d, 0] - o["dir"][d] + 180) % 360 - 180
        t = np.isfinite(o["temp"])
        out["wind"][ASOS[k]] = {"elev": e, "hours": int(ok.sum()), "measured_ms": round(float(o["wind"][ok].mean()), 1), "model_ms": round(float(m["wind"][ok, 0].mean()), 1),
                                "r": round(float(np.corrcoef(o["wind"][ok], m["wind"][ok, 0])[0, 1]), 2), "dir_bias": round(float(np.median(dd))), "dir_typical_error": round(float(np.median(abs(dd)))),
                                "temp_bias": round(float((m["temp"][t, 0] - o["temp"][t]).mean()), 1), "temp_error": round(float(abs(m["temp"][t, 0] - o["temp"][t]).mean()), 1)}
    la, lo, r = ratios(winter, raw)
    loo = np.array([smooth_gain(np.delete(la, i), np.delete(lo, i), np.delete(r, i), la[i:i + 1], lo[i:i + 1])[0] for i in range(len(r))])
    days = station_days(winter, raw)
    cc = [np.corrcoef(d[np.isfinite(d)], m[np.isfinite(d)])[0, 1] for _, d, m in days]
    out["snow"] = {"stations": len(r), "model_vs_measured_raw": round(float(np.median(1 / r)), 2), "typical_error_raw_pct": round(float(100 * np.median(abs(1 / r - 1)))),
                   "typical_error_left_out_pct": round(float(100 * np.median(abs(loo / r - 1)))), "left_out_bias": round(float(np.median(loo / r)), 2), "daily_r": round(float(np.nanmedian(cc)), 2)}
    p = WX / winter / "snowfall.npy"
    if p.exists():
        nd, pairs = np.load(p), []
        for x, d, _ in days:
            c, rw = ~g.TRANSFORM * [float(v) for v in g.merc(x["lon"], x["lat"])]
            a, n = nd[:, int(rw), int(c)].astype(float), min(len(d), len(nd))
            ok = np.isfinite(d[:n]) & np.isfinite(a[:n])
            pairs.append((a[:n][ok].sum(), d[:n][ok].sum()))
        a = np.array(pairs)
        out["snow"]["nohrsc_vs_measured"] = round(float(np.median(a[a[:, 1] > 0, 0] / a[a[:, 1] > 0, 1])), 2)
    for x in json.loads((WX / winter / "stations.json").read_text()):
        if x["stake"]:
            dep = np.array([np.nan if d["depth_cm"] is None else d["depth_cm"] for d in x["days"]])
            up = np.maximum(np.diff(dep, prepend=np.nan), 0)
            m = s.at(*cell(x["lat"], x["lon"]), x["elev"])["snow"][:, 0]
            md = np.array([m[i * 24:i * 24 + 24].sum() for i in range(len(up))])
            ok = np.isfinite(up)
            big = ok & (up >= 10)
            out["stake"] = {"peak_cm": float(np.nanmax(dep)), "days": int(ok.sum()), "sum_of_rises_cm": round(float(up[ok].sum())), "model_snowfall_cm": round(float(md[ok].sum())), "daily_r": round(float(np.corrcoef(up[ok], md[ok])[0, 1]), 2),
                            "big_days": int(big.sum()), "big_days_model_had_5cm": int((big & (np.maximum(md, np.roll(md, 1)) >= 5)).sum())}
    (OUT / f"check_{winter}.json").write_text(json.dumps(out, indent=1))
    return out


def split_storms(cm_per_hour, least=.1, gap=9):
    """[(first hour, last hour + 1)] of snowy spells; breaks under gap hours don't split them."""
    out = []
    for i in np.flatnonzero(np.asarray(cm_per_hour) >= least):
        if out and i - out[-1][1] < gap:
            out[-1][1] = int(i) + 1
        else:
            out.append([int(i), int(i) + 1])
    return [tuple(x) for x in out]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    cmd, winters = sys.argv[1], sys.argv[2:] or ["2526"]
    for w in winters:
        r = {"fetch": fetch, "asos": fetch_asos, "snodas": fetch_snodas, "check": check}[cmd](w)
        if r:
            print(w, json.dumps(r, indent=1))
