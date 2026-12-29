"""Swimming spots and waterfalls, and how high the rivers are right now.

  GET /api/swims                            {spots: [{name, lat, lon, kind: swim | beach | fall, ...}]}
  GET /api/swims/water?lat=&lon=&river=     the river gauge that tells most about a spot: flow now against what is normal for the date

swims.json     places with public access looked after by the Vermont River Conservancy (each links to its page: rules, parking, hazards)
OpenStreetMap  named beaches, swimming spots and waterfalls, without those marked private. Asked for once a month (Overpass)
USGS           river gauges every 15 minutes, and the usual flows for each day of the year (api.waterdata.usgs.gov)
"""
from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from .. import fetch
from . import shelters

log = logging.getLogger("track-map")
router = APIRouter(prefix="/swims")
CURATED = Path(__file__).with_name("swims.json")
USGS = "https://api.waterdata.usgs.gov"
S, W, N, E = shelters.BOX
QUERY = f"""[out:json][timeout:120];
(nwr["waterway"="waterfall"]["name"]({S},{W},{N},{E});
 nwr["natural"="beach"]["name"]({S},{W},{N},{E});
 nwr["leisure"~"^(swimming_area|bathing_place)$"]["name"]({S},{W},{N},{E});
 nwr["name"~"swimming hole|swim hole|swimhole",i]({S},{W},{N},{E}););
out center tags;"""
CLOSED = {"private", "no", "residents", "permit", "customers", "members"}
FAR_KM, SAME_RIVER_KM, OLD_H = 25, 40, 6
RIVER_M = 150   # a spot this close to a named river or stream is on it


# ------------------------------------------------------------ the places
def keep(t: dict) -> str | None:
    """swim, beach or fall, or None for pools, clubs, streets and private water."""
    if t.get("access") in CLOSED or "highway" in t or "building" in t or "piste:type" in t or t.get("leisure") in ("swimming_pool", "sports_centre", "fitness_centre"):
        return None
    if t.get("waterway") == "waterfall":
        return "fall"
    if re.search(r"private|members|residents|closed", t.get("name", ""), re.I) or t.get("fee") == "members":
        return None
    if re.search(r"swim", t.get("name", ""), re.I):
        return "swim"
    return "beach" if t.get("natural") == "beach" or t.get("leisure") in ("swimming_area", "bathing_place") else None


def _km(a, b, c, d) -> float:
    return 111.2 * math.hypot(a - c, (b - d) * math.cos(math.radians(a)))


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"\b(falls?|the|swimming hole|beach)\b", "", name.lower())).strip()


def spots() -> list[dict]:
    own = json.loads(CURATED.read_text())["swims"]
    out = [{**{k: v for k, v in s.items() if v}, "kind": "swim", "access": "public", "source": "Vermont River Conservancy"} for s in own]
    for kind, oid, t, lat, lon in shelters._overpass(QUERY):
        k = keep(t) if lat is not None and t.get("name") else None
        if not k or any(_km(lat, lon, o["lat"], o["lon"]) < (1.5 if _key(t["name"]) == _key(o["name"]) else .1) for o in out if (o["kind"] == "fall") == (k == "fall") or _key(t["name"]) == _key(o["name"])):
            continue
        more = {"height": t.get("height"), "note": t.get("description"), "fee": t.get("fee") if t.get("fee") not in (None, "no") else None, "nude": t.get("nudism") in ("designated", "yes") or None}
        out.append({"name": t["name"], "lat": round(lat, 5), "lon": round(lon, 5), "kind": k, "source": "OpenStreetMap", "url": f"https://www.openstreetmap.org/{kind}/{oid}", **{a: b for a, b in more.items() if b}})
    return out


@router.get("")
def api_spots():
    try:
        return {"spots": spots()}
    except OSError as e:      # no Overpass server answered, and there is no older copy
        log.warning("swims: %s", e)
        own = json.loads(CURATED.read_text())["swims"]
        return {"spots": [{**s, "kind": "swim", "access": "public", "source": "Vermont River Conservancy"} for s in own], "partial": True}


# ------------------------------------------------------------ the water
def _items(collection: str, ttl: float, **q) -> list[dict]:
    q = "&".join(f"{k}={v}" for k, v in q.items())
    return fetch.get_json(f"{USGS}/ogcapi/v0/collections/{collection}/items?f=json&bbox={W},{S},{E},{N}&limit=2000&{q}", ttl, timeout=40)["features"]


def gauges(now: datetime) -> list[dict]:
    """River gauges with a reading from the last hours: id, name, lat, lon, cfs, time, temp_c."""
    names = {f["id"]: f["properties"]["monitoring_location_name"] for f in _items("monitoring-locations", 30 * 86400, site_type_code="ST", properties="monitoring_location_name")}
    out: dict[str, dict] = {}
    for code in ("00060", "00010"):          # flow, then water temperature where it is measured
        for f in _items("latest-continuous", 900, parameter_code=code):
            p = f["properties"]
            i, t = p["monitoring_location_id"], datetime.fromisoformat(p["time"])
            try:
                v = float(p["value"])
            except (TypeError, ValueError):   # "Ice", equipment trouble
                continue
            if (now - t).total_seconds() > OLD_H * 3600 or i not in names:
                continue
            if code == "00060" and v >= 0:
                lon, lat = f["geometry"]["coordinates"][:2]
                out[i] = {"id": i, "name": names[i], "lat": lat, "lon": lon, "cfs": v, "time": p["time"]}
            elif code == "00010" and i in out:
                out[i]["temp_c"] = v
    return list(out.values())


def pick(lat: float, lon: float, river: str, all_: list[dict]) -> tuple[dict, float, bool] | None:
    """The nearest gauge on the same river, or else the nearest one at all."""
    near = sorted(((_km(lat, lon, g["lat"], g["lon"]), g) for g in all_), key=lambda x: x[0])
    first = river.split(",")[0].strip().lower()
    if first:
        for d, g in near:
            if d <= SAME_RIVER_KM and g["name"].lower().startswith(first + " "):
                return g, d, True
    return (near[0][1], near[0][0], False) if near and near[0][0] <= FAR_KM else None


def usual(gauge: str, day: str) -> dict[str, float] | None:
    """Flow percentiles for a day of the year ("07-15"), from all the years on record."""
    d = fetch.get_json(f"{USGS}/statistics/v0/observationNormals?monitoring_location_id={gauge}&parameter_code=00060&start_date={day}&end_date={day}&computation_type=percentile", 300 * 86400, timeout=40)
    for f in d.get("features", []):
        for s in f["properties"]["data"]:
            for v in s["values"]:
                if v.get("time_of_year") == day and v.get("sample_count", 0) >= 10:
                    return {k: float(x) for k, x in zip(v["percentiles"], v["values"])}
    return None


def level(cfs: float, p: dict[str, float]) -> str:
    return "low" if cfs < p["25"] else "normal" if cfs <= p["75"] else "high" if cfs <= p["90"] else "very high"


def _river_at(lat: float, lon: float) -> str:
    """The name of the river a spot is on, for spots that don't say (OpenStreetMap's falls and beaches). Empty when none is near."""
    try:
        from . import land
        w = land.nearest("stream", lat, lon, kinds=("river", "stream"), radius=RIVER_M, limit=3)
        return next((x["name"] for x in w if x.get("name")), "")
    except Exception as e:   # no land data: the nearest gauge will do
        log.warning("river at a spot: %s", e)
        return ""


@router.get("/water")
def api_water(lat: float = Query(ge=S, le=N), lon: float = Query(ge=W, le=E), river: str = Query("", max_length=80)):
    now = datetime.now(timezone.utc)
    river = river or _river_at(lat, lon)
    try:
        hit = pick(lat, lon, river, gauges(now))
    except Exception as e:
        log.warning("river gauges: %s", e)
        raise HTTPException(502, "The river gauges did not answer")
    if not hit:
        raise HTTPException(404, "No river gauge near here")
    g, km, same = hit
    try:
        p = usual(g["id"], f"{now:%m-%d}")
    except Exception as e:
        log.warning("usual river flow: %s", e)
        p = None
    return {**{k: g.get(k) for k in ("name", "cfs", "time", "temp_c")}, "km": round(km, 1), "same_river": same, "level": level(g["cfs"], p) if p and {"25", "75", "90"} <= p.keys() else None,
            "usual_cfs": p.get("50") if p else None, "url": f"https://waterdata.usgs.gov/monitoring-location/{g['id']}/"}
