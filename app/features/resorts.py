"""Ski resorts: what they report, what the snow analysis says, live cams, uphill rules and links.

  GET /api/resorts                       every resort, with today's numbers where they can be read
  GET /api/resorts/{id}                  one resort: the same, plus cams, links, uphill rules, snow analysis and forecast
  GET /api/resorts/{id}/roads            road weather and closures nearby (New England 511)
  GET /api/resorts/{id}/road/{n}.jpg     still from one of its road cameras

Facts, links and cams are in resorts.json, checked by hand against the official pages (see "checked" and the sources there).
Today's numbers come from the resort's own report page and from Ski Vermont / Ski NH, which list all their members on one
page each. Resorts whose terms forbid automated reading (Killington, Pico, Sugarbush, Stratton, Loon, Cranmore, Whiteface)
are never fetched: their numbers come from the associations, or there is only a link.

Nothing is downloaded until somebody opens the tab, then each page at most once an hour.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response

from .. import fetch
from ..mode import PUBLIC
from . import _resorts_parse as parse
from . import _resorts_roads as roads
from . import _snow_point as point
from . import snow

log = logging.getLogger("track-map")
router = APIRouter(prefix="/resorts")
DATA = json.loads(Path(__file__).with_name("resorts.json").read_text())
RESORTS = {r["id"]: r for r in DATA["resorts"]}
TTL = 3600             # a report page is read at most this often
REFRESH = 45 * 60      # rebuild the list when it is older than this and somebody is looking
UNREACHABLE = "the site could not be reached"
OLD = 36 * 3600        # a report older than this doesn't say what is open today
DEAD = 10 * 86400      # and older than this its numbers aren't shown at all: they belong to another time
ASSOC = {"vt": ("Ski Vermont", "https://skivermont.com/conditions", parse.ski_vermont), "nh": ("Ski NH", "https://www.skinh.com/conditions", parse.ski_nh)}


# ------------------------------------------------------------ today's reports
def page(url: str) -> tuple[str, float]:
    """A page and when it was downloaded. A copy kept because the site is down must not pass for a new one."""
    data = fetch.get(url, TTL, timeout=25)
    age = fetch.age(url) or 0
    if age > 6 * 3600:
        raise ConnectionError("the site did not answer")
    return data.decode("utf-8", "replace"), time.time() - age


def why(e: Exception) -> str:
    return f"couldn't read the report ({e})" if isinstance(e, parse.Unreadable) else UNREACHABLE if isinstance(e, (OSError, ConnectionError)) else "couldn't read the report"


def aged(r: dict, now: float) -> dict:
    """Mark old reports, and drop the numbers of very old ones."""
    age = now - r["updated"] if r.get("updated") else None
    if age is not None and age > DEAD:
        return {k: r[k] for k in ("source", "url", "fetched", "updated")} | {"old": True, "dead": True}
    return r | {"old": bool(age and age > OLD)}


def own_report(r: dict, now: float) -> dict | None:
    live = r.get("live")
    if not live:
        return None
    out = {"source": r["name"], "url": r["links"].get("report") or live["url"]}
    try:
        html, out["fetched"] = page(live["url"])
        got = parse.read(live["parser"], html, now)
    except Exception as e:
        log.warning("resorts, %s: %s", r["id"], e)
        return out | {"error": why(e)}
    if live.get("lifts"):   # on a page of its own; without it the snow numbers still stand
        try:
            got = parse.check(got | parse.vail_lifts(page(live["lifts"])[0], now), now)
        except Exception as e:
            log.warning("resorts, %s lifts: %s", r["id"], e)
            out["partial"] = "lift status couldn't be read"
    return aged(out | got, now)


def associations(now: float) -> dict[str, dict]:
    out = {}
    for k, (name, url, fn) in ASSOC.items():
        try:
            html, got = page(url)
            out[k] = {"rows": fn(html, now), "fetched": got}
        except Exception as e:
            log.warning("resorts, %s: %s", name, e)
            out[k] = {"error": why(e)}
    return out


def assoc_report(r: dict, assoc: dict, now: float) -> dict | None:
    a = r.get("assoc")
    if not a:
        return None
    name, url, _ = ASSOC[a["id"]]
    out, got = {"source": name, "url": url}, assoc[a["id"]]
    if "error" in got:
        return out | {"error": got["error"]}
    row = got["rows"].get(a["name"])
    if not row or "error" in row:
        return out | {"fetched": got["fetched"], "error": "couldn't read its line in the list" if row else "not in the list today"}
    return aged(out | {"fetched": got["fetched"]} | row, now)


def summary(reports: list[dict]) -> dict:
    """One line for the list: the first report that says it and isn't old. Always with its source."""
    now = time.time()
    fresh = [p for p in reports if not p.get("error") and not p.get("old")]
    out = {}
    for k in ("lifts_open", "lifts_total", "trails_open", "trails_total", "base_min_cm", "base_max_cm", "season_cm", "new24_cm", "new48_cm", "new_cm", "surface", "status_text", "uphill"):
        src = next((p for p in fresh if p.get(k) is not None and not (k.startswith("new") and now - p.get("updated", now) > 86400)), None)   # yesterday's new snow isn't new
        if src:
            out[k] = src[k]
            out.setdefault("sources", {})[k] = src["source"]
    for part in ("lifts", "trails"):   # never 4 open from one source out of the total of another
        src = next((p for p in fresh if p.get(f"{part}_open") is not None), None)
        if src and src.get(f"{part}_total") is None:
            out.pop(f"{part}_total", None)
    out["open"] = None if "lifts_open" not in out else out["lifts_open"] > 0
    return out


# ------------------------------------------------------------ the second opinion: our own snow analysis
def in_region(lat, lon) -> bool:
    w, s, e, n = snow.grids.REGION
    return w <= lon <= e and s <= lat <= n


def independent(rs: list[dict]) -> dict[str, dict]:
    """Snowfall and depth at the top and bottom of the lifts, from the Ski tab's data. Only northern Vermont and New Hampshire."""
    pts, who = [], []
    for r in rs:
        for part, p in (("top", r.get("top")), ("base", {"lat": r["lat"], "lon": r["lon"], "m": r["base_m"]})):
            if p and in_region(p["lat"], p["lon"]):
                pts.append((p["lat"], p["lon"], p["m"]))
                who.append((r["id"], part))
    if not pts:
        return {}
    f = snow.fields(pts, ["snow24_cm", "snow48_cm", "snow72_cm", "season_cm", "depth_est_cm"])
    out: dict[str, dict] = {}
    for i, (rid, part) in enumerate(who):
        out.setdefault(rid, {})[part] = {k: snow._round(v[i]) for k, v in f.items()}
    return out


def weather(r: dict) -> dict | None:
    """Model weather at the top of the lifts: works everywhere, also where the analysis has no data."""
    p = r.get("top") or {"lat": r["lat"], "lon": r["lon"], "m": r["base_m"]}
    got = snow.weather_at(p["lat"], p["lon"], p["m"])
    if got is None:
        return None
    d, w, n = got
    i = min(n, len(w["time"]) - 1)
    past = lambda h: snow._round(np.nansum(w["snow"][max(0, n - h):n]))
    return {"elev": p["m"], "fetched": d["fetched"], "now": {k: snow._round(w[k][i]) for k in ("temp", "wind", "gust", "dir")},
            "past24_cm": past(24), "past48_cm": past(48), "days": [x for x in point.daily(w, d["offset"], n) if x["forecast"]][:6]}


# ------------------------------------------------------------ the list
_state: dict = {"at": 0.0, "built": None, "reports": {}, "analysis": {}, "busy": False}
_lock = threading.Lock()


def rebuild():
    """Reports appear one by one, so a slow site only delays its own line."""
    now = time.time()
    try:
        try:
            _state["analysis"] = independent(list(RESORTS.values()))
        except Exception as e:
            log.warning("resorts, snow analysis: %s", e)
            _state["analysis"] = {}
        assoc = associations(now)

        def one(r):
            _state["reports"][r["id"]] = [x for x in (own_report(r, now), assoc_report(r, assoc, now)) if x]
        with ThreadPoolExecutor(5) as pool:
            list(pool.map(one, RESORTS.values()))
        _state["built"] = time.time()
        missed = any(p.get("error") == UNREACHABLE for ps in _state["reports"].values() for p in ps)
        _state["at"] = time.time() - (REFRESH - 900 if missed else 0)   # sooner again for sites that didn't answer; the rest is cached
    except Exception:
        log.exception("resorts")
        _state["at"] = time.time() - REFRESH + 300   # try again in 5 minutes
    finally:
        _state["busy"] = False


def wake():
    """Start a refresh if the list is old. Answers at once; the page asks again while it runs."""
    with _lock:
        if not _state["busy"] and time.time() - _state["at"] > REFRESH:
            _state["busy"] = True
            threading.Thread(target=rebuild, daemon=True, name="resorts").start()


def brief(r: dict) -> dict:
    reports = [aged(p, time.time()) if not p.get("error") else p for p in _state["reports"].get(r["id"], [])]   # age goes on between refreshes
    return {k: r[k] for k in ("id", "name", "state", "size", "lat", "lon")} | {
        "today": summary(reports), "readable": bool(r.get("live") or r.get("assoc")), "reports": reports, "analysis": _state["analysis"].get(r["id"]),
        "uphill_rule": (r.get("uphill") or {}).get("allowed", "unknown"), "cams": 0 if PUBLIC else len(r.get("cams", []))}


@router.get("")
def listing():
    wake()
    i = snow.field_info()
    return JSONResponse({"updated": _state["built"], "refreshing": _state["busy"], "checked": DATA["checked"], "resorts": [brief(r) for r in RESORTS.values()],
                         "analysis_info": {k: i.get(k) for k in ("snow24_cm", "snow48_cm", "depth_est_cm", "season_cm")}, "summit_cams": {**DATA["summit_cams"], **({"cams": []} if PUBLIC else {})}},
                        headers={"Cache-Control": "no-cache"})


def known(rid: str) -> dict:
    if rid not in RESORTS:
        raise HTTPException(404, "No such resort")
    return RESORTS[rid]


@router.get("/{rid}")
def detail(rid: str):
    r = known(rid)
    wake()
    try:
        w = weather(r)
    except Exception as e:
        log.warning("resorts, weather %s: %s", rid, e)
        w = None
    i = snow.field_info()
    # the public map only links to the cam pages: showing the pictures takes each owner's permission
    road_cams = [] if PUBLIC else [{"label": label, "url": f"api/resorts/{rid}/road/{n}.jpg"} for n, (_, _, label) in enumerate(r.get("roads", []))]
    static = {k: v for k, v in r.items() if k not in ("live", "assoc", "roads", "cams")}
    return JSONResponse(static | brief(r) | {"cams": [] if PUBLIC else r.get("cams", []), "road_cams": road_cams, "weather": w, "in_region": in_region(r["lat"], r["lon"]),
                        "elevations": DATA["elevations"], "refreshing": _state["busy"], "analysis_info": {k: i.get(k) for k in ("snow24_cm", "snow48_cm", "depth_est_cm", "season_cm")}},
                        headers={"Cache-Control": "no-cache"})


@router.get("/{rid}/roads")
def nearby_roads(rid: str):
    r = known(rid)
    return JSONResponse(roads.near((r["lat"], r["lon"])), headers={"Cache-Control": "max-age=300"})


@router.get("/{rid}/road/{n}.jpg")
def road_picture(rid: str, n: int):
    cams = [] if PUBLIC else known(rid).get("roads", [])
    if not 0 <= n < len(cams):
        raise HTTPException(404, "No such camera")
    net, cam, _ = cams[n]
    try:
        got = roads.picture(net, cam, {c[1] for x in RESORTS.values() for c in x.get("roads", [])})
    except Exception as e:
        log.warning("road camera %s: %s", cam, e)
        raise HTTPException(503, "New England 511 did not answer") from e
    if got is None:
        raise HTTPException(404, "This camera has no picture right now")
    return Response(got[0], media_type="image/jpeg", headers={"Cache-Control": "max-age=600", "X-Content-Type-Options": "nosniff", "X-Fetched": str(round(got[1]))})
