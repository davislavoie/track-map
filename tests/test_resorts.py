"""Reading ski reports. Small hand-made pages in the shape of the real ones; no network."""
import json
import re

import pytest

from app.features import _resorts_parse as p
from app.features import _resorts_roads as roads
from app.features import resorts

NOW = p.eastern(2026, 12, 16, 15)


def page(*blocks):
    return "<html><body><script>var junk = '99 / 99 Lifts';</script>" + "".join(f"<div>{b}</div>" for b in blocks) + "</body></html>"


# ------------------------------------------------------------ time
def test_eastern_time_follows_daylight_saving():
    assert p.eastern(2026, 12, 16, 12) - p.eastern(2026, 7, 16, 12) == 153 * 86400 + 3600
    assert p.eastern(2026, 3, 8, 3) - p.eastern(2026, 3, 8, 1) == 3600          # the night the clocks change


def test_date_without_a_year_is_the_latest_past_one():
    rx = r"(?P<mo>\w+) (?P<d>\d+) at (?P<h>\d+):(?P<mi>\d\d) " + p.AP
    assert p.stamp(rx, "December 16 at 10:32 AM", NOW) == p.eastern(2026, 12, 16, 10, 32)
    assert p.stamp(rx, "December 30 at 12:05 PM", p.eastern(2027, 1, 2)) == p.eastern(2026, 12, 30, 12, 5)


# ------------------------------------------------------------ one resort
def vail_page(updated="Updated December 16, 2026 at 4:45 AM EST", **inches):
    d = {"OverallSnowConditions": "Variable", "LastUpdatedText": updated,
         **{k: {"Inches": str(v), "Centimeters": "0"} for k, v in {"TwentyFourHourSnowfall": 3, "FortyEightHourSnowfall": 5, "SevenDaySnowfall": 5, "BaseDepth": 12, "CurrentSeason": 40, **inches}.items()}}
    return f"<script>FR.snowReportData = {json.dumps(d)}; FR.other = 1;</script>"


def test_vail():
    r = p.read("vail", vail_page(), NOW)
    assert (r["new24_cm"], r["new48_cm"], r["season_cm"], r["base_max_cm"]) == (7.6, 12.7, 101.6, 30.5)
    assert r["updated"] == p.eastern(2026, 12, 16, 4, 45)


def test_vail_missing_number_stays_missing():
    assert "new24_cm" not in p.read("vail", vail_page(TwentyFourHourSnowfall=""), NOW)


@pytest.mark.parametrize("bad", [vail_page(TwentyFourHourSnowfall=400), vail_page(FortyEightHourSnowfall=1), vail_page(updated="Updated soon"),
                                 vail_page(updated="Updated December 20, 2026 at 4:45 AM EST"), "<p>We have a new website!</p>", ""])
def test_vail_fails_visibly(bad):
    with pytest.raises(p.Unreadable):
        p.read("vail", bad, NOW)


def test_vail_lifts_both_spellings():
    feed = lambda on, off: "FR.TerrainStatusFeed = " + json.dumps({"IsSuccessful": True, "Lifts": [{"Status": on}, {"Status": off}, {"Status": off}],
                                                                 "GroomingAreas": [{"Trails": [{"IsOpen": True}, {"IsOpen": False}], "Lifts": []}]}) + ";"
    want = {"lifts_open": 1, "lifts_total": 3, "trails_open": 1, "trails_total": 2}
    assert p.vail_lifts(feed("Open", "Closed"), NOW) == p.vail_lifts(feed(1, 0), NOW) == want


JAY = ["Wednesday December 16 at 10:32 AM", "<a>Uphill travel</a>: Stateside route open to midway. More text.", "Last 24 Hours", '2 "', "Last 48 Hours", '2 "', "Last 7 Days", '3 "', "Season Total", '15 "',
       "Base Depth", '12 - 36 "', "Open Trails", "5 / 82", "Open Lifts", "2 / 9", "Primary Surface", "Powder"]


def test_jay():
    r = p.read("jay", page(*JAY), NOW)
    assert r["new24_cm"] == 5.1 and (r["base_min_cm"], r["base_max_cm"]) == (30.5, 91.4) and (r["lifts_open"], r["lifts_total"]) == (2, 9)
    assert r["uphill"] == "Stateside route open to midway" and r["surface"] == "Powder"


def test_more_open_than_exist_is_a_misreading():
    with pytest.raises(p.Unreadable):
        p.read("jay", page(*["12 / 9" if b == "2 / 9" else b for b in JAY]), NOW)


def test_smuggs_new_snow_has_no_period():
    r = p.read("smuggs", page("Report Last Updated:", "12/16/2026 10:42 am", "2", "out of", "78", "open", "Trails Open", "1", "out of", "8", "open", "Lifts Open", "1″inches", "New Snowfall", "14″inches", "Season Total",
                              "Man-Made Snow Depth: 10 to 26 inches”", "Primary: Machine Groomed"), NOW)
    assert r["new_cm"] == 2.5 and "new24_cm" not in r and r["base_max_cm"] == 66.0 and r["trails_total"] == 78


def test_burke_closed():
    r = p.read("burke", page('0"', "1 Day", '0"', "2 Days", '2"', "7 Days", '6"', "Season", "0/5", "Lifts", "0/41", "Trails", "N/A", "Snow Surface", "CLOSED", "Uphill Routes", '0-24"', "Base Depth",
                             "Updated 12/13/2026 at 5PM : see you Saturday"), NOW)
    assert r["lifts_open"] == 0 and "surface" not in r and r["uphill"] == "CLOSED" and r["updated"] == p.eastern(2026, 12, 13, 17)


def test_mad_river_ignores_the_hidden_old_block():
    r = p.read("mrg", page("CONDITIONS REPORT", "Updated:", "Wednesday December 16, 2026 5:00 AM", 'New Snow: 2" - 4"', "Trails Open Today: 10", "Lifts Open Today: 2", 'Snowfall to Date: 20" - 30"', "Primary: Powder",
                           "ATTENTION", "Updated: Friday April 14, 2017 11:42:34 PM"), NOW)
    assert r["new_cm"] == 10.2 and r["season_cm"] == 76.2 and r["updated"] == p.eastern(2026, 12, 16, 5)


def test_bromont_and_sutton_are_metric():
    b = p.read("bromont", page("Updated on 16-12-2026 13:41:38", "Accumulations", "4 cm", "2 in", "Last 24 hrs", "6", "2", "48 hrs", "9", "4", "7 days", "30", "12", "Total", "Surface", "Granular", "Lifts", "IMPORTANT: close early", "3", "/11", "Trails", "20", "/95"), NOW)
    assert (b["new24_cm"], b["new48_cm"], b["season_cm"], b["lifts_open"]) == (4, 6, 30, 3)
    s = p.read("sutton", page("15 December 2026 – 10H 26 MIN", "Trails", "0/60", "Chairlifts", "0/7", "24 H", "2-4", "cm", "48 H", "0", "cm", "7 Days", "0", "cm", "Cumulative", "0", "cm", "Alpine touring", "Closed"), NOW)
    assert s["new24_cm"] == 4 and not {"new48_cm", "season_cm"} & s.keys()   # 0 in 48 h after 4 in 24 h: not filled in yet


def test_saskadena_lists_open_uphill_routes():
    trails = [x for i in range(12) for x in ("Easy", f"Trail {i}", "Open" if i < 4 else "Closed")]
    r = p.read("s6", page("Conditions", "Lifts", "Chair 1", "Open", "Conveyor Lift", "Closed", "Trails", "UPHILL - Easy Mile", "Open", "UPHILL - Gully", "Closed", *trails), NOW)
    assert r == {"lifts_open": 1, "lifts_total": 2, "trails_open": 4, "trails_total": 12, "uphill": "Open: Easy Mile"}


def test_zero_base_under_running_lifts_is_not_a_number():
    assert "base_max_cm" not in p.check({"lifts_open": 2, "lifts_total": 9, "base_min_cm": 0, "base_max_cm": 0}, NOW)
    assert p.check({"lifts_open": 0, "base_min_cm": 0, "base_max_cm": 0}, NOW)["base_max_cm"] == 0


# ------------------------------------------------------------ the associations
def vt_card(name, *body):
    return f'<div class="card"><a data-resort="{name}">{name}</a>' + "".join(f"<div>{b}</div>" for b in body) + "</div>"


def test_ski_vermont():
    others = "".join(vt_card(f"Hill {i}", "Opening Soon for Snow Sports") for i in range(8))
    rows = p.ski_vermont(others + vt_card("Smugglers&rsquo; Notch", "<span>No Update</span> Last 24hr Snowfall", "<span>1 / 8</span> Lifts", "<span>2 / 78</span> Trails", "2026-12-16 05:50:00")
                         + vt_card("Deep", '<span>7<unit>"</unit></span> Last 24hr Snowfall', "<span>8 / 8</span> Lifts", "<span>9 / 78</span> Trails", "2026-12-16 05:50:00")
                         + vt_card("Odd", "<span>9 / 8</span> Lifts", "<span>2 / 78</span> Trails", "2026-12-16 05:50:00"), NOW)
    assert "new24_cm" not in rows["Smugglers’ Notch"] and rows["Smugglers’ Notch"]["lifts_open"] == 1   # "No Update" is not zero
    assert rows["Deep"]["new24_cm"] == 17.8 and rows["Hill 1"] == {"status_text": "Opening Soon", "lifts_open": 0}
    assert "error" in rows["Odd"]


def test_changed_association_page_is_noticed():
    for fn in (p.ski_vermont, p.ski_nh):
        with pytest.raises(p.Unreadable):
            fn("<p>Coming soon</p>", NOW)


# ------------------------------------------------------------ putting it together
def rep(source, **kw):
    return {"source": source, "url": "", "fetched": NOW, "old": False, **kw}


def test_summary_keeps_sources_and_never_mixes_totals():
    s = resorts.summary([rep("Cannon", lifts_open=3), rep("Ski NH", lifts_open=2, lifts_total=9, trails_open=5, trails_total=98)])
    assert s["lifts_open"] == 3 and "lifts_total" not in s and s["trails_total"] == 98 and s["open"]
    assert s["sources"]["lifts_open"] == "Cannon" and s["sources"]["trails_open"] == "Ski NH"


def test_old_reports_say_nothing_about_today():
    a = resorts.aged({"source": "x", "url": "", "fetched": NOW, "updated": NOW - 3 * 86400, "lifts_open": 5}, NOW)
    assert a["old"] and resorts.summary([a]) == {"open": None}
    assert "lifts_open" not in resorts.aged({"source": "x", "url": "", "fetched": NOW, "updated": NOW - 30 * 86400, "lifts_open": 5}, NOW)


def test_failed_report_shows_the_reason(monkeypatch):
    monkeypatch.setattr(resorts, "page", lambda url: ("<p>New design</p>", NOW))
    r = resorts.own_report(resorts.RESORTS["jay"], NOW)
    assert "couldn't read" in r["error"] and not {"lifts_open", "new24_cm"} & r.keys()


def test_old_copy_does_not_pass_for_a_new_page(monkeypatch):
    monkeypatch.setattr(resorts.fetch, "get", lambda *a, **k: b"")
    monkeypatch.setattr(resorts.fetch, "age", lambda url: 10 * 3600)
    assert resorts.own_report(resorts.RESORTS["jay"], NOW)["error"] == resorts.UNREACHABLE


# ------------------------------------------------------------ the data file
def test_data_is_complete():
    no_robots = {"killington", "pico", "sugarbush", "stratton", "loon", "cranmore", "whiteface"}
    assert len(resorts.RESORTS) == len(resorts.DATA["resorts"])
    for r in resorts.RESORTS.values():
        assert 42.7 < r["lat"] < 45.5 and -74 < r["lon"] < -71
        assert not r.get("top") or r["top"]["m"] > r["base_m"]
        assert r.get("live") or r.get("assoc") or r.get("no_live"), r["id"]
        assert r.get("cams") or r.get("cams_note"), r["id"]
        assert not r.get("live") or r["live"]["parser"] in p.PARSERS
        assert r["id"] not in no_robots or not r.get("live")
        urls = re.findall(r'"(http[^"]+)"', json.dumps(r))
        assert all(u.startswith("https://") for u in urls)
    assert all(c["src"].startswith("https://") for r in resorts.RESORTS.values() for c in r.get("cams", []))


# ------------------------------------------------------------ roads
def test_road_times_labelled_wrong():
    now = p.eastern(2026, 12, 16, 14, 55)
    assert roads.when("2026-12-16T19:50:00-05:00", now) == p.eastern(2026, 12, 16, 14, 50)      # really UTC
    assert roads.when("2026-12-16T14:23:53.9010068-05:00", now) == pytest.approx(p.eastern(2026, 12, 16, 14, 23), abs=60)
    assert roads.when("", now) is None and roads.when("soon", now) is None


def test_road_sensors_and_pictures():
    now = p.eastern(2026, 12, 16, 14, 55)
    ess = lambda t, air: (f'<ess id="1"><name>GAP</name><lat>44209618</lat><lon>-72930035</lon><airTemp>{air}</airTemp><pavementTemp>-27</pavementTemp>'
                          f"<roadSurfaceCond>Unknown</roadSurfaceCond><timestamp>{t}</timestamp></ess>")
    x = roads.parse(f'<status xmlns="http://its.gov/c2c_icd">{ess("2026-12-16T19:50:00-05:00", -28)}{ess("2023-12-07T15:00:00-05:00", -28)}{ess("2026-12-16T19:50:00-05:00", 1001)}</status>'.encode())
    s = roads.sensors(x, now)
    assert len(s) == 1 and (s[0]["air_c"], s[0]["road_c"], s[0]["surface"]) == (-2.8, -2.7, None)   # the stale and the impossible one are dropped
    cams = roads.parse(b"<a><cctvSnapshot id='ok'><snippet>/9j/AAAA</snippet></cctvSnapshot><cctvSnapshot id='empty'><snippet></snippet></cctvSnapshot><cctvSnapshot id='html'><snippet>PGh0bWw+</snippet></cctvSnapshot></a>")
    assert list(roads.pictures(cams)) == ["ok"]


def test_bromley_prints_utc_as_if_it_were_local():
    page = "<p>Updated: Wednesday, December 30th, 2026 at 12:09:48 PM</p><p>Trails Open: 5 / 48</p><p>Lifts Open: 2 / 8</p><p>17\" Season Snowfall</p>"
    r = p.read("bromley", page, p.eastern(2026, 12, 30, 8, 10))
    assert r["updated"] == p.eastern(2026, 12, 30, 7, 9)      # 12:09 UTC is 7:09 in Vermont, not five hours ahead


# ------------------------------------------------------------ page changes seen 30 Dec 2026
def html_lines(*rows):
    return "".join(f"<p>{r}</p>" for r in rows)


def test_jay_new_snow_as_ranges():
    page = html_lines("Wednesday December 30 at 7:37 AM", "Last 24 Hours", '6 " - 8 "', "Last 48 Hours", '11-15 "', "Last 7 Days", '12-17 "', "Season Total", '56 "',
                      "Base Depth", '12 - 36 "', "Open Trails", "15 / 82", "Open Lifts", "7 / 9", "Primary Surface", "Packed Powder")
    r = p.read("jay", page, p.eastern(2026, 12, 30, 9))
    assert (r["new24_cm"], r["new48_cm"], r["season_cm"]) == (20.3, 38.1, 142.2)    # the top of each range: 8, 15, 56 in


def test_burke_without_an_update_time():
    page = html_lines('2"', "1 Day", '6"', "2 Days", '6"', "3 Days", '8"', "7 Days", '27"', "Season", "1/5", "Lifts", "5/41", "Trails",
                      "MACHINE GROOMED / POWDER", "Snow Surface", "CLOSED", "Uphill Routes", '0-25"', "Base Depth")
    r = p.read("burke", page, NOW)
    assert (r["new24_cm"], r["season_cm"], r["lifts_open"], r["trails_open"]) == (5.1, 68.6, 1, 5) and "updated" not in r


def test_bretton_woods_base_with_inch_marks():
    page = html_lines("Snow & Trail Report", "Alpine Conditions", "Updated: 12/30 at 6am", "Trail Count", "14/63", "Glades Count", "0/40", "Lifts Open", "5/8",
                      "Snow Conditions:", "Machine Groomed / Variable", "Base Depth:", '6-18"', "Recent", "Dusting", '2-3"', "Season to Date", '19"', '21-29"')
    r = p.read("brettonwoods", page, p.eastern(2026, 12, 30, 9))
    assert (r["base_min_cm"], r["base_max_cm"], r["new_cm"], r["trails_open"], r["trails_total"]) == (15.2, 45.7, 7.6, 14, 103)


def test_black_average_base_and_season():
    page = html_lines('12 TRAILS OPEN | 3/5 LIFTS OPEN | 12 GROOMED', '20-50" AVG. BASE | 0" NEW 24HR | 18" SEASON | 29° HIGH TODAY', "Conditions: Groomed")
    r = p.read("black", page, NOW)
    assert (r["base_min_cm"], r["base_max_cm"], r["season_cm"], r["lifts_open"]) == (50.8, 127.0, 45.7, 3)
