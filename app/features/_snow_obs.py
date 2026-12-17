"""Measurements, warnings and official text: snow stations (ACIS), the Mount Mansfield stake, NWS alerts and
forecasts, and the avalanche forecast for the Presidential Range."""
from __future__ import annotations

import html
import json
import re
import statistics
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import numpy as np

from .. import fetch
from ._snow_grids import REGION

IN = 2.54
STAKE = "USC00435416"   # Mount Mansfield co-op station, 3,950 ft, since 1954


def _num(v) -> float | None:
    """ACIS writes M for missing, T for a trace, S/A for multi-day totals (4.0A)."""
    v = str(v).strip()
    if v == "T":
        return 0.0
    try:
        return float(v.rstrip("AS"))
    except ValueError:
        return None


def _acis(call: str, params: dict, ttl: float):
    return fetch.get_json(f"https://data.rcc-acis.org/{call}?params={quote(json.dumps(params, separators=(',', ':')))}", ttl, timeout=60)


def stations(end: date, days: int, ttl: float = 7200) -> list[dict]:
    """NWS co-op, airport and CoCoRaHS stations with their latest snow depth and daily snowfall, newest last."""
    start = end - timedelta(days=days - 1)
    d = _acis("MultiStnData", {"bbox": ",".join(map(str, REGION)), "sdate": str(start), "edate": str(end), "elems": ["snow", "snwd"],
                               "meta": ["name", "ll", "elev", "sids"]}, ttl)
    out = []
    for s in d["data"]:
        m = s["meta"]
        if "ll" not in m:
            continue
        rows = [((start + timedelta(days=i)).isoformat(), _num(a), _num(b), a == "T", b == "T") for i, (a, b) in enumerate(s["data"] if days > 1 else [s["data"]])]
        dep = [(r[0], r[2], r[4]) for r in rows if r[2] is not None]
        if not dep and all(r[1] is None for r in rows):
            continue
        fall = [r[1] for r in rows]
        out.append({"name": m["name"], "lat": m["ll"][1], "lon": m["ll"][0], "elev": round(m["elev"] * .3048) if m.get("elev") is not None else None,
                    "stake": any(STAKE in x for x in m.get("sids", [])),
                    "depth_cm": round(dep[-1][1] * IN, 1) if dep else None, "depth_date": dep[-1][0] if dep else None, "trace": bool(dep and dep[-1][2]),
                    "days": [{"date": r[0], "snow_cm": None if r[1] is None else round(r[1] * IN, 1), "depth_cm": None if r[2] is None else round(r[2] * IN, 1)} for r in rows],
                    "snow_cm": round(sum(x for x in fall if x is not None) * IN, 1) if any(x is not None for x in fall) else None,
                    "missing_days": sum(x is None for x in fall)})
    return out


def stake_rows(por: dict, today: date) -> dict:
    """Latest stake reading against the same date (within 3 days) in every other winter."""
    data = [(date.fromisoformat(d), _num(v)) for d, v in por["data"]]
    good = [(d, v) for d, v in data if v is not None]
    last, depth = good[-1]
    years: dict[int, list] = {}
    for d, v in good:
        try:
            near = min((d - date(y, last.month, min(last.day, 28) if last.month == 2 else last.day) for y in (d.year - 1, d.year, d.year + 1)), key=abs)
        except ValueError:
            continue
        if abs(near.days) <= 3:
            years.setdefault((d - near).year, []).append((abs(near.days), v))
    hist = {y: min(v)[1] for y, v in years.items() if y != last.year}
    vals = sorted(hist.values())
    return {"date": last.isoformat(), "depth_cm": round(depth * IN, 1), "age_days": (today - last).days,
            "median_cm": round(statistics.median(vals) * IN, 1), "years": len(vals), "lower_years": sum(v < depth for v in vals),
            "min_cm": round(vals[0] * IN, 1), "max_cm": round(vals[-1] * IN, 1),
            "recent": [{"date": d.isoformat(), "depth_cm": None if v is None else round(v * IN, 1)} for d, v in data if (today - d).days <= 45]}


def stake(today: date) -> dict:
    por = _acis("StnData", {"sid": STAKE, "sdate": "por", "edate": today.isoformat(), "elems": ["snwd"], "meta": ["name", "ll", "elev"]}, 7200)
    return {**stake_rows(por, today), "lat": por["meta"]["ll"][1], "lon": por["meta"]["ll"][0], "elev": round(por["meta"]["elev"] * .3048)}


def correct(lat, lon, elev, background, s_lat, s_lon, s_elev, s_depth, s_background, km=60., dz=400., w0=.15):
    """Background depth (SNODAS) nudged by how wrong it is at stations that are near AND at a similar height.
    Far from any such station it stays what the background says. Returns cm.
    Tuned and tested leave-one-out by pipeline/snow_validate.py."""
    lat, lon, elev, background = (np.asarray(x, float) for x in (lat, lon, elev, background))
    if len(s_lat) == 0:
        return background.copy()
    dx = (lon[:, None] - s_lon[None]) * 111.32 * np.cos(np.radians(44.3))
    dy = (lat[:, None] - s_lat[None]) * 111.2
    w = np.exp(-(dx ** 2 + dy ** 2) / km ** 2 - ((elev[:, None] - s_elev[None]) / dz) ** 2)
    return np.maximum(background + (w * (s_depth - s_background)[None]).sum(1) / (w.sum(1) + w0), 0)


# ------------------------------------------------------------ National Weather Service
WINTER = re.compile(r"snow|winter|blizzard|ice|freez|wind|cold|frost|avalanche|flood|squall", re.I)


def alerts() -> list[dict]:
    """Active warnings from the Burlington and Gray offices, which cover the region."""
    d = fetch.get_json("https://api.weather.gov/alerts/active?area=VT,NH", 600)
    out, now = [], datetime.now(timezone.utc)
    for f in d["features"]:
        p = f["properties"]
        ends = p.get("ends") or p["expires"]
        if not WINTER.search(p["event"]) or not re.search(r"Burlington|Gray", p.get("senderName") or "") or datetime.fromisoformat(ends) < now:
            continue
        out.append({"event": p["event"], "severity": p["severity"], "headline": (p["parameters"].get("NWSheadline") or [p["headline"]])[0],
                    "areas": p["areaDesc"], "onset": p.get("onset"), "ends": ends, "text": p["description"], "sender": p["senderName"]})
    return out


def _hours(valid: str) -> tuple[datetime, float]:
    start, _, dur = valid.partition("/")
    d, h = re.search(r"(\d+)D", dur), re.search(r"(\d+)H", dur)
    return datetime.fromisoformat(start), (int(d[1]) * 24 if d else 0) + (int(h[1]) if h else 0)


def nws_snow(lat: float, lon: float, start: datetime) -> dict:
    """The local office's own snowfall forecast (cm) for 24/48/72 h from start, with the height of its grid cell."""
    url = fetch.get_json(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}", 30 * 86400)["properties"]["forecastGridData"]
    p = fetch.get_json(url, 3600)["properties"]
    out = {"issued": p["updateTime"], "elev": round(p["elevation"]["value"]), "office": p["gridId"]}
    vals = [(*_hours(v["validTime"]), v["value"] or 0) for v in p["snowfallAmount"]["values"]]
    if p["snowfallAmount"].get("uom") != "wmoUnit:mm":
        raise ValueError("NWS snowfall unit changed")
    for h in (24, 48, 72):
        end = start + timedelta(hours=h)
        if not vals or vals[-1][0] + timedelta(hours=vals[-1][1]) < end or vals[0][0] > start:
            out[f"fc{h}_cm"] = None   # the office's snow grid doesn't cover the whole window
            continue
        tot = 0.0
        for t, dur, mm in vals:
            over = (min(end, t + timedelta(hours=dur)) - max(start, t)).total_seconds() / 3600
            tot += mm * max(0, over) / dur if dur else 0
        out[f"fc{h}_cm"] = round(tot / 10, 1)
    return out


# ------------------------------------------------------------ Mount Washington Avalanche Center
def _plain(s: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _utc(s: str | None) -> str | None:
    """This API's times have no zone but are UTC (the product API gives the same ones with +00:00)."""
    return s and s[:19] + "+00:00"


def avalanche() -> dict:
    f = fetch.get_json("https://api.avalanche.org/v2/public/products/map-layer/MWAC", 1800)["features"][0]
    p = f["properties"]
    out = {"zone": p["name"], "center": p["center"], "danger": p["danger"], "level": p["danger_level"], "color": p["color"],
           "advice": p["travel_advice"], "link": p["link"].strip(), "issued": _utc(p["start_date"]), "expires": _utc(p["end_date"]), "geometry": f["geometry"],
           "warning": (p.get("warning") or {}).get("product"), "off_season": p["off_season"]}
    out["expired"] = datetime.fromisoformat(out["expires"]) < datetime.now(timezone.utc) if out["expires"] else None
    try:
        d = fetch.get_json(f"https://api.avalanche.org/v2/public/product?type=forecast&center_id=MWAC&zone_id={f['id']}", 1800)
        out.update(kind=d.get("product_type"), bottom_line=_plain(d.get("bottom_line")), author=d.get("author"),
                   by_height=[{k: x.get(k) for k in ("upper", "middle", "lower", "valid_day")} for x in d.get("danger") or []])
    except Exception:
        out["bottom_line"] = None   # the map layer above is enough to show
    return out
