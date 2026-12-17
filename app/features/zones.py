"""Known backcountry ski zones: sanctioned glades, old CCC ski trails and ravines in northern Vermont and New Hampshire.

  GET /api/zones          {checked, credit, zones: [summary, best known first]}  summaries carry the lines for the map
  GET /api/zones/{id}     one zone with its lines ([[lon, lat], ...] from OpenStreetMap) and everything on its card

The facts in zones.json were read by hand from each group's or agency's own page (see "source" and "checked"); the lines are
OpenStreetMap's. Nothing here says a slope is safe. Zones in avalanche terrain carry "avalanche" with a forecast or advice link.

Your own places: if DATA_DIR/my_zones.json exists ({"zones": [...]}, same fields), they are shown too, marked "mine". That file is
personal (notes from your own guidebooks, say): it lives with your saved routes, never in this repository.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/zones")
FILE = Path(__file__).with_name("zones.json")
MINE = Path(os.getenv("DATA_DIR") or Path(os.getenv("CACHE_DIR", "./cache")) / ".." / "userdata") / "my_zones.json"
SUMMARY = ("id", "name", "kind", "state", "area", "lat", "lon", "where", "vertical_m", "vertical_from", "status", "organisation", "confidence", "avalanche", "in_region", "mine")


@lru_cache(1)
def _load(stamp: int, mine_stamp: int) -> dict:
    d = json.loads(FILE.read_text())
    if mine_stamp:
        try:
            d["zones"] = d["zones"] + [{"links": [], "rules": [], "lines": [], "up_lines": [], **z, "mine": True} for z in json.loads(MINE.read_text())["zones"]]
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"zones: {MINE} skipped ({e})")
    ids = [z["id"] for z in d["zones"]]
    if len(ids) != len(set(ids)):
        raise ValueError("zones.json: duplicate ids")
    return {"checked": d["checked"], "credit": d["lines_credit"], "zones": d["zones"], "by_id": {z["id"]: z for z in d["zones"]}}


def data() -> dict:
    return _load(FILE.stat().st_mtime_ns, MINE.stat().st_mtime_ns if MINE.exists() else 0)


def summary(z: dict) -> dict:
    s = {k: z.get(k) for k in SUMMARY}
    s["path"] = [l["coords"] for l in z["lines"]]     # already simplified to about 5 m: the whole region is under 100 kB
    s["parking"] = z["parking"]
    return s


@router.get("")
def zones():
    d = data()
    order = {"high": 0, "medium": 1, "low": 2}
    rows = sorted(d["zones"], key=lambda z: (z["status"] != "open", order.get(z["confidence"], 3), z["name"]))
    return JSONResponse({"checked": d["checked"], "credit": d["credit"], "zones": [summary(z) for z in rows]}, headers={"Cache-Control": "private, max-age=300"})


@router.get("/{zone_id}")
def zone(zone_id: str):
    z = data()["by_id"].get(zone_id)
    if not z:
        raise HTTPException(404, "No such zone")
    return JSONResponse({**z, "credit": data()["credit"]}, headers={"Cache-Control": "private, max-age=300"})
