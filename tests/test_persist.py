"""pipeline/persist_*.py: cloud mask, melt-out day, boosted trees, averaging over springs. No downloads, no data files."""
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("scipy")
pytest.importorskip("rasterio")
sys.path.insert(0, str(Path(__file__).parents[1] / "pipeline"))
import persist_model as pm  # noqa: E402
import persist_s2 as ps  # noqa: E402

DAYS = np.array([80, 90, 100, 110, 120, 130, 140])


def md(f, day=DAYS):
    m, g = pm.melt_day(np.array(f, "f4").reshape(len(f), 1), day)
    return float(m[0]), float(g[0])


def test_melt_day_between_the_last_snow_and_the_first_bare_view():
    m, g = md([1, 1, 1, 0, 0, 0, 0])
    assert 100 < m < 110 and g == 10
    assert md([1, 1, .6, 0, 0, 0, 0])[0] < m      # patchy snow in the last snowy view: gone sooner


def test_melt_day_with_clouds_has_a_longer_gap():
    n = np.nan
    m, g = md([1, 1, n, n, n, 0, 0])
    assert 90 < m < 130 and g == 40


def test_one_late_storm_or_missed_cloud_does_not_move_it():
    m = md([1, 1, 0, 0, 0, 0, 0])[0]
    assert md([1, 1, 0, 0, .9, 0, 0])[0] == pytest.approx(m)
    assert md([1, 0, 1, 1, 0, 0, 0])[0] > 110


def test_melt_day_unknown():
    n = np.nan
    assert np.isnan(md([0, 0, 0, 0, 0, 0, 0])[0])     # gone before the first view
    assert np.isnan(md([1, 1, 1, 1, 1, 1, 1])[0])     # still there in the last
    assert np.isnan(md([1, n, n, n, n, n, 0])[0])     # two views are not enough
    assert np.isnan(md([n] * 7)[0])


def test_yardstick_is_each_pixels_own():
    day = np.array([80, 85, 90, 120, 140, 150, 155])
    x = np.stack([np.array([.8, .8, .7, .2, -.5, -.5, -.5]), np.array([.1, .1, .12, 0, .05, .1, .1])], 1).astype("f4")
    bare, snowy = pm.yardstick(x, day)
    assert bare[0] == pytest.approx(-.5) and snowy[0] == pytest.approx(.8)
    assert snowy[1] - bare[1] < pm.MIN_RANGE      # an evergreen pixel that looks the same all year


def test_combine_weighs_by_gap_and_counts_years():
    res = np.array([[10, 10, np.nan], [10, -10, np.nan], [10, np.nan, np.nan]], "f4")
    gap = np.array([[5, 5, 5], [5, 30, 5], [5, 5, 5]], "f4")
    mean, n, share = pm.combine(res, gap)
    assert n.tolist() == [3, 2, 0] and share[0] == 1 and share[1] == .5
    assert 8 < mean[0] < 10 and mean[1] > 3 and np.isnan(mean[2])


def test_boost_learns_a_curve_and_an_interaction():
    rng = np.random.default_rng(0)
    X = rng.random((20000, 3)).astype("f4")
    y = 10 * X[:, 0] ** 2 + 5 * (X[:, 1] > .5) * X[:, 0] + rng.normal(0, .5, len(X))
    b = pm.Boost(trees=80, depth=4, leaf=50).fit(X[:15000], y[:15000])
    e = y[15000:] - b.predict(X[15000:])
    assert e.std() < .6 and b.gain.argmax() == 0 and b.gain[2] < b.gain[0] / 100


def test_tree_shade_looks_south():
    h = np.zeros((9, 9), "f4")
    h[5] = 20                                     # a row of trees; row 4 is just north of it, row 6 just south
    s = pm.tree_shade(h, 14)
    assert s[4, 4] > 50 and s[2, 4] > 20 and s[6, 4] == 0 and s[5, 4] == 0


def test_cloud_is_widened_but_a_bright_snow_patch_is_kept():
    scl = np.full((60, 60), 5, "u1")
    ndsi, swir = np.full((60, 60), -.5, "f4"), np.full((60, 60), .2, "f4")
    scl[10:20, 10:20] = 9                         # a cloud
    scl[40:48, 40:48] = 8; ndsi[40:48, 40:48] = .8; swir[40:48, 40:48] = .05       # snow called cloud
    ok = ps.good(scl, ndsi, swir)
    assert not ok[15, 15] and not ok[15, 24] and ok[15, 30]
    assert ok[44, 44] and ok[44, 50]


def test_folds_are_square_blocks():
    f = pm.fold((512, 1024, 512, 512), (512, 512))
    assert len(np.unique(f)) == 1
    assert len({int(pm.fold((r * 512, c * 512, 1, 1), (1, 1))[0, 0]) for r in range(6) for c in range(6)}) == 5


def test_regional_field_fills_gaps_and_keeps_level():
    tot, cnt = np.zeros((40, 40), "f4"), np.zeros((40, 40), "f4")
    tot[:, :20], cnt[:, :20] = 5 * 10, 10          # west half seen, 5 days late on average
    f = pm.smooth_field(tot, cnt, 3)
    assert f[20, 5] == pytest.approx(5, abs=.01) and f[20, 35] == pytest.approx(5, abs=.01)
