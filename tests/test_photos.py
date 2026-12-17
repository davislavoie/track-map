import pytest

from app import photos
from app.photos import Photos, match, position

# 1 degree of latitude in 1000 s, starting at t=1000000
TRACK = {"t": [0, 500, 1000], "lat": [10.0, 10.5, 11.0], "lon": [20.0, 20.0, 20.0], "d": [0, 55_000, 111_000]}
ACT = ("a", 1_000_000, TRACK)


def photo(pid, t, lat, lon=20.0):
    return {"id": pid, "t": 1_000_000 + t, "lat": lat, "lon": lon, "camera": "X"}


def test_position_interpolates_and_clamps():
    assert position(TRACK, 250)[0] == pytest.approx(10.25)
    assert position(TRACK, 250)[2] == pytest.approx(27_500)
    assert position(TRACK, -50)[0] == 10.0 and position(TRACK, 5000)[0] == 11.0


def test_match_needs_time_and_place():
    got = match([photo("late", 900, 10.9), photo("early", 100, 10.1), photo("elsewhere", 300, 40.0),
                 photo("too_late", 1300, 11.0), photo("just_after", 1100, 11.0)], [ACT])
    assert [p["id"] for p in got["a"]] == ["early", "late", "just_after"]


def test_photo_goes_to_the_closest_activity_only():
    near = ("b", 1_000_000, {**TRACK, "lon": [20.001] * 3})
    got = match([photo("p", 500, 10.5, 20.001)], [ACT, near])
    assert list(got) == ["b"]


def test_only_matched_photos_are_served(monkeypatch):
    calls = []

    class R:
        status_code, content, headers = 200, b"img", {"content-type": "image/webp"}
    monkeypatch.setattr(photos, "key", lambda: "k")
    monkeypatch.setattr(photos, "fetch_all", lambda k: [photo("mine", 100, 10.1), photo("private", 300, 40.0)])
    monkeypatch.setattr(photos.requests, "get", lambda url, **k: calls.append(url) or R())
    p = Photos()
    p.refresh([ACT])
    assert p.image("mine", "preview") == (b"img", "image/webp")
    assert p.image("private", "preview") is None and p.image("../users", "preview") is None
    assert len(calls) == 1


def test_off_without_a_key(monkeypatch):
    monkeypatch.setattr(photos, "key", lambda: None)
    p = Photos()
    p.refresh([ACT])
    assert p.by_activity == {} and p.image("mine", "preview") is None


def test_immich_down_keeps_the_last_photos(monkeypatch):
    monkeypatch.setattr(photos, "key", lambda: "k")
    monkeypatch.setattr(photos, "REFRESH_SECONDS", 0)
    monkeypatch.setattr(photos, "fetch_all", lambda k: [photo("mine", 100, 10.1)])
    p = Photos()
    p.refresh([ACT])

    def down(k):
        raise photos.requests.ConnectionError()
    monkeypatch.setattr(photos, "fetch_all", down)
    p.refresh([ACT])
    assert len(p.by_activity["a"]) == 1 and p.error


def test_scope_all_adds_photos_away_from_tracks(monkeypatch):
    monkeypatch.setattr(photos, "key", lambda: "k")
    monkeypatch.setattr(photos, "fetch_all", lambda k: [photo("mine", 100, 10.1), photo("away", 300, 40.0)])
    p = Photos()
    p.refresh([ACT])
    assert [x["id"] for x in p.everywhere()] == ["mine"]
    monkeypatch.setattr(photos, "SHOW_ALL", True)
    p.refresh([ACT])
    assert [(x["id"], x["activity"]) for x in p.everywhere()] == [("mine", "a"), ("away", None)]
    assert "away" in p.allowed


def loose(pid, t, camera="iPhone 14 Pro", kind="image"):
    return {"id": pid, "t": 1_000_000 + t, "lat": None, "lon": None, "camera": camera, "type": kind}


# points every 60 s, then a 9-minute hole: a photo in the hole has no place
GAPPY = {"t": [0, 60, 120, 600, 660], "lat": [10.0, 10.1, 10.2, 10.6, 10.7], "lon": [20.0] * 5,
         "d": [0, 11_000, 22_000, 66_000, 77_000]}
GAPPY_ACT = ("g", 1_000_000, GAPPY)


def test_photo_without_location_joins_its_activity_with_an_approximate_place():
    got = match([loose("own_video", 500, kind="video")], [ACT])
    p = got["a"][0]
    assert p["id"] == "own_video" and p["approx"] is True and p["type"] == "video"
    assert p["lat"] == pytest.approx(10.5, abs=1e-6) and p["at"] == 55_000 and p["elapsed"] == 500


def test_photo_without_location_in_a_gap_is_listed_without_a_place():
    got = match([loose("in_gap", 300)], [GAPPY_ACT])
    p = got["g"][0]
    assert p["id"] == "in_gap" and p["approx"] is True and p["at"] is None
    assert "lat" not in p and "lon" not in p


def test_photo_without_location_needs_the_exact_window():
    got = match([loose("before", -1), loose("after", 1001), loose("ok", 0)], [ACT])
    assert [p["id"] for p in got["a"]] == ["ok"]


def test_photo_without_location_stays_out_of_the_map_list(monkeypatch):
    monkeypatch.setattr(photos, "key", lambda: "k")
    monkeypatch.setattr(photos, "SHOW_ALL", True)
    monkeypatch.setattr(photos, "fetch_all", lambda k: [loose("own", 500), photo("mine", 100, 10.1)])
    p = Photos()
    p.refresh([ACT])
    assert [x["id"] for x in p.everywhere()] == ["mine"]
    assert [x["id"] for x in p.by_activity["a"]] == ["mine", "own"] and "own" in p.allowed


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


def asset(aid, *, kind="IMAGE", model=None, when=None, local=None, zone=None, lat=None, lon=None):
    exif = {"model": model, "dateTimeOriginal": when, "timeZone": zone, "latitude": lat, "longitude": lon}
    return {"id": aid, "type": kind, "localDateTime": local, "exifInfo": exif}


def test_fetch_all_reads_the_rules_from_immich(monkeypatch):
    items = [
        asset("located", when="2026-03-01T10:00:00.000+00:00", zone="UTC", lat=10.0, lon=20.0, model="Other"),
        asset("located_video", kind="VIDEO", when="2026-03-01T10:00:00.000+00:00", zone="UTC", lat=10.0, lon=20.0),
        asset("located_no_zone", when="2026-03-01T10:00:00.000", lat=10.0, lon=20.0, model="X70"),
        asset("own_phone_video", kind="VIDEO", model="iPhone 14 Pro", when="2026-03-01T10:00:00.000+00:00",
              zone="UTC"),
        asset("x70_no_zone", model="X70", when="2026-03-01T10:00:00.000", local="2026-03-01T05:00:00.000Z"),
        asset("stranger", model="Pixel 9", when="2026-03-01T10:00:00.000+00:00", zone="UTC"),
        asset("no_time", model="X70", local="2026-03-01T05:00:00.000Z"),
    ]
    monkeypatch.setattr(photos.requests, "post",
                        lambda url, **k: FakeResponse({"assets": {"items": items, "nextPage": None}}))
    got = {p["id"]: p for p in photos.fetch_all("k")}
    assert set(got) == {"located", "own_phone_video", "x70_no_zone"}
    assert got["located"]["type"] == "image" and got["located"]["lat"] == 10.0
    assert got["own_phone_video"]["type"] == "video" and got["own_phone_video"]["lat"] is None
    # no saved time zone: the 05:00 wall clock is read in New York (EST, UTC-5, on that date)
    assert got["x70_no_zone"]["t"] == 1_772_359_200
