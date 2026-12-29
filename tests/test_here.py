"""What's here: every part from monkeypatched sources. One failing part must not break the rest; outside the data gives nulls."""
import math

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import here as H
from app.features import land, snow, spots, terrain

LAT, LON = 44.3145, -72.8832     # the summit of Camel's Hump (public place)


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(H.router, prefix="/api")
    return TestClient(app)


@pytest.fixture
def sources(monkeypatch):
    """Every local source replaced by a small made-up answer."""
    monkeypatch.setattr(terrain, "describe", lambda lat, lon, day=None: {
        "elevation_m": 958.3, "slope_deg": 33.0, "aspect_deg": 131, "aspect": "SE", "sunrise_flat": "07:21",
        "sunset_flat": "16:13", "sun_hours": 7.8})
    monkeypatch.setattr(H.L, "sample_points", lambda lats, lons, layers=None: {
        "forest_type": np.array([3.0]), "canopy": np.array([100.0]), "canopy_height": np.array([11.0]),
        "openness": np.array([0.12]), "openness_src": np.array([1.0])})
    monkeypatch.setattr(land, "owner", lambda lat, lon: {"access": 1, "access_label": "Public land, open",
                                                         "units": [{"name": "Test State Forest"}]})
    monkeypatch.setattr(land, "notices", lambda lat, lon: [{"kind": "natural_area", "name": "Test Natural Area", "note": "No cutting."}])
    monkeypatch.setattr(land, "nearest_parking", lambda lat, lon, **k: [{"name": "Test lot", "lat": 44.30, "lon": -72.90, "distance_m": 2237.4}])
    monkeypatch.setattr(land, "nearest", lambda layer, lat, lon, **k: [{"name": "Test trail", "distance_m": 78.2, "lat": lat, "lon": lon}])
    monkeypatch.setattr(snow, "fields", lambda pts, names=None: {
        "depth_est_cm": np.array([1.9]), "snow72_cm": np.array([0.5]), "fc48_cm": np.array([2.1])})
    monkeypatch.setattr(snow, "field_info", lambda: {"depth_est_cm": {"valid_to": "2026-12-16T06:00Z"}})
    monkeypatch.setattr(spots, "base", lambda: {"spots": []})


def test_every_part_present(client, sources):
    r = client.get("/api/here", params={"lat": LAT, "lon": LON})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"terrain", "forest", "land", "notices", "parking", "trail", "snow", "ski_line", "water"}
    assert body["terrain"]["aspect"] == "SE" and body["terrain"]["sunrise"] == "07:21"
    assert body["forest"]["openness_from"] == "lidar" and body["forest"]["type"] == "Softwood"
    assert body["land"] == {"access": 1, "access_label": "Public land, open", "name": "Test State Forest"}
    assert body["parking"]["distance_m"] == 2237
    assert body["trail"]["distance_m"] == 78
    assert body["snow"] == {"depth_cm": 1.9, "since_cm": None, "snow72_cm": 0.5, "fc48_cm": 2.1, "as_of": "2026-12-16T06:00Z"}
    assert body["ski_line"] is None
    assert body["notices"][0]["kind"] == "natural_area"


def test_one_failing_part_does_not_break_the_rest(client, sources, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("raster missing")
    monkeypatch.setattr(terrain, "describe", boom)
    monkeypatch.setattr(snow, "fields", boom)
    body = client.get("/api/here", params={"lat": LAT, "lon": LON}).json()
    assert body["terrain"] is None and body["snow"] is None
    assert body["forest"]["type"] == "Softwood"
    assert body["land"]["access"] == 1
    assert body["parking"]["name"] == "Test lot"
    assert body["trail"]["name"] == "Test trail"


def test_notices_failure_is_null_not_empty(client, sources, monkeypatch):
    monkeypatch.setattr(land, "notices", lambda *a: 1 / 0)
    body = client.get("/api/here", params={"lat": LAT, "lon": LON}).json()
    assert body["notices"] is None
    assert body["forest"] is not None


def test_outside_the_data_gives_nulls(client, monkeypatch):
    monkeypatch.setattr(terrain, "describe", lambda *a, **k: None)
    monkeypatch.setattr(H.L, "sample_points", lambda lats, lons, layers=None: {k: np.array([np.nan]) for k in layers})
    monkeypatch.setattr(land, "owner", lambda lat, lon: {"access": None, "access_label": "No land records here", "units": []})
    monkeypatch.setattr(land, "notices", lambda lat, lon: [])
    monkeypatch.setattr(land, "nearest_parking", lambda *a, **k: [])
    monkeypatch.setattr(land, "nearest", lambda *a, **k: [])
    monkeypatch.setattr(snow, "fields", lambda pts, names=None: {n: np.array([np.nan]) for n in names})
    monkeypatch.setattr(snow, "field_info", lambda: {})
    monkeypatch.setattr(spots, "base", lambda: {"spots": []})
    body = client.get("/api/here", params={"lat": 40.0, "lon": -100.0}).json()
    assert body == {"terrain": None, "forest": None, "land": None, "notices": [], "parking": None, "trail": None,
                    "snow": None, "ski_line": None, "water": None}


@pytest.mark.parametrize("params", [
    {"lat": 91, "lon": LON}, {"lat": -91, "lon": LON}, {"lat": LAT, "lon": 181}, {"lat": LAT, "lon": -200},
    {"lat": "nan", "lon": LON}, {"lat": LAT, "lon": "inf"}, {"lat": "north", "lon": LON}, {"lon": LON},
])
def test_nonsense_coordinates_are_422(client, params):
    assert client.get("/api/here", params=params).status_code == 422


def _line(lat, lon, dlat_m, dlon_m):
    """A two-point ski line starting at (lat, lon) and running dlat_m north and dlon_m east, as [lon, lat] pairs."""
    return [[lon, lat], [lon + dlon_m / 79_600, lat + dlat_m / 111_200]]


def test_ski_line_within_300_m_is_found(client, sources, monkeypatch):
    line = _line(LAT, LON + 0.0028, 400, 0)          # runs north, about 220 m east of the summit
    monkeypatch.setattr(spots, "base", lambda: {"spots": [
        {"id": "far", "name": "Far line", "line": _line(LAT + 0.02, LON, 300, 0)},
        {"id": "near", "name": "Near line", "line": line},
    ]})
    k = H._ski_line(LAT, LON)
    assert k["id"] == "near" and k["name"] == "Near line"
    assert 215 <= k["distance_m"] <= 230


def test_ski_line_beyond_300_m_is_none(client, sources, monkeypatch):
    monkeypatch.setattr(spots, "base", lambda: {"spots": [{"id": "x", "name": "Away", "line": _line(LAT, LON + 0.0060, 300, 0)}]})
    assert H._ski_line(LAT, LON) is None
    body = client.get("/api/here", params={"lat": LAT, "lon": LON}).json()
    assert body["ski_line"] is None


def test_ski_line_nearest_point_is_on_the_segment(monkeypatch):
    # a long segment: the closest point is its middle, not a vertex
    seg = [[LON - 0.002, LAT], [LON + 0.002, LAT]]
    off = 200 / 111_200
    monkeypatch.setattr(spots, "base", lambda: {"spots": [{"id": "s", "name": "Ridge", "line": [[p[0], p[1] + off] for p in seg]}]})
    k = H._ski_line(LAT, LON)
    assert k["id"] == "s" and abs(k["distance_m"] - 200) <= 3


def test_steepness_passes_through(client, sources, monkeypatch):
    monkeypatch.setattr(terrain, "describe", lambda *a, **k: {"elevation_m": 1200.0, "slope_deg": math.nan, "aspect_deg": None,
                                                             "aspect": None, "sunrise_flat": "07:00", "sunset_flat": "16:00", "sun_hours": 0.0})
    body = client.get("/api/here", params={"lat": LAT, "lon": LON}).json()
    assert body["terrain"]["slope_deg"] is None and body["terrain"]["aspect"] is None


def test_water_under_the_finger(client, sources, monkeypatch):
    asked = []
    def nearest(layer, lat, lon, kinds=None, radius=8000, **k):
        asked.append((layer, kinds, radius))
        return [{"name": "Winooski River", "kind": "river", "distance_m": 12.4, "lat": lat, "lon": lon}] if layer == "stream" else []
    monkeypatch.setattr(land, "nearest", nearest)
    assert client.get("/api/here", params={"lat": LAT, "lon": LON}).json()["water"] is None       # no reach: not asked
    w = client.get("/api/here", params={"lat": LAT, "lon": LON, "reach": 40, "streams": "false"}).json()["water"]
    assert w["name"] == "Winooski River" and w["kind"] == "river" and w["distance_m"] == 12
    assert ("stream", ("river",), 40.0) in asked
