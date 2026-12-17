"""Backcountry zones: the hand-made data file is complete and sane, and the API serves it."""
import json
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import zones as Z

DATA = json.loads(Z.FILE.read_text())
ALL = DATA["zones"]
KINDS = {"glade", "trail", "ravine"}


@pytest.fixture(scope="module")
def client():
    app = FastAPI()
    app.include_router(Z.router, prefix="/api")
    return TestClient(app)


def test_every_record_has_the_facts():
    assert len(ALL) >= 30
    assert len({z["id"] for z in ALL}) == len(ALL)
    for z in ALL:
        assert re.fullmatch(r"[a-z0-9-]+", z["id"]), z["id"]
        assert z["kind"] in KINDS and z["state"] in {"VT", "NH", "ME"}
        for k in ("name", "area", "what", "access", "organisation", "checked"):
            assert z[k], (z["id"], k)
        assert z["source"].startswith("https://"), z["id"]
        assert all(l["url"].startswith("https://") for l in z["links"]), z["id"]
        assert z["confidence"] in {"high", "medium", "low"}
        assert 42.5 < z["lat"] < 45.1 and -73.6 < z["lon"] < -70.5, z["id"]
        assert z["where"] == ("lines" if z["lines"] else "point")
        if z["where"] == "point":
            assert z["location_note"], f"{z['id']}: say why there are no lines"
        if z["parking"]:
            p = z["parking"]
            assert p["name"] and abs(p["lat"] - z["lat"]) < .1 and abs(p["lon"] - z["lon"]) < .1, z["id"]
        if z["vertical_m"]:
            assert 50 < z["vertical_m"] < 1000 and z["vertical_from"] in {"official", "terrain"}


def test_lines_are_from_openstreetmap_and_in_place():
    for z in ALL:
        for l in z["lines"] + z["up_lines"]:
            assert re.fullmatch(r"way/\d+", l["osm"])
            assert len(l["coords"]) >= 2
            for lon, lat in l["coords"]:
                assert abs(lat - z["lat"]) < .08 and abs(lon - z["lon"]) < .1, (z["id"], l["osm"])
    assert "OpenStreetMap" in DATA["lines_credit"]


def test_avalanche_terrain_says_so():
    by = {z["id"]: z for z in ALL}
    for i in ("tuckerman", "gulf-of-slides", "smugglers-notch", "baldface", "gulf-of-slides-trail"):
        a = by[i]["avalanche"]
        assert a and a["url"].startswith("https://"), i
    assert by["tuckerman"]["avalanche"]["level"] == "forecast"
    assert "mountwashingtonavalanchecenter.org" in by["tuckerman"]["avalanche"]["url"]
    assert not by["smugglers-notch"]["lines"], "no lines drawn in the notch, on purpose"
    for z in ALL:      # every zone whose mapped lines are often 30 degrees or steeper carries a warning
        if z["terrain"] and z["terrain"]["share_over_30"] >= .2:
            assert z["avalanche"], z["id"]


def test_members_only_zones_stay_vague():
    for z in ALL:
        if z["status"] == "members":
            assert not z["lines"] and not z["parking"]
            assert round(z["lat"], 2) == z["lat"] and round(z["lon"], 2) == z["lon"]


def test_wording_never_calls_anything_safe():
    text = json.dumps(ALL).lower()
    assert not re.search(r"\bsafe\b|\bsafely\b", text)


def test_api_list_and_one(client):
    r = client.get("/api/zones")
    assert r.status_code == 200
    d = r.json()
    assert d["checked"] and len(d["zones"]) == len(ALL)
    s = d["zones"][0]
    assert {"id", "name", "kind", "lat", "lon", "path", "parking", "avalanche"} <= s.keys()
    assert "rules" not in s       # the card's details come with the single zone
    assert [z["status"] for z in d["zones"]][-1] != "open" or all(z["status"] == "open" for z in d["zones"])
    one = client.get(f"/api/zones/{s['id']}").json()
    assert one["id"] == s["id"] and "rules" in one and "credit" in one
    assert client.get("/api/zones/nope").status_code == 404
