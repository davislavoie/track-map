"""Spot finder: scoring, filters and "skied before", on made-up lines (no real places)."""
import gzip
import json
import sys
import threading
import types
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import spots


def make(i, lat, lon, **kw):
    line = [[lon, lat - k * .0005] for k in range(20)]
    return {"id": f"s{i}", "name": kw.pop("name", "Test Hill, east side"), "peak": kw.pop("peak", f"P{i}"), "score": 100 - i, "top": 900., "bottom": 600., "drop": 300., "length": 1000.,
            "slope": [14., 18., 26.], "steep30": .02, "max_near": 31., "open": .8, "open_lo": .6, "thick": 0., "src": 1, "tree_q": .9, "hectares": 20., "aspect": 90., "solar": 1.,
            "sx": [0, 0, 0, 0, 0, 0, 15, 0], "forest": {"1": 1.}, "cut": None, "access": {"1": 1.}, "mapped": 0., "natural": 0., "trail": 0., "height": 15.,
            "parking": [{"name": "Lot", "lat": lat, "lon": lon, "distance_m": 1500}], "ski_line": None, "trail_top": None, "land": [], "line": line, "profile": [[0, 900], [1000, 600]], **kw}


@pytest.fixture
def client(tmp_path, monkeypatch):
    rows = [make(0, 44.5, -72.5), make(1, 44.6, -72.6, slope=[20., 25., 35.], trees={"groups": {"maple": .6, "birch": .3, "beech": 0, "conifer": .05}}), make(2, 44.7, -72.7, access={"4": 1.}), make(3, 44.8, -72.4, drop=130., trees={"groups": {"maple": .5, "birch": .2, "beech": 0, "conifer": .3}}),
            make(4, 44.9, -72.3, parking=[]), *[make(5 + k, 44.3 + k * .01, -72.2, peak="Same") for k in range(4)], make(9, 44.95, -72.1, steep30=.3), make(10, 44.96, -72.0, top=1500., height=float("nan"), parking=[{"name": "Lot", "lat": 44.96, "lon": -72.0, "distance_m": 900, "elev": float("nan")}]), make(11, 44.97, -71.9, top=1500., max_near=36.)]
    f = tmp_path / "spots.json.gz"
    f.write_bytes(gzip.compress(json.dumps({"spots": rows}).encode()))
    monkeypatch.setattr(spots, "FILE", f)
    monkeypatch.setattr(spots, "_live", {})
    monkeypatch.setattr(spots, "_mine", {"rev": None})
    track = {"lat": [44.5 - k * .0002 for k in range(60)], "lon": [-72.5] * 60}
    store = types.SimpleNamespace(lock=threading.Lock(), index=[{"id": "a", "category": "ski"}, {"id": "b", "category": "hike"}],
                                  tracks_by_id=lambda: [("a", 0, track), ("b", 0, {"lat": [44.6], "lon": [-72.6]})])
    app = FastAPI()
    app.state.store = store
    app.include_router(spots.router, prefix="/api")
    return TestClient(app)


def live(b, depth, fc=0., fresh=0., wind=None, storm=None, **state):
    n = len(b["spots"])
    one = lambda x: np.full(n, np.nan if x is None else float(x))
    return {"stamp": b["stamp"], "at": 1., "times": {}, "depth_cm": one(depth), "snow72_cm": one(0), "fc48_cm": one(fc),
            "fresh": one(fresh), "from_now": one(wind), "from_storm": one(storm), "state": [{"surface": "", "crust": None, "thaw": None, "wet": False, "wind": None, "wind_storm": None, **state}] * n}


def ids(r):
    return [s["id"] for s in r.json()["spots"]]


def test_defaults_hide_private_and_skied_and_crowded(client):
    r = client.get("/api/spots?mode=terrain")
    assert r.json()["hidden_skied"] == 1
    got = ids(r)
    assert "s0" not in got                          # skied before
    assert "s1" in got                              # only hiked there: still new for skiing
    assert next(s for s in r.json()["spots"] if s["id"] == "s1")["been"] > 0
    assert "s2" not in got                          # private
    assert len([i for i in got if i in ("s5", "s6", "s7", "s8")]) == spots.PER_PEAK
    assert {"s0", "s2"} <= set(ids(client.get("/api/spots?mode=terrain&skied=true&private=true")))


def test_zoomed_in_lines_keep_apart(client):
    # the four "Same" lines face east 1.1 km apart: all fit the spacing, but only PER_FACE on one face
    assert len(ids(client.get("/api/spots?mode=terrain&bbox=-72.3,44.2,-72.1,44.4"))) == spots.PER_FACE
    with pytest.MonkeyPatch.context() as m:   # lines closer than APART_M: only one of them
        m.setattr(spots, "APART_M", 5000)
        assert len(ids(client.get("/api/spots?mode=terrain&bbox=-72.3,44.2,-72.1,44.4"))) == 1


def test_filters(client):
    assert ids(client.get("/api/spots?mode=terrain&steep=steep")) == ["s1"]
    assert "s3" not in ids(client.get("/api/spots?mode=terrain&min_drop=200"))
    assert "s4" not in ids(client.get("/api/spots?mode=terrain&max_walk=2000"))
    assert ids(client.get("/api/spots?mode=terrain&bbox=-72.45,44.75,-72.35,44.85")) == ["s3"]
    assert client.get("/api/spots?mode=terrain&bbox=x").status_code == 422
    assert client.get("/api/spots?mode=nope").status_code == 422
    assert ids(client.get("/api/spots?mode=terrain&tree=glade")) == ["s1"]   # s3 has too much conifer, the rest have no tree mix


def test_names_say_where_a_line_goes(monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
    import spot_names as N
    s = {"name": "Bald Mountain, east side", "peak": "Bald Mountain", "trail_top": {"name": "Long Trail", "distance_m": 40}, "land": [{"name": "Groton State Forest"}], "line": [[0, 0], [0, 0]]}
    monkeypatch.setattr(N, "stream_below", lambda s: "Jail Branch")
    assert N.qualifier(s, "Bald Mountain") == "above Jail Branch"
    monkeypatch.setattr(N, "stream_below", lambda s: None)
    assert N.qualifier(s, "Bald Mountain") == "from the Long Trail"
    s["trail_top"]["distance_m"] = 900
    assert N.qualifier(s, "Bald Mountain") == "Groton State Forest"
    monkeypatch.setattr(N, "stream_below", lambda s: "Bald Mountain Brook")     # named after the peak, but it still tells sides apart
    assert N.qualifier(s, "Bald Mountain") == "above Bald Mountain Brook"
    monkeypatch.setattr(N, "stream_below", lambda s: "Mad River")
    assert N.qualifier(s, "Mad River Glen") == "Groton State Forest"           # says nothing the name doesn't


def test_no_snow_means_zero(client):
    b = spots.base()
    assert spots.score(b, live(b, 5), "today")[0].max() == 0
    assert spots.readiness(b, live(b, 5))["ready"] == 0


def test_unknown_snow_is_not_good_snow(client):
    b = spots.base()
    assert spots.score(b, live(b, None), "today")[0].max() == 0


def test_more_snow_is_better_and_storm_counts_forecast(client):
    b = spots.base()
    s = lambda m, *a, **k: spots.score(b, live(b, *a, **k), m)[0][0]
    assert s("today", 40) < s("today", 80) < s("today", 80, fresh=20)
    assert s("today", 40, fc=50) == s("today", 40)
    assert s("storm", 40, fc=50) > s("storm", 40)
    assert s("today", 80, fresh=20, wet=True) < s("today", 80, fresh=20)


def test_shelter_follows_the_wind(client):
    b = spots.base()
    west, east = (spots.score(b, live(b, 80, wind=d), "today") for d in (270, 90))
    assert west[1]["sx"][0] == 15 and east[1]["sx"][0] == 0 and west[0][0] > east[0][0]
    assert spots.shelter(b["sx"][:1], [247.5])[0] == pytest.approx(7.5)
    assert spots.shelter(b["sx"][:1], [360])[0] == 0


def test_today_waits_for_weather(client):
    assert client.get("/api/spots").status_code == 503


def test_missing_file(client, monkeypatch, tmp_path):
    monkeypatch.setattr(spots, "FILE", tmp_path / "none")
    assert client.get("/api/spots?mode=terrain").status_code == 503


def test_avalanche_terrain_only_on_request(client):
    r = client.get("/api/spots?mode=terrain")
    assert not {"s9", "s10", "s11"} & set(ids(r)) and r.json()["hidden_avalanche"] == 3
    assert {"s9", "s10", "s11"} <= set(ids(client.get("/api/spots?mode=terrain&avalanche=true")))


def test_forecast_counts_only_what_is_still_to_fall():
    w = {"time": np.arange(48) * 3600., "snow": np.ones(48)}
    assert spots.share_left(w, 24, (0, 47 * 3600)) == pytest.approx(24 / 47)
    assert spots.share_left(w, 0, (0, 47 * 3600)) == 1
    assert spots.share_left({**w, "snow": np.zeros(48)}, 24, (0, 47 * 3600)) == 1
    assert spots.share_left(w, 24, None) == 1


def test_no_data_inside_parking_is_null_not_nan(client):
    r = client.get("/api/spots?mode=terrain&limit=60&avalanche=true&private=true&bbox=-72.01,44.95,-71.99,44.97")
    assert r.status_code == 200      # NaN is not JSON: a lot past the elevation data once made this a 500
    s = next(x for x in r.json()["spots"] if x["id"] == "s10")
    assert s["parking"][0]["elev"] is None
