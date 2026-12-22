import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.features import shelters as S  # noqa: E402


def rec(name, lat, lon, source, kind="lean-to"):
    return S._rec(name, lat, lon, kind, None, source, f"https://example.org/{source}/{name}")


def test_osm_keeps_lean_tos_and_huts_not_bus_stops():
    assert S.osm_keep({"amenity": "shelter", "shelter_type": "lean_to"}, False) == ("lean-to", 3)
    assert S.osm_keep({"tourism": "wilderness_hut"}, False) == ("cabin", 4)
    assert S.osm_keep({"amenity": "shelter", "shelter_type": "public_transport"}, True) is None
    assert S.osm_keep({"amenity": "shelter", "shelter_type": "lean_to", "access": "private"}, True) is None
    assert S.osm_keep({"amenity": "shelter"}, False) is None                       # untyped, by a road: a picnic roof
    assert S.osm_keep({"amenity": "shelter"}, True) == ("shelter", None)           # untyped, deep in the woods
    assert S.osm_keep({"amenity": "shelter", "name": "Bryant Camp"}, False) == ("shelter", None)
    assert S.osm_keep({"tourism": "alpine_hut", "name": "Main Base Lodge"}, True) is None         # a ski area's
    assert S.osm_keep({"tourism": "alpine_hut", "name": "Octagon"}, False) == ("cabin", 4)          # a summit hut: often unlocked
    assert S.osm_keep({"amenity": "shelter", "name": "Sunnyside Warming Hut"}, False) == ("warming", None)
    assert S.osm_keep({"amenity": "shelter", "shelter_type": "weather_shelter"}, True) == ("warming", None)
    assert S.osm_keep({"amenity": "shelter", "shelter_type": "weather_shelter", "name": "Saturday Farmer's Market"}, False) is None
    assert S.osm_keep({"tourism": "alpine_hut", "name": "Taft Lodge"}, True) == ("cabin", 4)


def test_merge_joins_sources_but_not_neighbours_in_one_dataset():
    gmc = [rec("Taft Lodge", 44.5410, -72.8110, "GMC", "cabin")]
    osm = [rec("Taft Lodge", 44.5418, -72.8114, "OSM"),                           # 95 m away: the same lodge
           rec("Butler Lodge", 44.5100, -72.8200, "OSM")]
    out = S.merge([gmc, osm])
    assert len(out) == 2
    taft = next(o for o in out if o["name"] == "Taft Lodge")
    assert [x["name"] for x in taft["sources"]] == ["GMC", "OSM"] and taft["kind"] == "cabin"


def test_campground_lean_tos_become_one_marker():
    sites = [rec(n, 44.5191 + i * 0.0003, -72.7753, "OSM") for i, n in enumerate(["Pine", "Birch", "Ash", "Oak"])]
    out = S.merge([sites])
    assert len(out) == 1 and out[0]["campground"] == 4 and "Birch" in out[0]["note"]


def test_ids_index_the_list(monkeypatch):
    for name in ("from_curated", "from_gmc", "from_atc", "from_usfs", "from_osm"):
        monkeypatch.setattr(S, name, lambda: [])
    monkeypatch.setattr(S, "from_gmc", lambda: [rec("North", 44.9, -72.8, "GMC"), rec("South", 43.7, -72.8, "GMC")])
    monkeypatch.setattr(S, "_curated", lambda: [])
    out = S.build()["shelters"]
    assert all(s["id"] == i for i, s in enumerate(out))


def test_source_links_are_real_addresses():
    import re
    text = (Path(__file__).parent.parent / "app/features/shelters.json").read_text()
    urls = re.findall(r'"url": "([^"]*)"', text)
    assert urls and [u for u in urls if not re.fullmatch(r"https?://[^\s/]+(/\S*)?", u)] == []
    # node ids passed 10 billion long ago; ways and relations are far below that
    assert [u for u in urls if re.search(r"openstreetmap\.org/(way|relation)/\d{11}", u)] == []
