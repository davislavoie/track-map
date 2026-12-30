"""Hour-by-hour weather at a spot, corrected for its height, and what it probably did to the snow.

Weather: Open-Meteo (best match: HRRR for the past days and the next two, then GFS). Requests are per 0.05 degree grid cell,
many cells per request, cached for 3 hours; no exact spot ever leaves this server.

The analysis is a few plain rules on that history (constants below). It is a model, not a snow pit.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import requests

from ..fetch import HEADERS

log = logging.getLogger("track-map")
CELL = 0.05
TTL = 3 * 3600
PAST_DAYS, AHEAD_DAYS = 10, 8
DIR = Path(os.getenv("CACHE_DIR", "./cache")) / "snow-cells"
SURFACE = ["temperature_2m", "precipitation", "snowfall", "rain", "snow_depth", "wind_speed_10m", "wind_gusts_10m", "wind_direction_10m"]
LEVELS = (925, 850)
ALOFT = [f"{v}_{p}hPa" for p in LEVELS for v in ("temperature", "wind_speed", "wind_direction", "geopotential_height")]

THAW_C = 1.0           # hours at or above this count as thawing...
THAW_HOURS = 3         # ...once there are this many in a row
RAIN_MM = 1.0          # a wet spell with at least this much rain is a rain event
FREEZE_C = -1.0        # a wet surface refreezes into a crust below this
DRIFT_MS = 7.7         # 10 m wind that starts moving dry snow (mean from Li & Pomeroy 1997); wet snow needs more
DRIFT_WINDOW_H = 48    # new snow stays loose enough to drift for about this long
LAPSE = 6.5e-3         # C per m, used outside the 925-850 hPa layer


# ------------------------------------------------------------ Open-Meteo, politely
DAILY = int(os.getenv("OPEN_METEO_DAILY", "5000"))   # two maps on one address share the free limit
_calls: deque = deque()   # (time, weight) of the last day
_lock = threading.Lock()      # only for the count: never held while waiting or downloading, so a click doesn't queue behind the spot finder
WEIGHT = (len(SURFACE) + len(ALOFT)) / 10 * (PAST_DAYS + AHEAD_DAYS) / 14   # how Open-Meteo counts one cell


def _allow(weight: float) -> bool:
    """Stay below half of the free limits (600/min, 5,000/h, 10,000/day). Waits for the minute, refuses for the day."""
    while True:
        with _lock:
            now = time.time()
            while _calls and _calls[0][0] < now - 86400:
                _calls.popleft()
            if sum(w for _, w in _calls) + weight > DAILY or sum(w for t, w in _calls if t > now - 3600) + weight > 2500:
                return False
            if sum(w for t, w in _calls if t > now - 60) + weight <= 300:
                _calls.append((now, weight))
                return True
        time.sleep(2)


def cell_of(lat: float, lon: float) -> tuple[float, float]:
    return round(round(lat / CELL) * CELL, 2), round(round(lon / CELL) * CELL, 2)


def _path(c) -> Path:
    return DIR / f"{c[0]:.2f}_{c[1]:.2f}.json"


def _load(c, max_age=None):
    p = _path(c)
    try:
        age = time.time() - p.stat().st_mtime
        return None if max_age is not None and age > max_age else json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def cells(wanted, ttl: float = TTL) -> dict[tuple, dict]:
    """{cell: hourly data}. Downloads the stale ones, 60 per request; falls back to an old copy (see 'fetched')."""
    wanted = sorted(set(wanted))
    out = {c: d for c in wanted if (d := _load(c, ttl))}
    todo = [c for c in wanted if c not in out]
    for i in range(0, len(todo), 60):
        part = todo[i:i + 60]
        if not _allow(WEIGHT * len(part)):
            log.warning("Open-Meteo budget used up, %d grid cells not refreshed", len(todo) - i)
            break
        try:
            r = requests.get("https://api.open-meteo.com/v1/forecast", headers=HEADERS, timeout=60, params={
                "latitude": ",".join(f"{c[0]:.2f}" for c in part), "longitude": ",".join(f"{c[1]:.2f}" for c in part),
                "elevation": ",".join(["nan"] * len(part)),   # keep the model's own height; we correct for height ourselves
                "hourly": ",".join(SURFACE + ALOFT), "past_days": PAST_DAYS, "forecast_days": AHEAD_DAYS,
                "timezone": "America/New_York", "timeformat": "unixtime", "wind_speed_unit": "ms"})
            r.raise_for_status()
            res = r.json()
        except (requests.RequestException, ValueError) as e:
            log.warning("Open-Meteo: %s", e)
            break
        DIR.mkdir(parents=True, exist_ok=True)
        for c, d in zip(part, res if isinstance(res, list) else [res]):
            rec = {"fetched": time.time(), "elev": d["elevation"], "offset": d["utc_offset_seconds"], "hourly": d["hourly"]}
            tmp = _path(c).with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(rec))
            tmp.replace(_path(c))
            out[c] = rec
    for c in todo:
        if c not in out and (d := _load(c)):
            out[c] = d
    return out


USABLE = 24 * 3600        # weather this old still answers a click while a new copy is on its way
_coming: set = set()       # cells being downloaded for a click


def _fetch_soon(c):
    with _lock:
        if c in _coming:
            return
        _coming.add(c)

    def go():
        try:
            cells([c])
        except Exception as e:
            log.warning("Open-Meteo: %s", e)
        finally:
            with _lock:
                _coming.discard(c)
    threading.Thread(target=go, daemon=True, name="weather").start()


def at_once(c) -> tuple[dict | None, bool]:
    """(weather for a cell, is it a stand-in?) without waiting when anything usable is on disk: its own copy, else the nearest cell within
    about 10 km. A fresh one is fetched in the background; ask again a little later. Waits only when there is nothing near."""
    d = _load(c, USABLE)
    if d:
        if time.time() - d["fetched"] > TTL:
            _fetch_soon(c)
        return d, False
    near = sorted((math.hypot(i, j * .71), i, j) for i in range(-2, 3) for j in range(-2, 3) if i or j)       # a degree of longitude is shorter
    for _, i, j in near:
        d = _load(cell_of(c[0] + i * CELL, c[1] + j * CELL), USABLE)
        if d:
            _fetch_soon(c)
            return d, True
    return cells([c]).get(c), False


# ------------------------------------------------------------ the weather at that height
def snow_ratio(t):
    """cm of new snow per mm of water, from air temperature: 0.8 near freezing, up to 2.0 (20:1) around -15 C."""
    return np.interp(t, [-25, -18, -14, -10, -5, -1, 1], [1.3, 1.8, 2.0, 1.7, 1.3, 1.0, .8])


def _vec(speed, direction):
    r = np.radians(direction)
    return -speed * np.sin(r), -speed * np.cos(r)


def direction(u, v):
    """Where the wind comes FROM, degrees."""
    return np.degrees(np.arctan2(-u, -v)) % 360


def at_height(d: dict, elev: float) -> dict[str, np.ndarray]:
    """One cell's hours, moved from the model's ground height to elev."""
    h = {k: np.array([np.nan if x is None else x for x in v], float) for k, v in d["hourly"].items()}
    z0, t0 = d["elev"], h["temperature_2m"]
    za, zb = h["geopotential_height_925hPa"], h["geopotential_height_850hPa"]
    ta, tb = h["temperature_925hPa"], h["temperature_850hPa"]

    def air(z):   # the free-air temperature profile
        inside = ta + (tb - ta) * np.clip((z - za) / (zb - za), 0, 1)
        return inside - LAPSE * (np.maximum(z - zb, 0) + np.minimum(z - za, 0))
    shift = air(elev) - air(z0)
    t = t0 + np.where(np.isfinite(shift), shift, -LAPSE * (elev - z0))

    # Rain or snow at this height: all snow at 0 C, all rain at 2 C (air temperature), mixed between.
    p = np.maximum(h["precipitation"], 0)
    frac = np.clip((2 - t) / 2, 0, 1)
    # Cold here but warm above, and the model says rain: it falls as freezing rain, not snow.
    aloft = np.fmax(np.where(za > elev + 100, ta, np.nan), np.where(zb > elev + 100, tb, np.nan))
    glaze = (t <= 0) & (aloft > 1) & (h["rain"] > .6 * p) & (p > 0)
    swe = np.where(glaze, 0, p * frac)

    ua, va = _vec(h["wind_speed_925hPa"], h["wind_direction_925hPa"])
    ub, vb = _vec(h["wind_speed_850hPa"], h["wind_direction_850hPa"])
    us, vs = _vec(h["wind_speed_10m"], h["wind_direction_10m"])
    f = np.clip((elev - za) / (zb - za), 0, 1)
    ur, vr = ua + (ub - ua) * f, va + (vb - va) * f
    # (Mount Washington's summit measured 1.35 times this free-air wind over 10 days in December 2026; direction within 11 degrees.)
    # Ground the model thinks is lower than the spot really is: blend from its 10 m wind to the free-air wind over 300 m.
    k = np.clip((elev - z0) / 300, 0, 1) if elev > z0 else 0.0
    k = np.where(np.isfinite(ur), k, 0)
    u, v = us + (np.nan_to_num(ur) - us) * k, vs + (np.nan_to_num(vr) - vs) * k
    speed = np.hypot(u, v)
    return {"time": h["time"], "temp": t, "rain": p - swe, "glaze": np.where(glaze, p, 0), "swe": swe, "snow": swe * snow_ratio(t),
            "wind": speed, "gust": np.fmax(h["wind_gusts_10m"], speed), "dir": direction(u, v), "model_snow": h["snowfall"], "model_depth": h["snow_depth"] * 100}


# ------------------------------------------------------------ what happened to the snow (pure functions, see tests)
def wet_spells(w: dict, n: int) -> list[dict]:
    """Thaws and rain in hours [0, n): runs of hours that are warm or raining; gaps under 3 hours are bridged."""
    wet = (w["temp"][:n] >= THAW_C) | (w["rain"][:n] >= .2)
    runs: list[list[int]] = []
    for i in np.flatnonzero(wet):
        if runs and i - runs[-1][1] <= 3:
            runs[-1][1] = int(i)
        else:
            runs.append([int(i), int(i)])
    out = []
    for a, b in runs:
        s = slice(a, b + 1)
        rain, warm = float(w["rain"][s].sum()), _longest(w["temp"][s] >= THAW_C)
        if rain < RAIN_MM and warm < THAW_HOURS:
            continue
        glaze = float(w["glaze"][s].sum())
        out.append({"start": a, "end": b, "rain_mm": rain, "max_temp": float(np.nanmax(w["temp"][s])), "warm_hours": int((w["temp"][s] >= THAW_C).sum()),
                    "kind": "freezing rain" if glaze >= .5 * max(rain, 1) else "rain" if rain >= RAIN_MM else "thaw"})
    return out


def _longest(mask) -> int:
    best = run = 0
    for m in mask:
        run = run + 1 if m else 0
        best = max(best, run)
    return best


def transport(w: dict, n: int, hours: int) -> dict | None:
    """Wind that could move snow in the last `hours` before n: weight = speed^3 above the drift threshold,
    only while there is dry snow that fell within DRIFT_WINDOW_H and hasn't been wet since. None if there was no such hour."""
    a = max(0, n - hours)
    snow = np.nan_to_num(w["snow"][:n])
    wet = (w["temp"][:n] >= THAW_C) | (w["rain"][:n] >= .2)
    loose, pool = np.zeros(n, bool), deque()
    for i in range(n):
        if wet[i]:
            pool.clear()
        pool.append((i, snow[i] if not wet[i] else 0))
        while pool and pool[0][0] <= i - DRIFT_WINDOW_H:
            pool.popleft()
        loose[i] = sum(s for _, s in pool) >= 1.0   # at least 1 cm to move
    sp, dr = w["wind"][a:n], np.radians(w["dir"][a:n])
    q = np.where(loose[a:n] & (sp >= DRIFT_MS), sp ** 3, 0)
    if not np.nansum(q):
        return None
    q = np.nan_to_num(q)
    x, y = (q * np.sin(dr)).sum(), (q * np.cos(dr)).sum()
    frm = math.degrees(math.atan2(x, y)) % 360
    steady = math.hypot(x, y) / q.sum()
    ref = (q / 12.0 ** 3).sum()   # hours of a steady 12 m/s (27 mph) wind that would carry the same
    return {"from_deg": round(frm), "from": compass(frm), "steadiness": round(float(steady), 2), "equiv_hours": round(float(ref), 1),
            "strength": "strong" if ref >= 12 else "moderate" if ref >= 3 else "light", "drift_hours": int((q > 0).sum()),
            "mean_ms": round(float(sp[q > 0].mean()), 1), "max_ms": round(float(sp[q > 0].max()), 1),
            "loaded": compass(frm + 180), "loaded_deg": round((frm + 180) % 360), "scoured": compass(frm), "scoured_deg": round(frm)}


def compass(deg: float) -> str:
    return "N NE E SE S SW W NW".split()[int((deg % 360 + 22.5) // 45) % 8]


def analyze(w: dict, n: int, base_cm: float | None = None, base_time: float | None = None) -> dict:
    """w: arrays from at_height; n: number of hours that already happened; base_cm: snow depth if known, at base_time."""
    t = w["time"]
    snow = np.nan_to_num(w["snow"][:n])
    spells = wet_spells(w, n)
    last = spells[-1] if spells else None
    since = last["end"] + 1 if last else 0
    out: dict = {"hours": n, "from": int(t[0]), "to": int(t[n - 1])}
    out["new_snow_cm"] = round(float(snow[since:].sum()), 1)
    out["new_snow_since"] = int(t[since]) if last and since < n else None
    out["last_thaw"] = last and {"kind": last["kind"], "start": int(t[last["start"]]), "end": int(t[last["end"]]), "ongoing": last["end"] >= n - 2,
                                 "rain_mm": round(last["rain_mm"], 1), "max_temp": round(last["max_temp"], 1)}

    # crusts: each wet spell that refroze, with what fell on top before the next one
    out["crusts"] = []
    for i, s in enumerate(spells):
        nxt = spells[i + 1]["start"] if i + 1 < len(spells) else n
        cold = [j for j in range(s["end"] + 1, nxt) if w["temp"][j] <= FREEZE_C]
        at = s["start"] if s["kind"] == "freezing rain" else cold[0] if cold else None
        if at is not None:
            out["crusts"].append({"kind": {"rain": "rain crust", "thaw": "melt-freeze crust", "freezing rain": "ice (freezing rain)"}[s["kind"]], "formed": int(t[at]),
                                  "buried_cm": round(float(snow[at:n].sum()), 1), "rain_mm": round(s["rain_mm"], 1), "latest": i == len(spells) - 1})
    out["surface_wet"] = bool(last and not any(c["latest"] for c in out["crusts"]))

    strong = np.flatnonzero(w["wind"][:n] >= DRIFT_MS)
    out["last_strong_wind"] = int(t[strong[-1]]) if len(strong) else None
    out["snow_since_wind_cm"] = round(float(snow[strong[-1] + 1:].sum() if len(strong) else snow.sum()), 1)
    out["wind"] = transport(w, n, n - since)   # drifts from before a soaking are set in place: not what you would ski

    swe = np.nan_to_num(w["swe"][since:n])
    out["density"] = None
    if swe.sum() >= .5:
        ratio = snow[since:].sum() / swe.sum() * 10
        tmean = float((w["temp"][since:n] * swe).sum() / swe.sum())
        out["density"] = {"ratio": round(float(ratio)), "temp": round(tmean, 1), "hint": "light and dry" if ratio >= 15 else "medium density" if ratio >= 11 else "dense and heavy"}
    out["depth_cm"] = None if base_cm is None else round(base_cm, 1)
    out["depth_time"] = base_time and int(base_time)
    out["since_depth_cm"] = None if not base_time else round(float(snow[t[:n] > base_time].sum()), 1)
    out["summary"] = summarize(out)
    return out


def summarize(a: dict) -> dict:
    """The verdict as parts, so the page can put in units and local times. Order: base, new snow, crust, wind."""
    d, new, th = a["depth_cm"], a["new_snow_cm"], a["last_thaw"]
    base = "unknown" if d is None else "none" if d < 2.5 else "thin" if d < 30 else "shallow" if d < 60 else "fair" if d < 120 else "deep"
    crust = next((c for c in a["crusts"] if c["latest"]), None)
    if a["surface_wet"]:
        surface = "wet"
    elif new >= 15:
        surface = "powder"
    elif new >= 5:
        surface = "some new snow"
    elif crust:
        surface = "crust"
    else:
        surface = "old snow"
    if surface in ("powder", "some new snow") and a["wind"] and a["wind"]["strength"] != "light" and a["snow_since_wind_cm"] < new / 2:
        surface += ", wind-affected"
    return {"base": base, "surface": surface, "crust": crust and crust["kind"], "thaw": th and th["kind"]}


def transport_winds(points, hours: int = 72, ahead: int = 0) -> list[dict | None]:
    """points: [(lat, lon, elev_m)]. One result per point (see transport); None = no drifting wind; {"missing": True} = no data.
    ahead: also count this many hours of forecast, to see what a coming storm will load."""
    cs = [cell_of(p[0], p[1]) for p in points]
    data, memo, out = cells(cs), {}, []
    for c, p in zip(cs, points):
        if c not in data:
            out.append({"missing": True})
            continue
        key = (c, round(p[2] / 50))   # 50 m steps of height are finer than the model deserves
        if key not in memo:
            w = at_height(data[c], key[1] * 50)
            memo[key] = transport(w, min(now_index(w) + ahead, len(w["time"])), hours + ahead)
        out.append(memo[key])
    return out


def now_index(w: dict) -> int:
    """Number of hours in the past (Open-Meteo's hourly sums are for the hour before the stamp)."""
    return int(np.searchsorted(w["time"], time.time(), side="right"))


def daily(w: dict, offset: int, n: int) -> list[dict]:
    """Local calendar days; each hour's sum belongs to the hour before its stamp."""
    days: dict[str, list[int]] = {}
    for i, t in enumerate(w["time"]):
        days.setdefault(datetime.fromtimestamp(t - 3600 + offset, timezone.utc).strftime("%Y-%m-%d"), []).append(i)
    out = []
    for d, ix in days.items():
        s = slice(ix[0], ix[-1] + 1)
        if len(ix) < 20 and d != list(days)[-1] or np.isnan(w["temp"][s]).any():
            continue
        out.append({"date": d, "snow_cm": round(float(np.nansum(w["snow"][s])), 1), "rain_mm": round(float(np.nansum(w["rain"][s])), 1),
                    "tmin": round(float(w["temp"][s].min()), 1), "tmax": round(float(w["temp"][s].max()), 1),
                    "wind_max": round(float(w["wind"][s].max()), 1), "gust_max": round(float(np.nanmax(w["gust"][s])), 1),
                    "forecast": ix[-1] >= n, "partial": ix[0] < n <= ix[-1]})
    return out


# ------------------------------------------------------------ the next 10 days, one place (a chart on the spot report and resort page)
DAYS_AHEAD = 10
DAY_VARS = ["snowfall_sum", "rain_sum", "precipitation_probability_max", "temperature_2m_max", "temperature_2m_min", "wind_gusts_10m_max"]
_days: dict = {}           # (cell, height to 50 m) -> (fetched, days); asked for one place at a time, so a small memory is enough
_days_lock = threading.Lock()


def days_ahead(lat: float, lon: float, elev: float) -> dict:
    """Open-Meteo's daily forecast for 10 days (its best model mix: HRRR first, then GFS and ECMWF), at this height. Cached 3 h."""
    c, h = cell_of(lat, lon), int(round(elev / 50) * 50)
    with _days_lock:
        hit = _days.get((c, h))
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    if not _allow(len(DAY_VARS) / 10 * DAYS_AHEAD / 14 + .1):
        if hit:
            return hit[1]
        raise RuntimeError("the free weather limit for today is used up")
    r = requests.get("https://api.open-meteo.com/v1/forecast", headers=HEADERS, timeout=30, params={
        "latitude": f"{c[0]:.2f}", "longitude": f"{c[1]:.2f}", "elevation": h, "daily": ",".join(DAY_VARS), "forecast_days": DAYS_AHEAD,
        "timezone": "America/New_York", "wind_speed_unit": "ms"})
    r.raise_for_status()
    d = r.json()["daily"]
    out = {"fetched": time.time(), "elev": h, "source": "Open-Meteo (best mix of models: HRRR, then GFS and ECMWF)",
           "days": [{"date": d["time"][i], "snow_cm": d["snowfall_sum"][i], "rain_mm": d["rain_sum"][i], "chance": d["precipitation_probability_max"][i],
                     "tmax": d["temperature_2m_max"][i], "tmin": d["temperature_2m_min"][i], "gust_max": d["wind_gusts_10m_max"][i]} for i in range(len(d["time"]))]}
    with _days_lock:
        if len(_days) > 2000:
            _days.clear()
        _days[(c, h)] = (out["fetched"], out)
    return out
