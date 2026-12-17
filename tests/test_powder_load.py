"""The rules behind the powder map, on made-up weather and made-up ground. No files, no network."""
import math

import numpy as np
import pytest

pytest.importorskip("numba")
from pipeline import powder_load as P
from pipeline import powder_weather as W

N = 24 * 20


def weather(**kw):
    w = {"temp": -12., "rain": 0., "snow": 0., "swe": 0., "wind": 2., "deg": 270.}
    out = {k: np.full(N, float(kw.get(k, v))) for k, v in w.items()}
    out["snow"][24:34], out["swe"][24:34] = 3., 2.      # 30 cm, 20 mm of water
    return out


def run(w):
    return P.budget(w["temp"], w["rain"], w["snow"], w["swe"], w["wind"], w["deg"])


def test_threshold_and_transport():
    assert 7 < P.threshold(-20.) < P.threshold(-5.) < P.threshold(0.) < 10
    assert P.carry(5., -10.) == 0
    assert 12 < P.carry(20., -10.) / P.carry(10., -10.) < 20          # about the fourth power


def test_calm_moves_nothing_and_wind_moves_no_more_than_fell():
    assert run(weather())[0].sum() == 0
    blown = run(weather(wind=15))
    assert 0 < blown[3].sum() <= 30.01
    assert blown[4] == pytest.approx(30)
    assert blown[0].argmax() == 6 and blown[0][6] == pytest.approx(blown[0].sum())      # booked under west


def test_direction_is_shared_between_sectors():
    m = run(weather(wind=15, deg=292.5))[3]
    assert m[6] == pytest.approx(m[7], rel=.01) and m[:6].sum() == 0


def test_thaw_locks_the_snow_and_ends_its_life():
    w = weather()
    w["temp"][40:46] = 4
    w["wind"][60:] = 20
    m, _, tot, plain, fell, life = run(w)
    assert plain.sum() == 0 and fell == pytest.approx(30)
    assert life[45] == 0 and life[39] < .1 and life[46] == 1
    assert tot < fell * .1                     # hardly any of it stayed dry


def test_rain_ends_it_too_but_a_warm_hour_does_not():
    w = weather()
    w["rain"][40:43] = .5
    assert run(w)[5][41] == 0
    w = weather()
    w["temp"][40] = 1.5
    assert run(w)[5][39] == 1


def test_powder_days():
    cold = weather()
    d = lambda w, sun=0., bare=False: P.powder_days(w["temp"], w["rain"], w["snow"], w["wind"], w["swe"], np.full(N // 24, sun), bare)
    shade = d(cold)
    assert 4 < shade < 10                      # 30 cm ages to 10 in about six cold days
    assert d(cold, sun=14.) < 2 < shade        # strong sun on the slope spoils it at -12
    assert d(cold, sun=5.) == shade            # weak sun does not
    windy = weather(wind=18)
    assert d(windy) == shade and d(windy, bare=True) < shade / 2
    thaw = weather()
    thaw["temp"][72:80] = 3
    assert d(thaw) < 3


def test_sun_warming():
    assert P.sun_warming(0) == 0 and P.sun_warming(1) == 0 and P.sun_warming(4) == 9


def ridge(wind_from=6, rough=1., height=60.):
    """A north-south ridge: wind from the west must load the east side."""
    n, pad = 41, P.PAD
    size = n + 2 * pad
    x = (np.arange(size) - size // 2) * 7.15
    z = np.tile(1000 - np.abs(x) * .5, (size, 1)).astype("float32")
    up = np.degrees(np.arctan(.5))
    sx = np.zeros((8, size, size), "float32")
    sx[6], sx[2] = np.where(x > 0, up, -up), np.where(x < 0, up, -up)
    one = np.ones((size, size), "float32")
    moved, lee = np.zeros((1, 10, 2, 2, 8), "float32"), np.zeros((1, 10, 2, 2, 8), "float32")
    moved[..., wind_from], lee[..., wind_from] = .4, .5
    days = np.full((1, 10, 2, 2, 5, 5, 2), 20, "float32")
    days[..., 1] = 5
    load, pd = np.zeros((1, n, n), "float32"), np.zeros((1, n, n), "float32")
    P._pixels(z, sx, one * rough, one * 0, one * 27, one, one, 0., 0., 0., 0., 0., 0., P.SHARE, P.STEPS, 7.15, pad, moved, lee, days, P.LEVELS, P.SUN_W, P.SUN_S, load, pd)
    return load[0, n // 2], pd[0, n // 2]


def test_the_lee_side_is_loaded_and_the_windward_side_scoured():
    west = ridge(6)[0]
    assert west[24] > .5 and west[16] < -.2
    assert west[22] > west[40]                  # most of it close under the crest
    east = ridge(2)[0]
    assert east[16] > .5 and east[24] < -.2


def test_forest_damps_it_but_lee_still_gets_more():
    f, o = ridge(6, rough=.1)[0], ridge(6)[0]
    assert 0.05 < f[24] < o[24] / 2
    assert ridge(6, rough=.1)[1][16] > ridge(6)[1][16]      # soft snow lasts longer in the trees than on a bare windward slope


def test_roughness():
    r = P.roughness(np.array([0, 100, 100, 100]), np.array([0, 15, 15, 1]), np.array([1, .7, .1, 1]))
    assert r[0] == 1 and r[3] == 1 and r[2] < r[1] < .25


def test_height_correction():
    z = np.zeros((1, 1), "float32")
    p = {"t2m": z, "t925": z - 2, "t850": z - 6, "z850": z + 1450, "precip": z + 2, "sun": z, "u10": z + 2, "v10": z, "u80": z + 4, "v80": z,
         "u925": z + 10, "v925": z, "u850": z + 20, "v850": z}
    low, high = (W.at_height(p, z + 500, np.full((1, 1), e, "float32")) for e in (500, 1300))
    assert low["temp"][0, 0] == pytest.approx(0) and high["temp"][0, 0] < -2.5
    assert low["wind"][0, 0] == pytest.approx(2) and 15 < high["wind"][0, 0] < 20 and high["dir"][0, 0] == pytest.approx(270)
    assert high["snow"][0, 0] > low["snow"][0, 0]
    warm_aloft = dict(p, t2m=z - 3, t925=z + 4, t850=z + 3)
    ice = W.at_height(warm_aloft, z + 100, np.full((1, 1), 100, "float32"))
    assert ice["swe"][0, 0] == 0 and ice["rain"][0, 0] > 0


def test_cell_and_hours():
    r, c = W.cell(44.3, -72.3)
    lon, lat = W.cell_lonlat()
    i, j = round(float(r)), round(float(c))
    assert abs(lat[i, j] - 44.3) < .03 and abs(lon[i, j] + 72.3) < .03
    t = W.hours("2526")
    assert len(t) == 181 * 24 and math.isclose(t[0], 1761955200)


def test_storms_are_split_at_dry_gaps():
    s = np.zeros((300, 1))
    s[10:30], s[36:40], s[100:110] = .5, .5, 1
    assert W.split_storms(s[:, 0]) == [(10, 40), (100, 110)]
