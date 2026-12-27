"""Shelters: lean-tos, camps, cabins and huts where you can spend the night, gathered from every source we could find.

  GET /api/shelters      every shelter: name, kind, 3 or 4 walls, capacity, and the sources it came from (with links)

No one list has them all, so several are merged (a shelter within 150 m of another, or 500 m with the same name, is one):
  shelters.json          checked by hand from club, park, hut and town pages and trail maps: the hard-to-find ones (each has its url)
  Green Mountain Club    the Long Trail shelters layer (3- or 4-sided, capacity, year built)
  ATC / NPS              Appalachian Trail shelters, AMC huts
  USFS                   White Mountain National Forest shelters and rental cabins
  OpenStreetMap          lean-tos and huts mapped by volunteers; shelters with no type count only if named like one or far from roads
Each source is downloaded at most once a week (app/fetch.py), and the last good copy is used when a service is down.
"""
from __future__ import annotations

import json
import logging
import math
import os
import pickle
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from .. import fetch

log = logging.getLogger("track-map")
router = APIRouter(prefix="/shelters")
TTL = 7 * 86400
BOX = (42.7, -73.6, 45.1, -70.9)      # south, west, north, east: Vermont and northern New Hampshire
CURATED = Path(__file__).with_name("shelters.json")
GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))

GMC = "https://services8.arcgis.com/kClE0vHJkIEmhQ53/arcgis/rest/services/OS_MASTER/FeatureServer/0"
ATC = "https://services1.arcgis.com/fBc8EJBxQRMcHlei/arcgis/rest/services/ANST_Facilities/FeatureServer/4"
USFS = "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_RecreationOpportunities_01/MapServer/0"
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
OSM_QUERY = f"""[out:json][timeout:120];
(nwr["amenity"="shelter"]({BOX[0]},{BOX[1]},{BOX[2]},{BOX[3]});
 nwr["tourism"~"^(wilderness_hut|alpine_hut)$"]({BOX[0]},{BOX[1]},{BOX[2]},{BOX[3]}););
out center tags;"""
SHELTERY = re.compile(r"lean.?to|shelter|\bcamp\b|\bhut\b|lodge|cabin", re.I)
RESORT = re.compile(r"base lodge|base area|clubhouse|restaurant|caf[eé]|\bbase$", re.I)   # ski-area lodges by the parking
WARM = re.compile(r"warming|patrol", re.I)   # warming and patrol huts: many on ski-area summits are left unlocked
SKIP_TYPES = {"gazebo", "picnic_shelter", "public_transport", "pavilion", "field_shelter", "tent", "pergola", "show_stage", "woodshed", "building"}


def _arcgis(layer: str, **params) -> list[dict]:
    """Every feature of an ArcGIS layer as attributes plus lat/lon (WGS84)."""
    q = {"where": "1=1", "outFields": "*", "outSR": 4326, "f": "json", "returnGeometry": "true", **params}
    feats = fetch.get_json(f"{layer}/query?{urlencode(q)}", TTL, timeout=60).get("features", [])
    return [{**f["attributes"], "_lat": f["geometry"]["y"], "_lon": f["geometry"]["x"]} for f in feats if f.get("geometry")]


def _feature_url(layer: str, oid) -> str:
    return f"{layer}/query?{urlencode({'objectIds': oid, 'outFields': '*', 'f': 'html'})}"


def _rec(name, lat, lon, kind, walls=None, source="", url="", **more) -> dict:
    return {"name": name or "Unnamed shelter", "lat": round(float(lat), 6), "lon": round(float(lon), 6), "kind": kind, "walls": walls,
            "sources": [{"name": source, "url": url}], **{k: v for k, v in more.items() if v not in (None, "")}}


def from_gmc() -> list[dict]:
    out = []
    for a in _arcgis(GMC):
        t = str(a.get("OSType") or "")
        if t.startswith("TS"):              # tent sites
            continue
        use, mgr = str(a.get("SHtype_Use") or ""), str(a.get("SHtype_Mgr") or "")
        walls = 3 if "3" in use else 4 if "4" in use else None
        kind = "lean-to" if walls == 3 or "lean" in mgr.lower() else "cabin" if walls == 4 or t[:2] in ("CA", "LO") else "shelter"
        out.append(_rec(a.get("Name"), a["_lat"], a["_lon"], kind, walls, "Green Mountain Club (shelter data)", _feature_url(GMC, a.get("OBJECTID") or a.get("FID")),
                        capacity=a.get("SH_cap") or None, built=a.get("Year_built") or None, operator="Green Mountain Club",
                        note="Caretaker in season" if str(a.get("Caretaker") or "").lower() in ("yes", "y", "1", "true") else None))
    return out


def from_atc() -> list[dict]:
    env = {"geometry": f"{BOX[1]},{BOX[0]},{BOX[3]},{BOX[2]}", "geometryType": "esriGeometryEnvelope", "inSR": 4326}
    out = []
    for a in _arcgis(ATC, **env):
        name = a.get("Name") or a.get("NAME") or a.get("FacilityName") or a.get("FAC_NAME")
        hut = bool(name and re.search(r"\bhut\b", name, re.I))
        out.append(_rec(name, a["_lat"], a["_lon"], "hut" if hut else "lean-to" if name and "lean" in name.lower() else "shelter",
                        4 if hut else None, "Appalachian Trail (ATC / NPS)", _feature_url(ATC, a.get("OBJECTID") or a.get("FID"))))
    return out


def from_usfs() -> list[dict]:
    out = []
    for a in _arcgis(USFS, where="forestname LIKE '%White Mountain%' OR forestname LIKE '%Green Mountain%'"):
        name = a.get("recareaname") or a.get("RECAREANAME") or ""
        if not re.search(r"shelter|cabin|lean.?to|\bhut\b|lodge", name, re.I):
            continue
        cabin = bool(re.search(r"cabin|lodge|\bhut\b", name, re.I))
        url = a.get("recareaurl") or a.get("RECAREAURL") or _feature_url(USFS, a.get("OBJECTID"))
        out.append(_rec(name, a["_lat"], a["_lon"], "cabin" if cabin else "lean-to", 4 if cabin else None, "US Forest Service", url,
                        operator=a.get("forestname")))
    return out


def osm_keep(tags: dict, far_from_road: bool | None) -> tuple[str, int | None] | None:
    """(kind, walls) for an OpenStreetMap feature worth showing, or None."""
    if tags.get("access") in ("private", "no") or tags.get("disused") == "yes":
        return None
    tour, st, name = tags.get("tourism"), tags.get("shelter_type"), tags.get("name", "")
    if RESORT.search(name):
        return None
    if WARM.search(name) or (st == "weather_shelter" and far_from_road):   # by a road, a "weather shelter" is a market roof or a bus stop
        return "warming", None
    if st == "weather_shelter":
        return None
    if tour == "alpine_hut":   # used loosely in Vermont (camps, sugar houses, summit huts): a staffed hut only when it says so
        return ("hut" if re.search(r"\bhut\b", name, re.I) else "cabin"), 4
    if tour == "wilderness_hut" or st == "basic_hut":
        return "cabin", 4
    if st == "lean_to":
        return "lean-to", 3
    if st == "rock_shelter":
        return "shelter", None
    if st in SKIP_TYPES or tags.get("amenity") != "shelter":
        return None
    named = bool(SHELTERY.search(tags.get("name", "")))
    return ("shelter", None) if named or far_from_road else None


def _overpass(query: str = OSM_QUERY) -> list[tuple]:
    """(osm type, id, tags, lat, lon) from the live Overpass API."""
    for i, base in enumerate(OVERPASS):   # volunteer servers: the next one when one is down or busy
        url = f"{base}?{urlencode({'data': query})}"
        try:
            els = json.loads(fetch.get(url, TTL, timeout=180))["elements"]
            return [(e["type"], e["id"], e.get("tags", {}), e.get("lat", e.get("center", {}).get("lat")), e.get("lon", e.get("center", {}).get("lon")))
                    for e in els]
        except Exception as e:
            log.info("overpass: %s: %s", base, e)
            fetch._path(url).unlink(missing_ok=True)   # a busy server answers with a page, not data: don't keep it for a week
    raise OSError("no Overpass server answered")


def _extract() -> list[tuple]:
    """The same from the land pipeline's OpenStreetMap extract (pipeline/land_osm.py), when Overpass won't answer."""
    p = GEO / "land" / "osm.pkl"
    with open(p, "rb") as f:
        feats = pickle.load(f)["features"]
    kinds = {"n": "node", "w": "way", "r": "relation"}
    return [(kinds.get(k, k), i, t, g.centroid.y, g.centroid.x) for k, i, t, g in feats
            if t.get("amenity") == "shelter" or t.get("tourism") in ("alpine_hut", "wilderness_hut")]


def from_osm() -> list[dict]:
    try:
        pts = _overpass()
    except OSError as e:
        log.warning("shelters: %s, using the OpenStreetMap extract", e)
        pts = _extract()
    pts = [p for p in pts if p[3] is not None]
    try:   # untyped shelters by a road are bus stops and picnic roofs
        from . import land
        road = land.sample_points([p[3] for p in pts], [p[4] for p in pts], ["road_distance"])["road_distance"]
    except Exception:
        road = [math.nan] * len(pts)
    out = []
    for (kind, oid, t, lat, lon), r in zip(pts, road):
        keep = osm_keep(t, None if math.isnan(r) else bool(r > 400))
        if keep:
            out.append(_rec(t.get("name"), lat, lon, *keep, "OpenStreetMap", f"https://www.openstreetmap.org/{kind}/{oid}",
                            operator=t.get("operator"), capacity=t.get("capacity"), note=t.get("description")))
    return out


def _curated() -> list[dict]:
    return json.loads(CURATED.read_text())["shelters"] if CURATED.exists() else []


def from_curated() -> list[dict]:
    return [s for s in _curated() if s.get("lat") is not None]


def place_unlocated(shelters: list[dict]) -> list[dict]:
    """Hand-checked shelters with no public location: their links go on a mapped shelter of the same name; the rest are listed."""
    by_key = {}
    for s in shelters:
        by_key.setdefault(_key(s["name"]), s)
    rest = []
    for u in (u for u in _curated() if u.get("lat") is None):
        hit = by_key.get(_key(u["name"])) if _key(u["name"]) else None
        if hit:
            hit["sources"] += [x for x in u["sources"] if x not in hit["sources"]]
            for f in ("operator", "access", "season", "note"):
                hit.setdefault(f, u.get(f))
        else:
            rest.append({k: u.get(k) for k in ("name", "kind", "operator", "access", "where", "note", "sources") if u.get(k)})
    return rest


# ---------------------------------------------------------------- one list
STOP = {"shelter", "lean", "to", "leanto", "camp", "lodge", "cabin", "hut", "the", "lean-to", "site", "tent", "mt", "mount"}


def _key(name: str) -> str:
    return " ".join(w for w in re.findall(r"[a-z0-9']+", (name or "").lower()) if w not in STOP)


def _metres(a, b) -> float:
    dy = (a["lat"] - b["lat"]) * 111320
    dx = (a["lon"] - b["lon"]) * 111320 * math.cos(math.radians(a["lat"]))
    return math.hypot(dx, dy)


def merge(groups: list[list[dict]]) -> list[dict]:
    """Earlier groups win on name and details; every source is kept. Same place: within 150 m, or 500 m with the same name.
    Points of one dataset are different shelters, but 3 or more within 150 m are a campground and shown as one."""
    out: list[dict] = []
    for group in groups:
        mine: list[dict] = []
        for s in group:
            ds = s["sources"][0]["name"]
            sib = next((o for o in mine if _metres(o, s) < 150), None)
            if sib is not None:                         # a neighbour in the same dataset: a campground
                sib.setdefault("sites", [sib["name"]]).append(s["name"])
                continue
            k = _key(s["name"])
            hit = next((o for o in out if all(x["name"] != ds for x in o["sources"])
                        and ((d := _metres(o, s)) < 150 or (d < 500 and k and k == _key(o["name"])))), None)
            if hit is None:
                hit = {**s, "sources": list(s["sources"])}
                out.append(hit)
            else:
                hit["sources"] += [x for x in s["sources"] if x not in hit["sources"]]
                for f, v in s.items():
                    if f not in ("sources", "lat", "lon") and hit.get(f) in (None, "", "Unnamed shelter", "shelter") and v not in (None, ""):
                        hit[f] = v
            mine.append(hit)
    for o in out:
        sites = o.pop("sites", None)
        if sites and len(sites) >= 3:
            o.update(campground=len(sites), note=f"Campground with {len(sites)} {o['kind']}s: {', '.join(sorted(set(sites)))[:300]}",
                     name=f"{o['name']} ({len(sites)} {o['kind']}s)" if len(o["sources"]) > 1 else f"Campground {o['kind']}s ({len(sites)})")
    return out


_lock = threading.Lock()
_cache: dict = {"at": 0, "data": None}


def build() -> dict:
    groups, failed = [], []
    for name, fn in (("hand-checked list", from_curated), ("Green Mountain Club", from_gmc), ("Appalachian Trail", from_atc),
                     ("US Forest Service", from_usfs), ("OpenStreetMap", from_osm)):
        try:
            groups.append(fn())
        except Exception as e:
            log.warning("shelters: %s: %s", name, e)
            failed.append(name)
    shelters = sorted(merge(groups), key=lambda s: (s["lat"], s["lon"]))
    for s in shelters:
        if WARM.search(s["name"]):
            s["kind"] = "warming"
    unlocated = place_unlocated(shelters)
    for i, s in enumerate(shelters):   # the page looks shelters up by id, as an index into this list
        s["id"] = i
    return {"shelters": shelters, "unlocated": unlocated, "missing_sources": failed, "built": int(time.time())}


def get() -> dict:
    with _lock:
        if _cache["data"] is None or time.time() - _cache["at"] > 3600:
            _cache.update(data=build(), at=time.time())
        return _cache["data"]


@router.get("")
def shelters():
    return JSONResponse(get(), headers={"Cache-Control": "max-age=3600"})


async def background():
    import asyncio
    try:
        await asyncio.to_thread(get)   # the first build downloads everything: do it before anyone asks
    except Exception as e:
        log.warning("shelters: %s", e)
