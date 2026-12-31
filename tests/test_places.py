"""Place search on a small made-up land store: matching, ranking, merging, coordinates, rebuilds. No real data needed."""
import gzip
import json
import math
import sqlite3

import pytest
import shapely
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import places as P

LAT, LON = 44.3, -72.9


def merc(lon, lat):
    return P.R * math.radians(lon), P.R * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def wkb(geom):
    return shapely.to_wkb(geom, hex=False)


def pt(lon, lat):
    return wkb(shapely.Point(*merc(lon, lat)))


def line(*pts):
    return wkb(shapely.LineString([merc(lon, lat) for lon, lat in pts]))


ROWS = [  # (layer, kind, name, attrs, wkb)
    ("peak", "peak", "Camel's Hump", '{"ele": "1244"}', pt(-72.886, 44.3196)),
    ("peak", "peak", "Mount Mansfield", '{"ele": "1340"}', pt(-72.814, 44.5439)),
    ("peak", "peak", "Mount Mansfield", '{"ele": "1341"}', pt(-72.8145, 44.5441)),   # same peak mapped twice: one result
    ("peak", "peak", "Camel's Hump Ridge Knob", None, pt(-72.9, 44.3)),
    ("peak", "saddle", "Lincoln Gap", '{"ele": "746"}', pt(-72.9, 44.2)),
    ("peak", "peak", "Bolton Mountain", '{"ele": "1123"}', pt(-72.84, 44.45)),
    ("peak", "peak", "Mount Mansfield", '{"ele": "1340"}', pt(-71.5, 44.0)),            # same name, far away: its own result
    ("trail", "path", "Long Trail", None, line((-72.9, 44.0), (-72.9, 44.01))),
    ("trail", "path", "Long Trail", None, line((-72.9, 44.01), (-72.9, 44.02))),       # touching segments: one result with a bbox
    ("trail", "path", "Long Trail", None, line((-72.9, 44.02), (-72.9, 44.03))),
    ("trail", "path", "Long Trail", None, line((-70.0, 44.5), (-70.0, 44.51))),        # same name far away
    ("trail", "footway", "Camels Hump View Trail", None, line((-72.85, 44.31), (-72.851, 44.312))),
    ("route", "hiking", "Camel's Hump Trail", None, line((-72.88, 44.30), (-72.89, 44.32))),
    ("piste", "glade", "Ferret", None, line((-72.92, 44.10), (-72.921, 44.101))),
    ("piste", "skitour", "Ben's Glade", None, line((-72.93, 44.11), (-72.931, 44.111))),
    ("piste", "lift", "Triple Lift", None, line((-72.93, 44.11), (-72.94, 44.12))),      # lifts are not places
    ("parking", "lot", "Stevensville Parking Lot", None, pt(-72.847, 44.5057)),
    ("parking", "lot", "Stevensville Parking Lot", None, pt(-72.8475, 44.5058)),        # duplicate within 2 km
    ("trailhead", "trailhead", "Stevensville Trailhead", None, pt(-72.847, 44.5056)),
    ("hut", "shelter", "Governor Clement Shelter", None, pt(-72.8, 44.2)),
    ("water", "pond", "Lake Elmore", None, pt(-72.5, 44.5)),
    ("water", "river", "Lamoille River", None, pt(-72.6, 44.6)),                        # rivers are not places
    ("resort", "resort", "Bolton Valley Resort", None, pt(-72.85, 44.42)),
    ("land", "PCL", "Stevensville Easement", None, pt(-72.8, 44.5)),                     # land parcels are not places
    ("peak", "peak", None, None, pt(-72.7, 44.4)),                                      # no name
]


def make_db(path, rows=ROWS):
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE feat(id INTEGER PRIMARY KEY, layer TEXT, kind TEXT, name TEXT, attrs TEXT, wkb BLOB)")
    con.executemany("INSERT INTO feat(layer, kind, name, attrs, wkb) VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()


@pytest.fixture
def places(tmp_path, monkeypatch):
    db = tmp_path / "land.sqlite"
    make_db(db)
    monkeypatch.setattr(P, "DB", db)
    from app.features import spots
    monkeypatch.setattr(P, "SPOTS", tmp_path / "spots.json.gz")     # the finder's lines: none unless a test writes them
    monkeypatch.setattr(P, "TOWNS", tmp_path / "towns.json")         # towns: none unless a test writes them
    monkeypatch.setattr(spots, "base", lambda: json.loads(gzip.decompress((tmp_path / "spots.json.gz").read_bytes())) if (tmp_path / "spots.json.gz").exists() else {"spots": []})
    monkeypatch.setitem(P._state, "stamp", None)
    monkeypatch.setitem(P._state, "index", None)
    monkeypatch.setattr(P, "INDEX_CACHE", tmp_path / "places-index.pkl")   # never the server's own copy
    return db


def names(res):
    return [r["name"] for r in res]


def test_camels_hump_without_apostrophe(places):
    res = P.search("camels hump")
    assert res[0]["name"] == "Camel's Hump" and res[0]["kind"] == "peak"
    assert res[0]["ele_m"] == 1244
    assert P.search("Camel's Hump")[0]["name"] == "Camel's Hump"


def test_accents_and_case_ignored(places):
    assert P.search("MOUNT MANSFIELD")[0]["name"] == "Mount Mansfield"


def test_abbreviations(places):
    assert P.search("mt mansfield")[0]["name"] == "Mount Mansfield"
    assert P.search("mtn mansfield")[0]["name"] == "Mount Mansfield"
    assert P.search("mansfield")[0]["name"] == "Mount Mansfield"


def test_st_is_saint_or_street_prefix(places):
    # "St." in a name matches both spellings
    con = sqlite3.connect(places)
    con.execute("INSERT INTO feat(layer, kind, name, attrs, wkb) VALUES ('water','lake','St. Johnsbury Pond',NULL,?)", (pt(-72.0, 44.4),))
    con.commit(); con.close()
    P._state["stamp"] = None
    assert "St. Johnsbury Pond" in names(P.search("saint johnsbury"))
    assert "St. Johnsbury Pond" in names(P.search("st johnsbury"))


def test_every_word_must_start_a_word(places):
    assert P.search("camel hump")[0]["name"] == "Camel's Hump"       # word order doesn't matter
    assert P.search("hump camel")[0]["name"] == "Camel's Hump"
    assert P.search("camel xyzzy") == []
    assert P.search("umps") == []                                    # starts a word, not a fragment in the middle
    assert P.search("bolt")[0]["name"] == "Bolton Valley"            # typing a prefix works; our resorts rank first (31 Dec)
    assert "Bolton Mountain" in names(P.search("bolt"))


def test_ranking_exact_then_prefix_then_kind(places):
    # exact name first, even though a resort or trail could come before it by kind
    assert P.search("bolton mountain")[0]["name"] == "Bolton Mountain"
    res = P.search("camel")
    assert res[0]["name"] == "Camel's Hump" and res[0]["kind"] == "peak"   # prefix of the name, peak beats trail
    kinds = [r["kind"] for r in res]
    assert kinds.index("peak") < kinds.index("trail")


def test_distance_breaks_ties(places):
    near = P.search("mansfield", lat=44.54, lon=-72.81)[0]
    far = P.search("mansfield", lat=44.0, lon=-71.5)[0]
    assert near["lat"] > 44.5 and far["lon"] > -72


def test_duplicates_merge(places):
    res = P.search("mount mansfield")
    assert names(res).count("Mount Mansfield") == 2   # the duplicate mapping is one result, the far one is its own
    res = P.search("stevensville")
    assert names(res).count("Stevensville Parking Lot") == 1


def test_trail_segments_merge_with_bbox(places):
    res = [r for r in P.search("long trail") if r["kind"] == "trail"]
    near = [r for r in res if r["bbox"][1] < 44.1 and r["bbox"][3] > 44.02]
    assert len(near) == 1, res                        # three touching segments: one place
    assert near[0]["bbox"][1] == pytest.approx(44.0, abs=1e-4) and near[0]["bbox"][3] == pytest.approx(44.03, abs=1e-4)
    assert len([r for r in res if r["bbox"][0] > -71]) == 1   # the far one stays separate
    assert all("bbox" in r for r in res)


def test_kinds_and_labels(places):
    by = {r["name"]: r for r in P.search("ferret") + P.search("ben's glade") + P.search("governor clement")}
    assert by["Ferret"]["kind"] == "ski" and by["Ferret"]["label"] == "Glade" and "bbox" in by["Ferret"]
    assert by["Ben's Glade"]["label"] == "Backcountry ski line"
    assert by["Governor Clement Shelter"]["kind"] == "hut" and by["Governor Clement Shelter"]["label"] == "Shelter"
    assert "Lamoille River" not in names(P.search("lamoille"))
    assert "Triple Lift" not in names(P.search("triple"))
    assert "Stevensville Easement" not in names(P.search("easement"))
    assert P.search("lake elmore")[0]["label"] == "Lake or pond"
    assert P.search("stevensville trailhead")[0]["kind"] == "trailhead"


def test_resort_and_parking_labels(places):
    res = P.search("bolton valley")
    assert res[0]["name"] == "Bolton Valley" and res[0]["kind"] == "resort" and res[0]["label"].startswith("Ski resort")


def test_no_nameless_or_far_results_without_match(places):
    assert P.search("zzzqqq") == []


def test_coordinates(places):
    assert P.search("44.31, -72.88") == [{"name": "44.31000, -72.88000", "kind": "coordinates", "label": "Coordinates", "lat": 44.31, "lon": -72.88}]
    assert P.search("44.31 -72.88")[0]["lon"] == -72.88
    assert P.search("44.31,-72.88")[0]["lat"] == 44.31
    dms = P.search("44°18'N 72°53'W")
    assert len(dms) == 1 and dms[0]["kind"] == "coordinates"
    assert dms[0]["lat"] == pytest.approx(44.3, abs=1e-4) and dms[0]["lon"] == pytest.approx(-72.8833, abs=1e-4)
    assert P.search("72°53'W 44°18'N")[0]["lat"] == pytest.approx(44.3, abs=1e-4)
    assert P.search("95, 10") == []           # out of range is not a coordinate; it is also not a place
    assert P.parse_coords("camels hump") is None


def test_short_empty_and_long_queries(places):
    assert P.search("") == []
    assert P.search("   ") == []
    assert P.search("c") == []
    assert len(P.search("c" * 300)) == 0
    assert len(P.search("mount " * 40)) <= 8


def test_missing_file_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "DB", tmp_path / "nope.sqlite")
    monkeypatch.setitem(P._state, "stamp", None)
    assert P.search("camels hump") == []


def test_index_rebuilds_when_file_changes(places):
    assert P.search("camels hump")
    make_db(places, [("peak", "peak", "Tuckerman Ravine Peak", None, pt(-71.3, 44.1))])
    assert P.search("camels hump") == []
    assert P.search("tuckerman")[0]["name"] == "Tuckerman Ravine Peak"


def test_resorts_file_is_used(places):
    assert P.search("stowe")[0]["name"] == "Stowe"


def test_endpoint(places):
    app = FastAPI()
    app.include_router(P.router, prefix="/api")
    c = TestClient(app)
    r = c.get("/api/places", params={"q": "camels hump"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"places"} and body["places"][0]["name"] == "Camel's Hump"
    assert c.get("/api/places", params={"q": "44.31, -72.88"}).json()["places"][0]["kind"] == "coordinates"
    assert c.get("/api/places", params={"q": "x"}).json() == {"places": []}
    assert c.get("/api/places", params={"q": "stowe", "lat": 91}).status_code == 422
    assert len(c.get("/api/places", params={"q": "mount"}).json()["places"]) <= 8


def test_real_data_timing():
    """Against the real store when it is there: a warm search is fast."""
    if not P.DB.exists():
        pytest.skip("no land store here")
    P.search("warm up")
    import time
    t = time.perf_counter()
    res = P.search("camels hump")
    assert (time.perf_counter() - t) < 0.05
    assert res and res[0]["name"] in ("Camels Hump", "Camel's Hump") and res[0]["kind"] == "peak"


def test_finder_lines_are_found_and_open_their_best(places, tmp_path):
    line = lambda sid, score, lon: {"id": sid, "name": "Dewey Mountain, east side, above Ranch Brook", "score": score, "access": {"1": 1}, "top": 900.,
                                    "line": [[lon, 44.5], [lon + .002, 44.501]]}
    (tmp_path / "spots.json.gz").write_bytes(gzip.compress(json.dumps({"spots": [line("worse", 40, -72.80), line("best", 70, -72.801)]}).encode()))
    P._state["stamp"] = None
    got = [r for r in P.search("above ranch brook") if r["kind"] == "line"]
    assert len(got) == 1 and got[0]["line"] == "best" and got[0]["bbox"]      # neighbours with one name: one result, the best line


def test_towns(places, tmp_path):
    t = lambda i, name, place, label, lat, lon: {"osm": i, "name": name, "place": place, "label": label, "lat": lat, "lon": lon, "pop": None}
    (tmp_path / "towns.json").write_text(json.dumps({"towns": [t(1, "Stowe", "town", "Town", 44.465, -72.685), t(2, "Lake Elmore", "hamlet", "Hamlet", 44.54, -72.53)]}))
    P._state["stamp"] = None
    rs = P.search("stowe")
    assert rs[0]["kind"] == "resort" and rs[0]["resort"] == "stowe"      # the resort first, opens its page
    r = next(x for x in rs if x["kind"] == "town")
    assert r["name"] == "Stowe" and r["label"] == "Town" and "bbox" not in r
    assert P.search("lake elmore")[0]["label"] == "Lake or pond"      # a hamlet comes after the lake of the same name
    assert "Lake Elmore" in names(P.search("lake elmore"))


def test_one_row_per_real_thing():
    """Davis, 31 Dec: 'Jay peak' listed the resort twice, its parking and three ski lines."""
    jay = {"name": "Jay Peak", "nname": "jay peak", "kind": "resort", "resort": "jay", "lat": 44.936, "lon": -72.504}
    osm = {"name": "Jay Peak Resort", "nname": "jay peak resort", "kind": "resort", "lat": 44.93, "lon": -72.50}
    park = {"name": "Jay Peak Ski Area", "nname": "jay peak ski area", "kind": "parking", "lat": 44.92, "lon": -72.52}
    far = {"name": "Jay Peak Resort", "nname": "jay peak resort", "kind": "resort", "lat": 45.5, "lon": -72.5}   # 60 km away: not the same
    peak = {"name": "Jay Peak", "nname": "jay peak", "kind": "peak", "lat": 44.92, "lon": -72.53}
    lines = [{"name": f"Jay Peak, side {i}", "nname": f"jay peak side {i}", "kind": "line", "lat": 44.92, "lon": -72.53} for i in range(3)]
    out = P._consolidate([peak, jay, osm, park, far, *lines])
    assert [e["name"] for e in out] == ["Jay Peak", "Jay Peak", "Jay Peak Resort", "Jay Peak, side 0", "Jay Peak, side 1"]
    assert out[1]["kind"] == "resort" and out[2] is far
    # only OSM's copy matched the words typed: ours takes its place
    out = P._consolidate([osm, park], [jay])
    assert out == [jay]


def test_index_kept_on_disk(places):
    """After a restart the index loads from disk instead of being rebuilt; a change to the sources makes it stale."""
    assert P.search("camel hump")
    assert P.INDEX_CACHE.exists()
    stamp = P._state["stamp"]
    assert P._from_disk(stamp) is not None
    assert P._from_disk((0, 0, None, None)) is None
