import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent.parent / "pipeline")]
import terrain as build  # noqa: E402  (pipeline/terrain.py)
import terrain_grid  # noqa: E402
from app.features import terrain as T  # noqa: E402

built = pytest.mark.skipif(not T._path("slope").exists() or not T._path("horizon").exists(), reason="terrain not built")


def test_sun_position_reference():
    # NREL Solar Position Algorithm worked example: zenith 50.11162, azimuth 194.34024
    when = datetime(2003, 10, 17, 12, 30, 30, tzinfo=timezone(timedelta(hours=-7)))
    alt, az = T.sun_position(when, 39.742476, -105.1786)
    assert alt == pytest.approx(90 - 50.11162, abs=0.02)
    assert az == pytest.approx(194.34024, abs=0.02)


# US Naval Observatory, rise and set in EST (aa.usno.navy.mil/api/rstt/oneday)
@pytest.mark.parametrize("day,lat,lon,rise,sets", [
    (date(2026, 12, 21), 44.48, -73.21, "07:26", "16:16"),
    (date(2026, 6, 21), 44.48, -73.21, "04:08", "19:41"),
    (date(2026, 3, 10), 44.0, -71.5, "06:07", "17:46")])
def test_sunrise_sunset(day, lat, lon, rise, sets):
    est = timezone(timedelta(hours=-5))
    for got, want in zip(T.sunrise_sunset(day, lat, lon), (rise, sets)):
        t = datetime.fromtimestamp(got, est)
        assert abs(t.hour * 60 + t.minute + t.second / 60 - int(want[:2]) * 60 - int(want[3:])) <= 1.5


def test_grid_is_snapped_and_covers_the_region():
    g = terrain_grid.spec()
    w, s, e, n = g["bounds"]
    assert all(v % 10 == 0 for v in g["bounds"])
    assert (e - w, n - s) == (g["width"] * 10, g["height"] * 10)
    assert T.merc(-73.5, 45.02)[0] >= w and T.merc(-73.5, 45.02)[1] <= n


def test_slope_classes():
    assert T.slope_class([0, 19.9, 20, 24.9, 25, 30, 35, 40, 45, 80]).tolist() == [0, 0, 1, 1, 2, 3, 4, 5, 6, 6]


def test_horizon_of_a_wall():
    """A 100 m wall, 500 m to the east: skyline there is atan(100/500), and nothing to the west."""
    n, pad, res = 40, 400, 14.0
    z = np.zeros((n + 2 * pad, n + 2 * pad), "float32")
    z[:, pad + 20 + round(500 / res):] = 100
    a = build.horizon_angles([z, z, z], pad, 20, 20, 1, 1, [90, 270, 180], res)[:, 0, 0] if build.FAR < pad * res else None
    if a is None:  # keep the rays inside the test array
        far, build.FAR = build.FAR, pad * res * .9
        try:
            a = build.horizon_angles([z, z, z], pad, 20, 20, 1, 1, [90, 270, 180], res)[:, 0, 0]
        finally:
            build.FAR = far
    assert a[0] == pytest.approx(np.degrees(np.arctan(100 / 500)), abs=0.3)
    assert a[1] < 0.1 and a[2] < 0.1


def test_grid_block_on_a_plane(tmp_path):
    """A plane tilted 30 degrees towards the south-east: slope, aspect, curvature and shelter follow."""
    g = terrain_grid.spec()
    n = 300
    size = n + 2 * build.PAD
    r, c = np.mgrid[0:size, 0:size].astype("float32")
    res = 10 * float(T.cos_lat(g["bounds"][3]))
    z = 5000 - np.tan(np.radians(30)) * (c + r) / np.sqrt(2) * res   # falls towards +col (east) and +row (south)
    np.save(tmp_path / "d.npy", z.astype("float32"))
    build.G.update(g=g, dem=str(tmp_path / "d.npy"))
    _, out = build.grid_block((0, 0, 100, 100))
    mid = {k: float(v[50, 50]) for k, v in out.items()}
    assert mid["slope"] == pytest.approx(30, abs=0.2)
    assert mid["aspect"] == pytest.approx(135, abs=1)
    assert abs(mid["tpi"]) < 0.2 and abs(mid["curv_plan"]) < 0.05
    assert mid["sx_315"] == pytest.approx(29.5, abs=1)    # wind from the north-west: in the lee
    assert mid["sx_135"] == pytest.approx(-29.5, abs=1)   # wind from the south-east: facing it


@built
def test_known_summits():
    # Mt Mansfield, Camels Hump, Mt Washington, Jay Peak
    for lat, lon, height in [(44.5437, -72.8143, 1339), (44.3196, -72.8863, 1244), (44.2706, -71.3033, 1917), (44.9242, -72.5256, 1176)]:
        x, y = T.merc(lon, lat)
        z, _ = T.read_window("dem", (x - 150, y - 150, x + 150, y + 150))
        assert np.nanmax(z) == pytest.approx(height, abs=8)


@built
def test_bits_match_sun_hours():
    """The tile the browser gets and the Python function agree."""
    import gzip
    z, d = 14, date(2026, 1, 15)
    s = 2 * T.ORIGIN / 2 ** z
    x, y = T.merc(-72.8143, 44.5437)
    tx, ty = int((x + T.ORIGIN) // s), int((T.ORIGIN - y) // s)
    raw = np.frombuffer(gzip.decompress(T.sun_tile(d.isoformat(), z, tx, ty).body), "uint8").reshape(-1, 8192)
    hours = np.unpackbits(raw[:-1], axis=1).sum(0).reshape(256, 256) * T.STEP / 60
    assert np.unpackbits(raw[-1]).all()
    assert np.abs(hours - T.sun_hours(T.tile_bounds(z, tx, ty), d, (256, 256))).mean() < 0.05


def test_prune_keeps_only_the_current_tiles(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "TILES", tmp_path)
    monkeypatch.setattr(T, "_stamp", lambda: "2")
    monkeypatch.setattr(T, "_path", lambda layer: tmp_path)
    for d in ("1/slope", "2/slope", "2/sun/2026-01-01"):
        (tmp_path / d).mkdir(parents=True)
    T.prune()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2"] and (tmp_path / "2/sun/2026-01-01").exists()
    T.prune(keep_days=-1)
    assert not (tmp_path / "2/sun/2026-01-01").exists() and (tmp_path / "2/slope").exists()


@built
def test_horizon_profile():
    """The skyline the Sun & Moon tool reads: low all round from a summit, a high ridge from a valley, nothing outside the data."""
    import json
    from fastapi import HTTPException
    top = json.loads(T.horizon(lat=44.5439, lon=-72.8143).body)                 # Mount Mansfield summit
    assert len(top["deg"]) == T.AZ_N and max(top["deg"]) < 8
    low = json.loads(T.horizon(lat=44.47, lon=-72.92).body)                     # a valley near Jericho: ridge to the WSW
    worst = low["deg"].index(max(low["deg"]))
    assert max(low["deg"]) > 15 and 220 <= low["az0"] + low["step"] * worst <= 270
    with pytest.raises(HTTPException) as e:
        T.horizon(lat=40, lon=-100)
    assert e.value.status_code == 404


def test_trees_block_the_view():
    """20 m trees 100 m to the west: the skyline that way is atan(18.3 / 100). Nothing to the east."""
    pad, res = 220, 7.0
    surf = np.zeros((2 * pad + 1, 2 * pad + 1), "float32")
    surf[:, pad - round(100 / res)] = 20
    eye = np.full((1, 1), T.EYE, "float32")
    west, east = (float(T._trees(surf, eye, pad, az, res)[0, 0]) for az in (270, 90))
    assert west == pytest.approx(np.degrees(np.arctan((20 - T.EYE) / (round(100 / res) * res))), abs=0.5)
    assert east < 0
    assert T.view_class([0.2, 1, 2, 4, 9, np.nan]).tolist() == [1, 2, 3, 4, 0, 0]


@built
def test_view_from_a_summit_and_the_woods():
    """Mansfield's summit sees the winter sunset over the horizon; under the trees of a valley floor, nothing does."""
    import json
    sunset = 236
    x, y = T.merc(-72.8143, 44.5439)
    top = T.view((x - 50, y - 50, x + 50, y + 50), sunset)
    assert np.nanmin(top) < 1
    hz = json.loads(T.horizon(lat=44.5439, lon=-72.8143).body)
    assert len(hz["trees"]) == T.AZ_N and all(t >= d for t, d in zip(hz["trees"], hz["deg"]))
    spots = T.viewpoints(az=sunset, w=-72.90, s=44.48, e=-72.75, n=44.58, limit=5)["spots"]
    rank = lambda s: s["skyline_deg"] + T.WALK_COST * min((s["parking_m"] if s["parking_m"] is not None else 8000) / 1000, 8)
    assert spots and all(s["skyline_deg"] <= T.VIEW_CLASSES[-1][0] and s["kind"] in ("open", "ledge") for s in spots)
    assert rank(spots[0]) <= min(rank(s) for s in spots) + .1                     # best first, a long walk costing a little


def test_a_ledge_in_the_trees_sees_out():
    """Standing in 20 m trees at the lip of a 40 m drop to the west: the trees below are under your eyes, so the view west is open.
    The same trees on flat ground block it."""
    pad, res = 220, 10.0
    n = 2 * pad + 1
    ground = np.zeros((n, n), "float32")
    ground[:, :pad] = -40                                    # everything west of you is 40 m lower: a cliff
    trees = np.full((n, n), 20, "float32")
    eye = np.full((1, 1), T.EYE, "float32")
    west = float(T._trees(ground + trees, eye, pad, 270, res, ground)[0, 0])
    assert west < 0                                          # the treetops below the cliff are under the line of sight
    flat = np.zeros((n, n), "float32")
    assert float(T._trees(flat + trees, eye, pad, 270, res, flat)[0, 0]) > 20   # in flat woods your own trees block
    assert float(T._trees(ground + trees, eye, pad, 270, res)[0, 0]) > 20      # without ground (old behaviour) the ledge is blocked


def test_bare_hardwoods_are_seen_through_in_winter():
    """20 m hardwoods 50 m to the west: they block in summer, not in winter (inside SEE_THROUGH_M). The same trees as conifers block in both,
    and hardwoods further out than SEE_THROUGH_M block in winter too."""
    pad, res = 220, 10.0
    n = 2 * pad + 1
    ground = np.zeros((n, n), "float32")
    eye = np.full((1, 1), T.EYE, "float32")
    def west(col_m, hardwood, leaf_on):
        surf = ground.copy(); surf[:, pad - round(col_m / res)] = 20
        near = surf if leaf_on or not hardwood else ground       # what _surface builds: bare hardwoods are ground leaf-off
        return float(T._trees(surf, eye, pad, 270, res, ground, near)[0, 0])
    assert west(50, True, True) > 15 and west(50, True, False) < 0
    assert west(50, False, False) > 15
    assert west(T.SEE_THROUGH_M + 50, True, False) > 5
