"""Route planner. BRouter is replaced by a fake; set BROUTER_LIVE=1 to also check real trails against published numbers."""
import json
import math
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import routes as R

A, B, C = {"lat": 44.0, "lon": -72.0}, {"lat": 44.01, "lon": -72.0}, {"lat": 44.02, "lon": -72.0}
BODY = {"name": "Test", "profile": "hike", "points": [A, B]}


class Reply:
    def __init__(self, body=None, status=200, text=""):
        self.status_code, self.text, self._body = status, text, body

    def json(self):
        return self._body


def fake_brouter(url, params=None, timeout=None):
    """A trail straight north-south, 11 m east of where you tap, climbing 100 m per 0.01 degree."""
    if params is None:
        return Reply()
    a, b = ([float(x) for x in p.split(",")] for p in params["lonlats"].split("|"))
    if a[0] > -71:
        return Reply(status=400, text="datafile W70_N40.rd5 not found")
    off = 0.01 if a[0] < -73 else 0.00014
    coords = [[a[0] + off, a[1] + (b[1] - a[1]) * k / 10, 300 + (a[1] + (b[1] - a[1]) * k / 10 - 44) * 10000] for k in range(11)]
    m = abs(b[1] - a[1]) * 111195
    return Reply({"features": [{"properties": {"messages": [["Distance", "WayTags"], [str(round(m / 4)), "highway=path surface=dirt"],
                                                            [str(round(m * 3 / 4)), "highway=path"]]},
                                "geometry": {"coordinates": coords}}]})


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "DATA_DIR", tmp_path / "userdata")
    monkeypatch.setattr(R, "dem", R.Dem(tmp_path / "none.tif"))
    monkeypatch.setattr(R.requests, "get", fake_brouter)
    R._legs.clear()
    app = FastAPI()
    app.include_router(R.router, prefix="/api")
    return TestClient(app)


# ------------------------------------------------------------ numbers

def test_climb_ignores_noise_and_counts_rolling_ground():
    u = np.arange(0, 1000.0)
    assert R.climb(100 + u / 10 + np.sin(u)) == pytest.approx((100, 0), abs=3)
    assert R.climb(np.array([0, 50, 20, 60, 10.0])) == (90, 80)
    assert R.climb(np.array([50, 0, 2, 0, 50.0])) == (50, 50)
    assert R.climb(np.zeros(5)) == (0, 0)


def test_smoothing_keeps_the_ends_and_a_steady_slope():
    d = np.linspace(0, 1000, 60)
    u, v, e = R.smooth(d, 100 + d * 0.3, 50)
    assert e == pytest.approx(100 + d * 0.3, abs=0.2)
    assert R.steepest(u, v, 50) == pytest.approx(0.3, abs=0.01)


def test_times_match_their_formulas():
    mile, u = 1609.344, np.linspace(0, 2 * 1609.344, 300)
    total = lambda p, v, gain: R.timing(p, u, v, gain)[1][-1]
    up = np.linspace(0, 609.6, 300)                                                 # 2 miles, 2,000 ft
    assert total("hike", up, 609.6) == pytest.approx(2 * 3600, rel=0.01)            # 1 h + 1 h
    assert total("run", np.zeros(300), 0) == pytest.approx(1200, rel=0.01)
    assert total("ski", up, 609.6) == pytest.approx((2 * mile / 1000 + 6.096) / 4 * 3600, rel=0.01)
    assert total("ski", up[::-1], 0) == pytest.approx((2 * mile / 1000 + 6.096) / 10 * 3600, rel=0.01)
    flat = 2 * mile / total("road", np.zeros(300), 0) * 3.6
    assert 27 < flat < 33                                                           # km/h at 150 W
    assert total("road", up, 609.6) > 2 * total("road", up[::-1], 0)


def test_surfaces():
    assert R.classify({"highway": "path", "surface": "ground"}) == "natural"
    assert R.classify({"highway": "residential", "surface": "asphalt"}) == "paved"
    assert [R.classify({"highway": h}) for h in ("path", "track", "tertiary")] == ["trail", "track", "road"]


# ------------------------------------------------------------ the plan

def test_plan_snaps_and_mixes_trail_and_straight(client):
    r = client.post("/api/routes/plan", json={"profile": "ski", "points": [A, B, {**C, "straight": True}]}).json()
    assert [(g["straight"], g["problem"]) for g in r["legs"]] == [(False, None), (True, None)]
    assert r["points"][1]["at"][0] == pytest.approx(-71.99986)      # moved onto the trail
    assert r["points"][2]["at"] == [-72.0, 44.02]                   # off-trail points stay where they are
    assert r["legs"][0]["end"] == r["legs"][1]["start"]
    assert r["stats"]["distance"] == pytest.approx(2224, abs=3)
    assert r["stats"]["gain"] is None and r["track"]["e"] is None and r["stats"]["time"] is None   # unknown, not invented
    assert {s["key"]: s["m"] for s in r["surfaces"]} == pytest.approx({"natural": 278, "trail": 834, "off": 1112}, abs=2)


def test_plan_numbers_from_the_router(client):
    s = client.post("/api/routes/plan", json=BODY).json()["stats"]
    assert (s["gain"], s["loss"]) == (pytest.approx(100, abs=2), 0)
    assert s["steepest"] == pytest.approx(0.09, abs=0.005)


def test_legs_that_cannot_be_routed_are_flagged_not_hidden(client):
    far = [{"lat": 44.0, "lon": -73.5}, {"lat": 44.01, "lon": -73.5}]        # the fake's trail is 800 m away here
    gone = [{"lat": 44.0, "lon": -70.5}, {"lat": 44.01, "lon": -70.5}]
    for pts, why in ((far, "within 656 ft (200 m)"), (gone, "outside the area")):
        leg = client.post("/api/routes/plan", json={"profile": "hike", "points": pts}).json()["legs"][0]
        assert leg["straight"] and why in leg["problem"]


def test_router_down(client, monkeypatch):
    def down(*a, **k):
        raise R.requests.ConnectionError("refused")
    monkeypatch.setattr(R.requests, "get", down)
    assert client.post("/api/routes/plan", json=BODY).status_code == 503
    assert client.post("/api/routes/plan", json={**BODY, "points": [A, {**B, "straight": True}]}).status_code == 200
    assert client.get("/api/routes/status").json() == {"router": False, "terrain": False}


def test_terrain_model(client, tmp_path, monkeypatch):
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin
    k = math.cos(math.radians(44.01))
    x0, y0, n = -8016000.0, 5474000.0, 1200
    cols = np.arange(n) * 10 * k                                             # true metres east
    z = np.broadcast_to(500 + cols * math.tan(math.radians(35)), (n, n)).astype("float32")
    f = tmp_path / "dem.tif"
    with rasterio.open(f, "w", driver="GTiff", width=n, height=n, count=1, dtype="float32", crs="EPSG:3857",
                       transform=from_origin(x0, y0, 10, 10), nodata=-9999) as d:
        d.write(z, 1)
    monkeypatch.setattr(R, "dem", R.Dem(f))
    pts = [{"lat": 44.01, "lon": -71.99}, {"lat": 44.01, "lon": -71.98, "straight": True}]
    r = client.post("/api/routes/plan", json={"profile": "ski", "points": pts}).json()
    s = r["stats"]
    assert r["elevation"] == "dem"
    assert s["terrain_max"] == pytest.approx(35, abs=1)                      # degrees on the ground, not on the mercator grid
    assert s["terrain_over30"] == pytest.approx(s["distance"], rel=0.01)
    assert s["gain"] / s["distance"] == pytest.approx(math.tan(math.radians(35)), rel=0.02)
    assert s["steepest"] == pytest.approx(0.70, abs=0.02)
    out = [{"lat": 43.0, "lon": -71.99}, {"lat": 43.0, "lon": -71.98, "straight": True}]
    assert client.post("/api/routes/plan", json={"profile": "ski", "points": out}).json()["elevation"] is None


# ------------------------------------------------------------ saving

def test_save_edit_duplicate_delete(client):
    r = client.post("/api/routes", json={**BODY, "name": "  Up \n the hill "})
    assert r.status_code == 201
    rid = r.json()["id"]
    assert r.json()["name"] == "Up the hill"
    assert client.put(f"/api/routes/{rid}", json={"name": "Renamed"}).json()["points"] == r.json()["points"]
    longer = client.put(f"/api/routes/{rid}", json={"points": [A, B, C]}).json()
    assert longer["name"] == "Renamed" and longer["stats"]["distance"] == pytest.approx(2224, abs=3)
    copy = client.post(f"/api/routes/{rid}/duplicate", headers={"Content-Type": "application/json"}).json()
    assert copy["name"] == "Renamed (copy)" and copy["id"] != rid
    assert client.request("DELETE", f"/api/routes/{rid}", headers={"Content-Type": "application/json"}).status_code == 200
    assert client.get(f"/api/routes/{rid}").status_code == 404
    left = client.get("/api/routes").json()
    assert [x["id"] for x in left] == [copy["id"]] and "points" not in left[0] and len(left[0]["line"]) >= 2


def test_deleted_routes_come_back(client):
    js = {"Content-Type": "application/json"}
    r = client.post("/api/routes", json=BODY).json()
    for _ in range(2):      # more than once
        client.request("DELETE", f"/api/routes/{r['id']}", headers=js)
        assert client.get("/api/routes").json() == []
        assert client.post(f"/api/routes/{r['id']}/restore", headers=js).json()["id"] == r["id"]
        assert client.get(f"/api/routes/{r['id']}").json() == r
    assert client.post("/api/routes/nope/restore", headers=js).status_code == 404
    assert client.post(f"/api/routes/{r['id']}/restore", headers=js).status_code == 200      # already there: nothing happens
    assert client.post(f"/api/routes/{r['id']}/restore", content="x", headers={"Content-Type": "text/plain"}).status_code == 415


def test_old_deleted_routes_are_dropped(client, monkeypatch):
    js = {"Content-Type": "application/json"}
    a, b = (client.post("/api/routes", json=BODY).json()["id"] for _ in range(2))
    client.request("DELETE", f"/api/routes/{a}", headers=js)
    now = R.time.time()
    monkeypatch.setattr(R.time, "time", lambda: now + 31 * 86400)
    client.request("DELETE", f"/api/routes/{b}", headers=js)
    assert client.post(f"/api/routes/{a}/restore", headers=js).status_code == 404
    assert client.post(f"/api/routes/{b}/restore", headers=js).status_code == 200


def test_point_names_are_kept(client):
    r = client.post("/api/routes", json={**BODY, "points": [{**A, "name": " Lot \n 4 "}, {**B, "name": ""}]}).json()
    assert r["points"] == [{**A, "straight": False, "name": "Lot 4"}, {**B, "straight": False}]


def test_slope_colors_match_the_map():
    terrain = pytest.importorskip("app.features.terrain")
    js = (Path(__file__).parent.parent / "static/features/_routes_logic.js").read_text()
    found = json.loads(js.split("export const SLOPES = ")[1].split(";")[0].replace("'", '"'))
    assert found == [list(c) for c in terrain.SLOPE_CLASSES]


@pytest.mark.parametrize("change", [
    {"points": [A]}, {"points": [A] * 501}, {"points": [A, {"lat": 91, "lon": 0}]}, {"points": [A, {"lat": 1}]},
    {"points": [A, {**B, "straight": "yes"}]}, {"profile": "../x"}, {"name": ""}, {"name": " \n "}, {"name": "x" * 500},
])
def test_bad_input_is_refused(client, change):
    assert client.post("/api/routes", json={**BODY, **change}).status_code == 422


def test_not_a_number_and_too_big(client):
    h = {"Content-Type": "application/json"}
    nan = '{"profile":"hike","points":[{"lat":NaN,"lon":1},{"lat":1,"lon":1}]}'
    assert client.post("/api/routes/plan", content=nan, headers=h).status_code == 422
    assert client.post("/api/routes/plan", content=b" " * (R.MAX_BODY + 1), headers=h).status_code == 413
    assert client.post("/api/routes/plan", content=(b" " * 50_000 for _ in range(9)), headers=h).status_code == 413   # no length given
    far = [{"lat": 40, "lon": -72}, {"lat": 44, "lon": -72, "straight": True}]
    assert client.post("/api/routes/plan", json={"profile": "hike", "points": far}).status_code == 422


def test_other_websites_cannot_change_anything(client):
    rid = client.post("/api/routes", json=BODY).json()["id"]
    js = {"Content-Type": "application/json"}
    for method, url in (("POST", "/api/routes"), ("PUT", f"/api/routes/{rid}"), ("DELETE", f"/api/routes/{rid}"),
                        ("POST", f"/api/routes/{rid}/duplicate"), ("POST", "/api/routes/plan"), ("POST", "/api/routes/import")):
        body = json.dumps(BODY)
        assert client.request(method, url, content=body, headers={"Content-Type": "text/plain"}).status_code == 415
        for bad in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"},
                    {"Host": "evil.example", "Origin": "http://evil.example"}):   # DNS rebinding: Origin and Host agree, Host is foreign
            assert client.request(method, url, content=body, headers={**js, **bad}).status_code == 403
    ok = client.post("/api/routes", json=BODY, headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"})
    assert ok.status_code == 201 and len(client.get("/api/routes").json()) == 2


# ------------------------------------------------------------ files

G = "{http://www.topografix.com/GPX/1/1}"


def test_gpx_round_trip(client):
    rid = client.post("/api/routes", json={**BODY, "name": "Up & <over>"}).json()["id"]
    r = client.get(f"/api/routes/{rid}/export.gpx")
    assert 'filename="up-over.gpx"' in r.headers["content-disposition"]
    root = ET.fromstring(r.text)
    assert root.find(f"{G}trk/{G}name").text == "Up & <over>"
    assert [w.find(f"{G}name").text for w in root.findall(f"{G}wpt")] == ["Start", "Finish"]
    assert root.find(f"{G}trk/{G}trkseg/{G}trkpt/{G}ele").text == "300.0"
    back = client.post("/api/routes/import", json={"gpx": r.text}).json()
    assert back["name"] == "Up & <over>" and back["profile"] == "hike"
    assert all(p["straight"] for p in back["points"][1:]) and len(back["points"]) == 2


def test_tcx(client):
    rid = client.post("/api/routes", json={**BODY, "name": "A name longer than fifteen"}).json()["id"]
    T = "{http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2}"
    c = ET.fromstring(client.get(f"/api/routes/{rid}/export.tcx").text).find(f"{T}Courses/{T}Course")
    assert len(c.find(f"{T}Name").text) <= 15
    times = [t.text for t in c.iter(f"{T}Time")]
    assert times == sorted(times) and times[0] < times[-1]


@pytest.mark.parametrize("text", [
    "", "not xml", "<kml/>", "<gpx></gpx>", '<gpx><trk><trkseg><trkpt lat="1" lon="1"/></trkseg></trk></gpx>',
    '<!DOCTYPE x [<!ENTITY a "b">]><gpx/>', '<gpx><trk><trkseg><trkpt lat="nan" lon="1"/><trkpt lat="1"/></trkseg></trk></gpx>',
])
def test_bad_gpx(client, text):
    assert client.post("/api/routes/import", json={"gpx": text}).status_code == 422


def test_import_picks_the_longest_track_and_thins_it():
    seg = lambda n: "".join(f'<trkpt lat="{44 + i * 1e-4}" lon="{-72 + math.sin(i / 9) * 1e-3}"/>' for i in range(n))
    got = R.parse_gpx(f'<?xml version="1.0" encoding="UTF-8"?><gpx xmlns="http://www.topografix.com/GPX/1/0"><trk><trkseg>{seg(5)}</trkseg></trk>'
                      f'<trk><name>Long</name><type>Trail Running</type><trkseg>{seg(3000)}</trkseg><trkseg>{seg(3000)}</trkseg></trk></gpx>')
    assert (got["name"], got["profile"], got["tracks"], got["original_points"]) == ("Long", "run", 2, 6000)
    assert 2 < len(got["points"]) <= R.IMPORT_POINTS


# ------------------------------------------------------------ the front end's half, and the real thing

@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_planner_logic_in_js():
    r = subprocess.run(["node", str(Path(__file__).with_name("test_routes.mjs"))], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(not os.getenv("BROUTER_LIVE"), reason="set BROUTER_LIVE=1 with BRouter running")
@pytest.mark.parametrize("profile,points,miles,feet", [
    ("hike", [(44.3163, -72.8494), (44.3195, -72.8863)], 3.1, 2583),   # Monroe Trail to Camel's Hump (Green Mountain Club)
    ("hike", [(44.5369, -72.7908), (44.5439, -72.8143)], 2.3, 2700),   # Long Trail, Route 108 to the Chin
    ("road", [(44.4663, -72.6863), (44.5062, -72.7588)], 5.5, None),   # Stowe Recreation Path (Green Mountain Club)
])
def test_real_trails(profile, points, miles, feet):
    s = R.make_plan(profile, [{"lat": a, "lon": b, "straight": False} for a, b in points])["stats"]
    assert s["distance"] / 1609.344 == pytest.approx(miles, rel=0.08)
    if feet:
        assert s["gain"] * 3.28084 == pytest.approx(feet, rel=0.08)
