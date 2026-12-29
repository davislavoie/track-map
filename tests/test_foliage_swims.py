"""Fall foliage dates, and swimming spots with river levels."""
import json
from datetime import datetime, timezone

import numpy as np
import pytest

from app.features import foliage as F
from app.features import swims as W


def test_peak_day_matches_the_mansfield_record():
    # (group, feet, recorded day): Vermont FPR 2023 report, table 1, long-term averages
    for group, feet, day in (("maple", 1400, 287), ("maple", 2200, 278), ("birch", 1400, 285), ("birch", 2200, 276), ("birch", 2600, 272.5)):
        p = F.peak_day(np.array(F.trees.CLASSES.index(group) + 1), np.array(feet * .3048), 44.53)
        assert abs(float(p) - day) <= 2.5, (group, feet, float(p))
    up, south = (float(F.peak_day(np.array(1), np.array(e), la)) for e, la in ((900., 44.53), (427., 43.0)))
    assert up < 286 < south


def test_conifers_and_no_trees_do_not_turn():
    v = F.peak_day(np.array([0, F.trees.CLASSES.index("conifer") + 1]), np.array([500., 500.]), 44.5)
    assert np.isnan(v).all() and not F.stage(280 - v).any()


def test_stages_cover_every_day_once():
    names = [F.STAGES[i - 1][0] for i in F.stage(np.array([-40., -14, -10, -5, 0, 4.9, 5, 20]))]
    assert names == ["Green", "First color", "First color", "Good color", "Usual peak", "Usual peak", "Past peak", "Leaves down"]


@pytest.mark.parametrize("tags,kind", [
    ({"name": "Warren Falls", "waterway": "waterfall"}, "fall"), ({"name": "Pond Beach", "natural": "beach"}, "beach"), ({"name": "Rock Swimming Hole", "tourism": "attraction"}, "swim"),
    ({"name": "Lake Beach", "natural": "beach", "access": "private"}, None), ({"name": "Swimming Hole Drive", "highway": "residential"}, None), ({"name": "The Swimming Hole", "building": "yes"}, None),
    ({"name": "Private Swimming Area (pay For Use)", "sport": "swimming"}, None), ({"name": "Town pool", "leisure": "swimming_pool"}, None)])
def test_which_places_are_kept(tags, kind):
    assert W.keep(tags) == kind


def test_public_spots_come_through_without_openstreetmap(monkeypatch):
    def down(q):
        raise OSError("no server")
    monkeypatch.setattr(W.shelters, "_overpass", down)
    d = W.api_spots()
    assert d["partial"] and len(d["spots"]) >= 20 and all(s["url"].startswith("https://vermontriverconservancy.org/") for s in d["spots"])


def test_the_same_place_is_shown_once(monkeypatch):
    own = json.loads(W.CURATED.read_text())["swims"][0]
    monkeypatch.setattr(W.shelters, "_overpass", lambda q: [("node", 1, {"name": own["name"], "natural": "beach"}, own["lat"] + .002, own["lon"]), ("node", 2, {"name": "Elsewhere", "natural": "beach"}, 44.0, -72.0)])
    assert [s["name"] for s in W.spots()].count(own["name"]) == 1 and W.spots()[-1]["name"] == "Elsewhere"


G = [{"id": "a", "name": "LITTLE BROOK AT X", "lat": 44.0, "lon": -72.01}, {"id": "b", "name": "WHITE RIVER AT Y", "lat": 44.1, "lon": -72.1}]


def test_the_gauge_on_the_same_river_wins():
    assert W.pick(44.0, -72.0, "White River", G)[0]["id"] == "b" and W.pick(44.0, -72.0, "White River", G)[2]
    g, _, same = W.pick(44.0, -72.0, "", G)
    assert g["id"] == "a" and not same and W.pick(42.8, -71.0, "White River", G) is None


def test_levels():
    p = {"25": 100., "75": 300., "90": 600.}
    assert [W.level(v, p) for v in (50, 200, 500, 900)] == ["low", "normal", "high", "very high"]


def test_old_and_frozen_gauges_are_left_out(monkeypatch):
    now = datetime(2026, 7, 1, 12, tzinfo=timezone.utc)
    f = lambda i, t, v: {"properties": {"monitoring_location_id": i, "time": t, "value": v}, "geometry": {"coordinates": [-72, 44]}}
    def items(c, ttl, **q):
        if c == "monitoring-locations":
            return [{"id": i, "properties": {"monitoring_location_name": i}} for i in "abc"]
        return [f("a", "2026-07-01T11:30:00+00:00", "20"), f("b", "1992-04-05T04:59:45+00:00", "20"), f("c", "2026-07-01T11:30:00+00:00", "Ice")] if q["parameter_code"] == "00060" else []
    monkeypatch.setattr(W, "_items", items)
    assert [g["id"] for g in W.gauges(now)] == ["a"]


def test_a_spot_without_its_river_gets_the_one_it_is_on(monkeypatch):
    from app.features import land
    monkeypatch.setattr(land, "nearest", lambda layer, lat, lon, **k: [{"name": None}, {"name": "White River"}])
    monkeypatch.setattr(W, "gauges", lambda now: G)
    monkeypatch.setattr(W, "usual", lambda g, d: None)
    assert W.api_water(44.0, -72.0, "")["same_river"]
    monkeypatch.setattr(land, "nearest", lambda *a, **k: 1 / 0)
    assert not W.api_water(44.0, -72.0, "")["same_river"]       # no land data: the nearest gauge, not an error
