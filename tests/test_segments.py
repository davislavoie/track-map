"""Made-up tracks near 10° N 20° E: a winding 2 km line, walked in every awkward way."""
import math
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import segments as sg

KX, KY = sg.scale_at(10.0)


def winding(n=2001):
    s = np.linspace(0, 2000, n)
    return np.column_stack([s * .9, 120 * np.sin(s / 180)])


def arc(a, b, r=250, n=400):
    w = np.radians(np.linspace(a, b, n))
    return np.column_stack([r * np.cos(w), r * np.sin(w)])


def track(*legs, speed=2.0, every=3.0, noise=0.0, seed=0, pauses=(), e=None, hr=None, raw=True):
    """Points every `every` seconds along the legs (metres) at `speed`; pauses = [(metres along, seconds)]."""
    xy = np.vstack(legs)
    xy = xy[np.r_[True, np.hypot(*np.diff(xy, axis=0).T) > 0]]
    at = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
    t, d = [0.0], [0.0]
    left = sorted(pauses)
    while d[-1] < at[-1]:
        if left and d[-1] >= left[0][0]:
            t += [t[-1] + k * every for k in range(1, int(left[0][1] / every) + 1)]
            d += [d[-1]] * (len(t) - len(d))
            left.pop(0)
        t.append(t[-1] + every)
        d.append(d[-1] + speed * every)
    d = np.minimum(d, at[-1])
    x, y = np.interp(d, at, xy[:, 0]), np.interp(d, at, xy[:, 1])
    if noise:   # GPS error drifts slowly: smoothed random numbers, scaled to `noise` m standard deviation
        rng = np.random.default_rng(seed)
        for v in (x, y):
            z = np.convolve(rng.normal(size=len(v) + 14), np.ones(15) / 15, "valid")
            v += z * noise / z.std()
    return {"id": "x", "points": len(t) if raw else len(t) * 10,
            "detail": {"lon": (20 + x / KX).tolist(), "lat": (10 + y / KY).tolist(), "t": t, "d": d.tolist(),
                       "e": None if e is None else np.interp(d, at, e(at)).tolist(), "hr": hr and [hr(v) for v in t], "v": None}}


def line(xy):
    return sg.Line(20 + xy[:, 0] / KX, 10 + xy[:, 1] / KY)


def efforts(ln, act):
    return [b - a for a, b in sg.match(ln, sg.Track(act))]


W = winding()
LEN = float(np.hypot(*np.diff(W, axis=0).T).sum())
BEFORE = np.array([[-300, -40.0], [-100, -10]])
AFTER = W[-1] + np.array([[60, -30], [300, -200.0]])


def test_same_way_is_timed_to_the_second():
    got = efforts(line(W), track(BEFORE, W, AFTER))
    assert got == [pytest.approx(LEN / 2, abs=3)]


def test_recording_that_is_exactly_the_segment():
    assert efforts(line(W), track(W)) == [pytest.approx(LEN / 2, abs=6)]


def test_other_direction_does_not_count():
    assert efforts(line(W), track(AFTER[::-1], W[::-1], BEFORE[::-1])) == []


def test_out_and_back_counts_once_per_direction():
    act = track(BEFORE, W, AFTER, AFTER[::-1], W[::-1], BEFORE[::-1])
    assert len(efforts(line(W), act)) == 1
    assert len(efforts(line(W[::-1]), act)) == 1


@pytest.mark.parametrize("part", [W[:1500], W[600:], W[300:1700]])
def test_partial_pass_does_not_count(part):
    assert efforts(line(W), track(part, part[-1] + np.array([[0, 300.0]]))) == []


def test_turning_round_halfway_does_not_count():
    assert efforts(line(W), track(BEFORE, W[:1200], W[:1200][::-1], BEFORE[::-1])) == []


def test_false_start_then_the_real_thing():
    act = track(BEFORE, W[:700], W[:700][::-1], BEFORE[::-1], W, AFTER)
    assert efforts(line(W), act) == [pytest.approx(LEN / 2, abs=3)]


def test_short_false_start_is_not_part_of_the_effort():
    act = track(BEFORE, W[:50], W[:50][::-1], BEFORE[::-1], BEFORE, W, AFTER, pauses=[(330, 600)])
    assert efforts(line(W), act) == [pytest.approx(LEN / 2, abs=3)]


def test_repeats_in_one_activity():
    act = track(BEFORE, W, AFTER, AFTER + [0, 400], BEFORE + [0, 400], BEFORE, W, AFTER, AFTER + [0, 400], BEFORE + [0, 400], BEFORE, W)
    assert len(efforts(line(W), act)) == 3


def test_laps_of_a_loop():
    loop = arc(0, 360)
    act = track(arc(-60, 0), loop, loop, loop, arc(0, 40))
    got = efforts(line(loop), act)
    assert len(got) == 3 and all(g == pytest.approx(2 * math.pi * 250 / 2, abs=5) for g in got)
    assert efforts(line(loop[::-1]), act) == []
    assert efforts(line(loop), track(arc(0, 300))) == []


@pytest.mark.parametrize("seed", range(8))
def test_gps_error(seed):
    act = track(BEFORE, W, AFTER, noise=8, seed=seed)
    assert efforts(line(W), act) == [pytest.approx(LEN / 2, rel=.04)]


def test_parallel_trail_is_not_the_segment():
    assert efforts(line(W), track(BEFORE + [0, 60], W + [0, 60], AFTER + [0, 60])) == []
    # Joins the line only at both ends
    bow = np.column_stack([np.linspace(0, W[-1, 0], 500), np.zeros(500)])
    bow[:, 1] = np.linspace(0, W[-1, 1], 500) + 500 * np.sin(np.linspace(0, np.pi, 500))
    assert efforts(line(W), track(BEFORE, bow, AFTER)) == []


@pytest.mark.parametrize("speed,every", [(1.0, 1), (2.0, 10), (6.0, 1), (9.0, 8), (15.0, 1)])
def test_sampling_rates(speed, every):
    act = track(BEFORE, W, AFTER, speed=speed, every=every)
    assert efforts(line(W), act) == [pytest.approx(LEN / speed, abs=.03 * LEN / speed + 2)]


def without(act, a, b):
    d = act["detail"]
    keep = [i for i, v in enumerate(d["d"]) if not a < v < b]
    out = {k: v and [v[i] for i in keep] for k, v in d.items()}
    return {**act, "detail": out, "points": len(keep)}


def test_holes_in_the_recording():
    lead = float(np.hypot(*np.diff(np.vstack([BEFORE, W[:1]]), axis=0).T).sum())
    act = track(BEFORE, W, AFTER)
    assert efforts(line(W), without(act, lead + 600, lead + 900)) == [pytest.approx(LEN / 2, abs=3)]
    assert efforts(line(W), without(act, lead + 400, lead + 1500)) == []      # most of it is a guess: not timed


def test_pauses_count_inside_but_not_at_the_ends():
    lead = float(np.hypot(*np.diff(np.vstack([BEFORE, W[:1]]), axis=0).T).sum())
    inside = track(BEFORE, W, AFTER, pauses=[(lead + 1000, 600)])
    assert efforts(line(W), inside) == [pytest.approx(LEN / 2 + 600, abs=4)]
    at_start = track(BEFORE, W, AFTER, pauses=[(lead - 8, 900)])
    assert efforts(line(W), at_start) == [pytest.approx(LEN / 2, abs=10)]
    at_end = track(BEFORE, W, AFTER, pauses=[(lead + LEN + 8, 900)])
    assert efforts(line(W), at_end) == [pytest.approx(LEN / 2, abs=10)]


def test_detour():
    side = np.vstack([W[1000], W[1000] + [10, 60], W[1000]])
    assert len(efforts(line(W), track(BEFORE, W[:1001], side, W[1001:], AFTER))) == 1
    far = np.vstack([W[1000], W[1000] + [10, 200], W[1000]])
    assert efforts(line(W), track(BEFORE, W[:1001], far, W[1001:], AFTER)) == []


def test_heart_rate_is_weighted_by_time():
    d = {"t": [0, 10, 20, 30], "hr": [100, 100, 160, 160]}
    assert sg.mean_hr(d, 0, 30) == pytest.approx((100 * 20 + 160 * 10) / 30)
    assert sg.mean_hr(d, 20, 30) == 160
    assert sg.mean_hr({"t": [0, 10], "hr": None}, 0, 10) is None


# ------------------------------------------------------------ climbs and the API

def hill(at):
    """Flat for 400 m, then 10% up for 1 km, then flat."""
    return 100 + .1 * np.clip(at - 400, 0, 1000)


def entry(aid, start, category="hike", kind="hiking"):
    return {"id": aid, "name": f"Outing {aid}", "category": category, "type": kind, "start": start}


def store(acts):
    s = SimpleNamespace(lock=__import__("threading").Lock(), updated=1.0, index=[], acts={})
    for i, a in enumerate(acts):
        aid = f"a{i}"
        s.acts[aid] = {**a, "id": aid}
        s.index.append(entry(aid, 1_000_000 + i * 86_400))
    return s


def test_climb_is_found_without_the_flat_parts():
    tr = sg.Track(track(W, e=hill))
    (a, b), = sg.climbs(tr)
    at = np.cumsum(tr.step)
    assert at[a] == pytest.approx(400, abs=40) and at[b] == pytest.approx(1400, abs=40)


def test_repeated_climb_is_suggested_once():
    s = store([track(W, e=hill, noise=4, seed=i) for i in range(4)] + [track(W[::-1], e=lambda at: hill(LEN - at))])
    book = sg.Book()
    got = sg.suggest(s.index, s.acts, [], book.track)
    assert len(got) == 1 and got[0]["outings"] == 4 and got[0]["gain"] == pytest.approx(100, abs=8)
    assert sg.suggest(s.index[:2], s.acts, [], book.track) == []
    climb = sg.Line(*np.array(got[0]["coords"]).T)
    assert sg.suggest(s.index, s.acts, [climb], book.track) == []       # already a segment


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(sg, "DATA_DIR", tmp_path / "userdata")
    monkeypatch.setattr(sg, "book", sg.Book())
    app = FastAPI()
    app.include_router(sg.router, prefix="/api")
    app.state.store = store([track(BEFORE, W, AFTER, speed=2 + i / 2, hr=lambda t: 140) for i in range(3)])
    return TestClient(app)


def new(client, **kw):
    n = len(client.app.state.store.acts["a0"]["detail"]["t"])
    return client.post("/api/segments", json={"name": " Long hill ", "activity_id": "a0", "start": 55, "end": n - 60, **kw})


def test_create_rank_rename_delete(client):
    r = new(client)
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["name"] == "Long hill" and s["efforts"] == 3 and [e["activity"] for e in s["list"]] == ["a2", "a1", "a0"]
    assert s["list"][0]["rank"] == 1 and s["list"][0]["of"] == 3 and s["list"][0]["hr"] == 140
    mine = client.get("/api/segments/activity/a1").json()["efforts"]
    assert [(e["rank"], e["segment_name"]) for e in mine] == [(2, "Long hill")]
    # A new activity is matched by itself
    st = client.app.state.store
    st.acts["n"] = {**track(BEFORE, W, AFTER, speed=5), "id": "n"}
    st.index.insert(0, entry("n", 2_000_000))
    assert client.get(f"/api/segments/{s['id']}").json()["list"][0]["activity"] == "n"
    assert client.patch(f"/api/segments/{s['id']}", json={"name": "Hill"}).json()["name"] == "Hill"
    assert client.request("DELETE", f"/api/segments/{s['id']}", json={}).status_code == 200
    assert client.get("/api/segments").json() == {"segments": []}


def test_kinds_are_ranked_apart(client):
    client.app.state.store.index[2]["category"] = "ride"
    got = {e["activity"]: (e["rank"], e["of"]) for e in new(client).json()["list"]}
    assert got == {"a2": (1, 1), "a1": (1, 2), "a0": (2, 2)}


@pytest.mark.parametrize("bad", [{"name": ""}, {"name": "x" * 81}, {"start": 300, "end": 100}, {"start": 55, "end": 60}, {"end": 10 ** 9},
                                 {"end": "x"}, {"start": -1}, {"extra": 1}])
def test_bad_input_is_refused(client, bad):
    assert new(client, **bad).status_code == 422
    assert client.get("/api/segments").json() == {"segments": []}


def test_other_sites_cannot_change_anything(client):
    body = '{"name":"x","activity_id":"a0","start":55,"end":300}'
    js = {"content-type": "application/json"}
    assert client.post("/api/segments", content=body, headers={"content-type": "text/plain"}).status_code == 415
    assert client.post("/api/segments", content=body, headers={**js, "origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/segments", content=body, headers={**js, "origin": "null"}).status_code == 403
    assert client.post("/api/segments", content=body, headers={**js, "sec-fetch-site": "same-site"}).status_code == 403
    assert client.post("/api/segments", content=body, headers={**js, "host": "evil.example", "origin": "http://evil.example"}).status_code == 403
    assert client.delete("/api/segments/1").status_code == 415
    assert client.post("/api/segments", content=body, headers={**js, "origin": "http://testserver", "sec-fetch-site": "same-origin"}).status_code == 201
