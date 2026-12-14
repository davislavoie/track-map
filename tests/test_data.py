import math

from app.data import (category_of, dedupe, elevation_gain_loss, guess_type, haversine, is_known_type,
                      merge, point_stats, pretty_name, simplify)


def test_pretty_name():
    assert pretty_name("morning_hike_at_camels_hump_trail_(1)") == "Morning Hike at Camels Hump Trail"
    assert pretty_name("Smugglers' Notch Ski") == "Smugglers' Notch Ski"
    assert pretty_name(None) == "Untitled"


def test_categories_and_types():
    assert category_of("cycling") == "ride"
    assert category_of("backcountryski") == "ski"
    assert category_of("pickleball") == "other"
    assert is_known_type("resort_skiing") and is_known_type("pickleball")
    assert not is_known_type("camels_hump_monroe_ski")  # a GPX name slug, not a type
    assert not is_known_type(None)
    assert guess_type("Dewey Skin", None) == "backcountry_skiing"
    assert guess_type("Afternoon jog", None) == "running"
    assert guess_type("Untitled", 1.2) == "hiking"
    assert guess_type("Untitled", 6.0) == "cycling"


def test_haversine_one_degree_latitude():
    assert abs(haversine(44, -72, 45, -72) - 111_195) < 50


def test_simplify_keeps_ends_and_corners():
    line = [(0.0, 0.0), (0.0005, 0.0), (0.001, 0.0), (0.001, 0.0005), (0.001, 0.001)]
    keep = simplify(line, 5)
    assert keep[0] == 0 and keep[-1] == len(line) - 1
    assert 2 in keep            # the corner
    assert 1 not in keep        # a point on a straight run


def test_simplify_long_track_is_fast_and_small():
    pts = [(-72.8 + i * 1e-5, 44.3 + 1e-4 * math.sin(i / 50)) for i in range(20_000)]
    keep = simplify(pts, 8)
    assert len(keep) < 2_000


def test_elevation_gain_ignores_jitter():
    flat_noise = [100, 101, 100, 102, 100, 101, 100]
    assert elevation_gain_loss(flat_noise) == (0.0, 0.0)
    gain, loss = elevation_gain_loss([100, 150, 200, 190, 120])
    assert gain == 100 and loss == 80


def _pts(n=11, step_m=10.0, dt=5):
    return {"t": [i * dt for i in range(n)], "d": [i * step_m for i in range(n)],
            "e": [100 + i * 5 for i in range(n)], "hr": [120] * n, "v": [None] * n,
            "lat": [44.0] * n, "lon": [-72.0] * n}


def test_point_stats():
    s = point_stats(_pts())
    assert s["distance"] == 100 and s["elapsed"] == 50 and s["moving"] == 50
    assert s["gain"] == 50 and s["avg_hr"] == 120
    assert abs(s["max_speed"] - 2.0) < 1e-9   # 10 m / 5 s, derived from distance


def _act(aid="1", device="alltrails", start=1_000):
    return {"id": aid, "start": start, "device": device, "gps_name": "x", "title": "dewey_skin",
            "bbox": [0, 0, 1, 1], "computed": point_stats(_pts())}


def test_merge_gpx_uses_title_and_computed_stats():
    e = merge(_act(), {"activityName": "dewey_skin", "activityType": "dewey_skin", "distance": None})
    assert e["name"] == "Dewey Skin" and e["type"] == "backcountry_skiing" and e["category"] == "ski"
    assert e["stats"]["distance"] == 100 and e["source"] == "alltrails"


def test_merge_garmin_prefers_summary():
    a = _act(device="fenix 8 - 47mm, Solar")
    e = merge(a, {"activityName": "Bolton Hiking", "activityType": "hiking", "distance": 1234.0,
                  "elevationGain": 300.0, "hrTimeInZone_1": 60, "hrZoneLowBoundary_1": 100})
    assert e["name"] == "Bolton Hiking" and e["source"] == "garmin"
    assert e["stats"]["distance"] == 1234.0 and e["stats"]["gain"] == 300.0
    assert e["zones"][0] == {"zone": 1, "seconds": 60, "low": 100}


def test_dedupe_keeps_garmin_copy():
    g = merge(_act("g", device="fenix 8 - 47mm, Solar", start=1_000), {"activityType": "hiking"})
    s = merge(_act("s", device="strava", start=1_060), None)
    other_day = merge(_act("o", device="strava", start=90_000), None)
    out = dedupe([s, g, other_day])
    assert [e["id"] for e in out] == ["o", "g"]
