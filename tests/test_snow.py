"""Snowpack rules, height correction and parsing. No network."""
import json
import math
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from app.features import _snow_grids as grids
from app.features import _snow_obs as obs
from app.features import _snow_point as p
from app.features import snow

T0 = 1_700_000_000


def weather(hours, **over):
    """Constant cold, calm, dry hours; override with {name: {slice or index: value}}."""
    w = {"time": T0 + 3600 * np.arange(hours), **{k: np.full(hours, v, float) for k, v in
         dict(temp=-8, rain=0, glaze=0, swe=0, snow=0, wind=2, gust=4, dir=270).items()}}
    for k, changes in over.items():
        for at, v in changes.items():
            w[k][at] = v
    return w


# ------------------------------------------------------------ thaw, rain, crusts
def test_cold_dry_spell_has_no_crust():
    a = p.analyze(weather(100, snow={slice(10, 20): 1}), 100, 50)
    assert a["last_thaw"] is None and a["crusts"] == [] and a["new_snow_cm"] == 10 and not a["surface_wet"]
    assert a["summary"] == {"base": "shallow", "surface": "some new snow", "crust": None, "thaw": None}


def test_rain_then_freeze_then_snow():
    w = weather(100, temp={slice(20, 30): 3}, rain={slice(20, 30): .5}, snow={slice(5, 10): 2, slice(40, 50): 2})
    a = p.analyze(w, 100, 40)
    assert a["last_thaw"]["kind"] == "rain" and a["last_thaw"]["rain_mm"] == 5 and not a["last_thaw"]["ongoing"]
    assert a["new_snow_cm"] == 20                       # the 10 cm before the rain doesn't count
    c = a["crusts"][0]
    assert c["kind"] == "rain crust" and c["formed"] == w["time"][30] and c["buried_cm"] == 20
    assert a["summary"]["surface"] == "powder"


def test_dry_thaw_makes_melt_freeze_crust():
    a = p.analyze(weather(60, temp={slice(20, 26): 2}), 60)
    assert a["crusts"][0]["kind"] == "melt-freeze crust" and a["summary"]["surface"] == "crust"


def test_two_mild_hours_are_not_a_thaw():
    assert p.analyze(weather(60, temp={slice(20, 22): 1.5}), 60)["last_thaw"] is None


def test_still_wet_until_it_freezes():
    a = p.analyze(weather(40, temp={slice(20, 40): 2}), 40)
    assert a["surface_wet"] and a["crusts"] == [] and a["last_thaw"]["ongoing"] and a["summary"]["surface"] == "wet"
    b = p.analyze(weather(40, temp={slice(20, 30): 2, slice(30, 40): -.5}), 40)   # cooler, but not below FREEZE_C
    assert b["surface_wet"]


def test_freezing_rain_crust():
    a = p.analyze(weather(50, rain={slice(10, 15): 1}, glaze={slice(10, 15): 1}), 50)
    assert a["last_thaw"]["kind"] == "freezing rain" and a["crusts"][0]["kind"].startswith("ice")


def test_future_hours_are_ignored():
    w = weather(100, snow={slice(60, 80): 3}, temp={slice(85, 95): 5})
    a = p.analyze(w, 50)
    assert a["new_snow_cm"] == 0 and a["last_thaw"] is None and a["wind"] is None


# ------------------------------------------------------------ wind
def test_west_wind_loads_east():
    t = p.transport(weather(60, snow={slice(0, 10): 1}, wind={slice(10, 30): 12}), 60, 60)
    assert (t["from"], t["loaded"], t["scoured"]) == ("W", "E", "W") and t["steadiness"] == 1
    assert t["equiv_hours"] == pytest.approx(20) and t["strength"] == "strong"


def test_no_transport_without_loose_snow():
    wind = {slice(10, 30): 12}
    assert p.transport(weather(60, wind=wind), 60, 60) is None                                          # nothing fell
    assert p.transport(weather(60, snow={slice(0, 8): 1}, temp={8: 2}, wind=wind), 60, 60) is None      # got wet first
    assert p.transport(weather(90, snow={slice(0, 8): 1}, wind={slice(70, 80): 12}), 90, 90) is None    # too old
    assert p.transport(weather(60, snow={slice(0, 8): 1}, wind={slice(8, 30): 6}), 60, 60) is None      # too weak


def test_strong_hours_dominate_direction():
    w = weather(60, snow={slice(0, 10): 1}, wind={slice(10, 30): 8, slice(30, 40): 20}, dir={slice(10, 30): 90, slice(30, 40): 315})
    t = p.transport(w, 60, 60)
    assert t["from"] == "NW" and t["loaded"] == "SE" and .5 < t["steadiness"] < 1


def test_direction_averages_across_north():
    t = p.transport(weather(60, snow={slice(0, 10): 1}, wind={slice(10, 30): 12}, dir={slice(0, 20): 350, slice(20, 60): 10}), 60, 60)
    assert t["from"] == "N"


def test_snow_since_wind():
    a = p.analyze(weather(60, snow={slice(0, 10): 1, slice(40, 50): 1}, wind={slice(20, 30): 12}), 60)
    assert a["snow_since_wind_cm"] == 10 and a["last_strong_wind"] == T0 + 29 * 3600


def test_drifts_from_before_a_soaking_are_left_out():
    w = weather(100, snow={slice(0, 10): 1, slice(50, 60): 1}, wind={slice(10, 20): 15, slice(60, 70): 10}, dir={slice(0, 30): 180},
                temp={slice(30, 36): 4}, rain={slice(30, 36): 1})
    assert p.analyze(w, 100)["wind"]["from"] == "W"
    assert p.transport(w, 100, 100)["from"] == "S"   # the plain window still sees both


def test_density():
    cold = p.analyze(weather(30, snow={slice(0, 5): 1.8}, swe={slice(0, 5): 1}), 30)["density"]
    assert cold == {"ratio": 18, "temp": -8, "hint": "light and dry"}
    assert p.snow_ratio(0) < 1 < p.snow_ratio(-10) < p.snow_ratio(-14)


# ------------------------------------------------------------ height
def cell(**over):
    h = dict(temperature_2m=0., precipitation=1., snowfall=0., rain=1., snow_depth=0., wind_speed_10m=3., wind_gusts_10m=6., wind_direction_10m=270.,
             temperature_925hPa=0., wind_speed_925hPa=10., wind_direction_925hPa=270., geopotential_height_925hPa=750.,
             temperature_850hPa=-5., wind_speed_850hPa=20., wind_direction_850hPa=270., geopotential_height_850hPa=1450.)
    return {"elev": 750, "hourly": {"time": [T0], **{k: [v] for k, v in {**h, **over}.items()}}}


def test_colder_and_snowier_higher_up():
    low, high = p.at_height(cell(temperature_2m=3.), 750), p.at_height(cell(temperature_2m=3.), 1450)
    assert low["temp"][0] == 3 and high["temp"][0] == pytest.approx(-2)
    assert low["snow"][0] == 0 and low["rain"][0] == 1
    assert high["rain"][0] == 0 and high["snow"][0] == pytest.approx(p.snow_ratio(-2))


def test_inversion_is_kept():
    assert p.at_height(cell(temperature_2m=-10., temperature_925hPa=-10., temperature_850hPa=2.), 1450)["temp"][0] == pytest.approx(2)


def test_freezing_rain_from_warm_air_above():
    w = p.at_height(cell(temperature_2m=-3., temperature_925hPa=-3., temperature_850hPa=4.), 750)
    assert w["glaze"][0] == 1 and w["snow"][0] == 0 and w["rain"][0] == 1


def test_ridge_wind_and_missing_levels():
    assert p.at_height(cell(), 750)["wind"][0] == pytest.approx(3)
    assert p.at_height(cell(), 1450)["wind"][0] == pytest.approx(20)
    w = p.at_height(cell(**{k: None for k in p.ALOFT}), 1450)
    assert w["wind"][0] == pytest.approx(3) and w["temp"][0] == pytest.approx(-4.55)


def test_direction_is_where_it_comes_from():
    assert p.direction(*p._vec(5, 300)) == pytest.approx(300)
    u, v = grids.hrrr_to_earth(np.array(10.), np.array(0.), np.array(-97.5))
    assert (u, v) == (10, 0)
    u, v = grids.hrrr_to_earth(np.array(10.), np.array(0.), np.array(-72.8))   # east of the grid's centre the grid leans
    assert np.hypot(u, v) == pytest.approx(10) and v < 0


def test_cells_round_and_bulk_shares_requests(monkeypatch):
    assert p.cell_of(44.5439, -72.8142) == (44.55, -72.8)
    asked = []
    monkeypatch.setattr(p, "cells", lambda cs, ttl=0: asked.append(set(cs)) or {})
    assert p.transport_winds([(44.551, -72.801, 900), (44.549, -72.799, 1000)]) == [{"missing": True}] * 2
    assert asked == [{(44.55, -72.8)}]


# ------------------------------------------------------------ stations and warnings
def test_acis_numbers():
    assert [obs._num(x) for x in ("M", "T", "4.0A", "0", "S", "")] == [None, 0, 4, 0, None, None]


def test_correction_needs_similar_height():
    s = [np.array([x]) for x in (44.5, -72.8, 1200., 30., 0.)]
    near, low, far = obs.correct([44.5, 44.5, 43.6], [-72.8, -72.8, -71.0], [1200, 200, 1200], [0, 0, 0], *s)
    assert 20 < near < 30 and low < 2 and far < .5
    assert obs.correct([44.5], [-72.8], [300], [5], *(np.array([]) for _ in s)).tolist() == [5]


def test_stake_history():
    rows = [["2020-12-15", "20"], ["2021-12-14", "10"], ["2022-12-16", "30"], ["2023-12-15", "M"], ["2026-12-14", "10"], ["2026-12-15", "3"], ["2026-12-16", "M"]]
    s = obs.stake_rows({"data": rows}, date(2026, 12, 16))
    assert s["date"] == "2026-12-15" and s["age_days"] == 1 and s["depth_cm"] == 7.6
    assert s["years"] == 3 and s["median_cm"] == 50.8 and s["lower_years"] == 0


def test_nws_window(monkeypatch):
    t = datetime(2026, 12, 16, 18, tzinfo=timezone.utc)
    vals = [{"validTime": f"{(t + timedelta(hours=h)).isoformat()}/PT6H", "value": 10} for h in range(-6, 48, 6)]
    grid = {"properties": {"updateTime": "x", "elevation": {"value": 1000}, "gridId": "BTV", "snowfallAmount": {"uom": "wmoUnit:mm", "values": vals}}}
    monkeypatch.setattr(obs.fetch, "get_json", lambda u, ttl, **k: grid if u == "g" else {"properties": {"forecastGridData": "g"}})
    r = obs.nws_snow(44.5, -72.8, t)
    assert r["fc24_cm"] == 4 and r["fc48_cm"] == 8 and r["fc72_cm"] is None   # only 48 h are covered: no made-up total


# ------------------------------------------------------------ grids
def test_grid_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(grids, "DIR", tmp_path)
    a = np.tile(np.arange(grids.SHAPE[1], dtype="float32"), (grids.SHAPE[0], 1))
    grids.write("obs_24h", a, valid_from="2026-12-15T12:00Z", valid_to="2026-12-16T12:00Z", issued="", source="x")
    c = snow.corners()
    assert c[0][0] <= grids.REGION[0] and c[2][0] >= grids.REGION[2] and c[0][1] >= grids.REGION[3] and c[2][1] <= grids.REGION[1]
    mid = (c[0][0] + c[1][0]) / 2
    f = snow.fields([(44.3, mid), (40, -72)], ["snow24_cm", "fc24_cm"])
    assert f["snow24_cm"][0] == pytest.approx(grids.SHAPE[1] / 2 - .5) and np.isnan(f["snow24_cm"][1]) and np.isnan(f["fc24_cm"]).all()
    g = snow.fields_grid(["snow24_cm"], grids.Affine(10, 0, grids.TRANSFORM.c + 5000, 0, -10, grids.TRANSFORM.f - 5000), (20, 30))["snow24_cm"]
    assert g.shape == (20, 30) and g[0, 0] == pytest.approx(9.51, abs=.02)


def test_colors_transparent_below_first_step_and_without_data():
    c = snow.colorize(np.array([[np.nan, .05, .1, 500]]), snow.FALL["imperial"], snow.BLUES)[0]
    assert c[:, 3].tolist() == [0, 0, 255, 255] and tuple(c[2][:3]) == (0xd3, 0xe6, 0xfb)
    for s in snow.SCALES.values():
        assert all(len(v) <= (len(snow.WINDS) if s is snow.SCALES["wind"] else len(snow.BLUES)) and v == sorted(v) for v in s.values())


def test_snow_since_the_depth_reading():
    a = p.analyze(weather(50, snow={slice(10, 20): 1, slice(40, 45): 1}), 50, 30, T0 + 30 * 3600)
    assert a["since_depth_cm"] == 5 and a["depth_time"] == T0 + 30 * 3600 and a["summary"]["base"] == "shallow"


def test_forecast_radar_frames_colour_like_radar(tmp_path, monkeypatch):
    from app.features import _snow_grids as g
    monkeypatch.setattr(g, "RADAR_FC", tmp_path)
    rate = np.array([[np.nan, .01, .5, 2.0]], "float32")
    snow = np.array([[0, 1, 1, 0]], "float32")
    name = g._fc_save("20261230-120000-r3012", rate, snow)
    flag, r = g.radar_read(f"fc-{name}")
    assert flag.tolist() == [[-3, 0, 3, 1]]     # no data, model noise, snow, rain
    assert r[0, 3] == 2.0


def test_six_hour_slices_add_up_to_the_72h_analysis(tmp_path, monkeypatch):
    monkeypatch.setattr(grids, "DIR", tmp_path)
    snow._obs_scale.cache_clear()
    end = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
    one = np.ones(grids.SHAPE, "float32")
    names = []
    for k in range(12):
        t = end - timedelta(hours=6 * k)
        grids.write(f"obs6_{t:%Y%m%d%H}", one, valid_from=grids.iso(t - timedelta(hours=6)), valid_to=grids.iso(t), issued="", source="test")
        names.append(f"obs6_{t:%Y%m%d%H}")
    grids.write("obs_72h", one * 24, valid_from=grids.iso(end - timedelta(hours=72)), valid_to=grids.iso(end), issued="", source="test")
    assert float(np.nanmax(snow._sum(names))) == pytest.approx(24)        # 12 x 1 cm scaled to the 72 h total
    assert float(np.nanmax(snow._sum(names[:6]))) == pytest.approx(12)    # half way: half of it


def test_freezing_line_runs_between_cold_and_warm_not_along_the_border(tmp_path, monkeypatch):
    monkeypatch.setattr(grids, "DIR", tmp_path)
    a = np.full(grids.SHAPE, 3.0, "float32")
    a[:, : grids.SHAPE[1] // 2] = -3.0                       # west half below freezing
    grids.write("temp_00", a, valid_from="2026-12-30T12:00Z", valid_to="2026-12-30T12:00Z", issued="2026-12-30T12:00Z", source="test")
    g = json.loads(snow.freezing("temp_00", snow.stamp("temp_00")))["geometry"]
    lons = [p[0] for line in g["coordinates"] for p in line]
    mid = math.degrees((grids.TRANSFORM.c + grids.SHAPE[1] // 2 * grids.RES) / grids._R)
    assert len(g["coordinates"]) == 1 and max(abs(x - mid) for x in lons) < .01   # one north-south line in the middle


def test_snow_spread_by_height_moves_snow_uphill_without_adding_any(tmp_path, monkeypatch):
    monkeypatch.setattr(grids, "DIR", tmp_path)
    snow._orography.cache_clear()
    h, w = grids.SHAPE
    yy, xx = np.mgrid[0:h, 0:w]
    ground = 300 + 900 * np.exp(-((yy - h / 2) ** 2 + (xx - w / 2) ** 2) / (2 * 6 ** 2))     # a 1,200 m peak about 3 km wide
    grids.write("ground", ground.astype("float32"), valid_from="", valid_to="", issued="", source="test")
    zc, norm = snow._orography(snow.stamp("ground"))
    f = np.exp(snow.OROGRAPHY_K * (ground - zc)) / norm
    assert f[h // 2, w // 2] > 1.05 and f[h // 2, w // 2 + 12] < 1     # more on the top, less on the lower slopes
    win = np.s_[h // 2 - 20:h // 2 + 21, w // 2 - 20:w // 2 + 21]
    assert abs(f[win].mean() - 1) < .03                                  # around the peak, the total stays about the same
    assert np.allclose(f[:10, :10], 1, atol=.01)                         # flat ground: nothing changes
