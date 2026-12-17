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
