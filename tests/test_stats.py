import threading
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import segments, stats

NOW = datetime(2025, 3, 10, 12, tzinfo=stats.ZONE).timestamp()


def act(when, category="ride", km=10, gain=100, loss=100, hours=1, kind="cycling"):
    t = datetime.fromisoformat(when)
    t = t if t.tzinfo else t.replace(tzinfo=stats.ZONE)
    return {"id": when + category, "name": "Outing", "category": category, "type": kind, "start": t.timestamp(),
            "stats": {"distance": km * 1000, "moving": hours * 3600, "gain": gain, "loss": loss}}


def test_days_are_new_york_days():
    late = act("2025-01-01T03:30:00+00:00")     # 22:30 on New Year's Eve in New York
    got = stats.build([late], NOW)
    assert got["periods"]["year"][0]["start"] == "2024-01-01" and got["first"] == "2024-12-31"
    # Either side of the change to summer time (9 March 2025)
    assert [str(stats.local_day(act(w)["start"])) for w in ("2025-03-09T04:30:00+00:00", "2025-03-10T04:30:00+00:00")] == ["2025-03-08", "2025-03-10"]


def test_period_totals():
    got = stats.build([act("2025-03-03T08:00"), act("2025-03-09T08:00", km=5), act("2025-03-10T08:00", "run", km=3)], NOW)
    weeks = got["periods"]["week"]
    assert [w["start"] for w in weeks] == ["2025-03-03", "2025-03-10"]     # Monday to Sunday
    assert weeks[0]["by"]["ride"] == {"n": 2, "days": 2, "distance": 15_000, "moving": 7200, "gain": 200, "loss": 200}
    assert set(got["periods"]["month"][0]["by"]) == {"ride", "run"} and got["categories"] == ["ride", "run"]


def test_missing_numbers_count_as_zero():
    a = act("2025-03-03T08:00")
    a["stats"]["gain"] = None
    assert stats.build([a], NOW)["total"]["all"]["gain"] == 0


def test_year_to_date_compares_the_same_dates():
    y = stats.build([act("2024-03-10T09:00"), act("2024-03-11T09:00", km=99), act("2025-01-05T09:00", km=7)], NOW)["ytd"]["all"]
    assert y["last"]["to_date"]["distance"] == 10_000 and y["this"]["to_date"]["distance"] == 7000
    assert [d["distance"] for d in y["last"]["days"]] == [10_000, 109_000]
    assert stats.same_day(date(2024, 2, 29), 2023) == date(2023, 2, 28)


def test_streaks():
    days = ["2025-01-01", "2025-01-02", "2025-01-02", "2025-01-03", "2025-03-01", "2025-03-08", "2025-03-09"]
    s = stats.streaks(stats.shape([act(d + "T08:00", km=i) for i, d in enumerate(days)]), date(2025, 3, 10))
    assert s["day"]["longest"] == {"length": 3, "from": "2025-01-01", "to": "2025-01-03"}
    assert s["day"]["current"]["length"] == 2                       # today can still be added
    assert s["week"]["current"] == {"length": 2, "from": "2025-02-24", "to": "2025-03-09"}
    assert stats.streaks(stats.shape([act("2025-03-07T08:00")]), date(2025, 3, 10))["day"]["current"] is None
    assert stats.streaks([], date(2025, 3, 10))["day"] == {"longest": None, "current": None}


def test_eddington():
    rides = stats.shape([act(f"2025-01-{i + 1:02d}T08:00", km=km) for i, km in enumerate([5, 4, 3, 3, 1])] + [act("2025-01-05T18:00", km=3)])
    assert stats.eddington(rides, 1000) == {"number": 3, "next": 4, "days_needed": 1, "days": 5}   # two rides in a day add up
    assert stats.eddington([], 1000)["number"] == 0


def test_ski_seasons():
    ski = [act("2023-11-20T09:00", "ski", loss=500, kind="resort_skiing", gain=520), act("2024-05-30T09:00", "ski", loss=300, kind="backcountry_skiing"),
           act("2024-07-01T09:00", "ski", kind="backcountry_skiing"), act("2024-12-01T09:00", "ski", loss=200, kind="backcountryski"),
           act("2024-12-02T09:00", "ski", kind="snowshoeing")]
    got = stats.build(ski, NOW)["ski"]
    assert [(s["season"], s["days"], s["loss"]) for s in got["seasons"]] == [("2024–25", 1, 200), ("2023–24", 2, 800)]
    old = got["seasons"][1]
    assert old["resort"]["loss"] == 500 and old["touring"]["loss"] == 300 and old["best_day"]["day"] == "2023-11-20"
    assert got["outside"] == 1


def test_gaps_up_to_today():
    got = stats.gaps(stats.shape([act("2025-01-01T08:00"), act("2025-01-20T08:00")]), date(2025, 3, 10))
    assert got == [{"from": "2025-01-21", "to": "2025-03-10", "days": 49}]


def test_records_and_no_data():
    r = stats.build([act("2025-01-01T08:00"), act("2025-01-01T18:00", km=8), act("2025-01-02T08:00", km=12, gain=0)], NOW)["records"]["all"]
    assert [d["distance"] for d in r["days"]["distance"]] == [18_000, 12_000]
    assert [a["distance"] for a in r["activities"]["distance"]] == [12_000, 10_000, 8000]
    assert len(r["activities"]["gain"]) == 2                        # no climbing is not a record
    empty = stats.build([], NOW)
    assert empty["total"]["all"]["n"] == 0 and empty["eddington"] is None and empty["gaps"] == []


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(segments, "DATA_DIR", tmp_path)
    monkeypatch.setattr(stats, "_cache", (None, None, None))
    monkeypatch.setattr(stats.time, "time", lambda: NOW)
    app = FastAPI()
    app.include_router(stats.router, prefix="/api")
    app.state.store = SimpleNamespace(lock=threading.Lock(), updated=1.0, acts={}, index=[act("2025-02-01T08:00"), act("2024-02-01T08:00", "run")])
    return TestClient(app)


def test_goals(client):
    goal = {"year": 2025, "category": "ride", "metric": "distance", "target": 1e6}
    g, = client.put("/api/stats/goals", json=goal).json()["goals"]
    assert g["done"] == 10_000 and g["elapsed"] == pytest.approx(69 / 365)
    client.put("/api/stats/goals", json={**goal, "target": 2e6})
    assert [x["target"] for x in client.get("/api/stats").json()["goals"]] == [2e6]
    assert client.put("/api/stats/goals", json={**goal, "target": None}).json() == {"goals": []}


@pytest.mark.parametrize("bad", [{"target": 0}, {"target": -5}, {"metric": "days", "target": 400}, {"category": "x"}, {"year": 1}, {"x": 1}, {"target": "a"}])
def test_bad_goals_are_refused(client, bad):
    assert client.put("/api/stats/goals", json={"year": 2025, "category": "ride", "metric": "distance", "target": 5, **bad}).status_code == 422


def test_goals_from_other_sites_are_refused(client):
    ok = {"year": 2025, "category": "ride", "metric": "days", "target": 5}
    assert client.put("/api/stats/goals", json=ok, headers={"origin": "http://evil.example"}).status_code == 403
    assert client.put("/api/stats/goals", content="{}", headers={"content-type": "text/plain"}).status_code == 415
