"""Reading ski reports. Pure functions: page in, numbers out, no network.

Every parser takes the page's HTML (and the time now) and returns only what it found:
  lifts_open, lifts_total, trails_open, trails_total
  new24_cm, new48_cm, new7_cm, season_cm        new_cm = "new snow" when the resort doesn't say since when
  base_min_cm, base_max_cm, surface
  updated         unix time printed on the report (missing = the page doesn't say)
  uphill          the resort's own words on uphill travel today, a few words only
Anything that doesn't look right raises Unreadable. A page must never turn into old or guessed numbers.
"""
from __future__ import annotations

import calendar
import json
import re
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser

IN = 2.54
BLOCKS = {"p", "div", "li", "tr", "td", "th", "dt", "dd", "br", "h1", "h2", "h3", "h4", "h5", "h6", "section", "span", "ul", "table", "article", "a", "button", "strong", "b"}


class Unreadable(Exception):
    """The report isn't in the shape we know."""


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style", "svg", "noscript")
        if tag in BLOCKS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "svg", "noscript"):
            self.skip = max(0, self.skip - 1)
        if tag in BLOCKS:
            self.out.append("\n")

    def handle_data(self, d):
        if not self.skip:
            self.out.append(d)


def lines(page: str) -> str:
    """The visible text, one block per line."""
    p = _Text()
    p.feed(page)
    s = re.sub(r"[ \t\xa0\u200b\ufeff]+", " ", "".join(p.out).replace("\r", " "))
    return re.sub(r"\s*\n\s*", "\n", s).strip()


def find(rx: str, text: str, what: str, flags=re.I) -> re.Match:
    m = re.search(rx, text, flags)
    if not m:
        raise Unreadable(f"no {what}")
    return m


# ------------------------------------------------------------ time: every mountain here is on Eastern time
def eastern(y, mo, d, h=0, mi=0) -> float:
    """Unix time of an Eastern wall-clock time (US rules since 2007: 2nd Sunday of March to 1st Sunday of November)."""
    sunday = lambda month, nth: date(y, month, 1) + timedelta(days=(6 - date(y, month, 1).weekday()) % 7 + 7 * (nth - 1))
    try:
        t = datetime(y, mo, d, h, mi)
    except ValueError as e:
        raise Unreadable(f"impossible date ({e})") from e
    summer = datetime.combine(sunday(3, 2), datetime.min.time()) + timedelta(hours=2) <= t < datetime.combine(sunday(11, 1), datetime.min.time()) + timedelta(hours=2)
    return t.replace(tzinfo=timezone(timedelta(hours=-4 if summer else -5))).timestamp()


MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}


def stamp(rx: str, text: str, now: float, flags=re.I) -> float:
    """The report's own time. rx has named groups: mo, d, h and maybe y, mi, ap (am/pm)."""
    g = find(rx, text, "update time", flags).groupdict()
    mo = MONTHS.get(g["mo"][:3].lower()) if not g["mo"].isdigit() else int(g["mo"])
    if not mo:
        raise Unreadable("no month in the update time")
    h = int(g["h"])
    if g.get("ap"):
        h = h % 12 + (12 if g["ap"].lower().startswith("p") else 0)
    if g.get("y"):
        return eastern(int(g["y"]), mo, int(g["d"]), h, int(g.get("mi") or 0))
    year = datetime.fromtimestamp(now, timezone.utc).year   # no year printed: the latest one that isn't in the future
    t = eastern(year, mo, int(g["d"]), h, int(g.get("mi") or 0))
    return t if t < now + 86400 else eastern(year - 1, mo, int(g["d"]), h, int(g.get("mi") or 0))


AP = r"(?P<ap>[ap])\.?m\.?"


# ------------------------------------------------------------ checks shared by all
LIMITS = {"new24_cm": 200, "new48_cm": 300, "new_cm": 200, "new7_cm": 500, "season_cm": 2000, "base_min_cm": 800, "base_max_cm": 800, "lifts_total": 60, "trails_total": 400}


def check(r: dict, now: float) -> dict:
    """Impossible numbers mean we misread the page."""
    r = {k: v for k, v in r.items() if v not in (None, "")}
    for k, top in LIMITS.items():
        if k in r and not 0 <= r[k] <= top:
            raise Unreadable(f"{k} = {r[k]}")
    for k in ("lifts", "trails"):
        if r.get(f"{k}_open", 0) > r.get(f"{k}_total", 999):
            raise Unreadable(f"more {k} open than there are")
    for a, b in (("new24_cm", "new48_cm"), ("new48_cm", "new7_cm"), ("base_min_cm", "base_max_cm")):
        if a in r and b in r and r[a] > r[b] + .5:
            raise Unreadable(f"{a} is more than {b}")
    if r.get("season_cm", 9999) < max(r.get(k, 0) for k in ("new_cm", "new24_cm", "new48_cm", "new7_cm")):
        del r["season_cm"]   # not filled in yet
    if r.get("lifts_open") and r.get("base_max_cm") == 0:
        del r["base_min_cm"], r["base_max_cm"]   # nobody runs lifts on no base: also not filled in
    if r.get("updated", 0) > now + 2 * 3600:
        raise Unreadable("the report is dated in the future")
    for k in ("surface", "uphill"):
        if k in r:
            r[k] = r[k].strip(" .:|")[:160]
    if not r.keys() - {"updated"}:
        raise Unreadable("no numbers")
    return r


def inches(s) -> float | None:
    return round(float(s) * IN, 1)


def base(text: str) -> dict:
    """'12 - 36' inches, or one number."""
    n = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]
    if not 1 <= len(n) <= 2:
        raise Unreadable("base depth")
    return {"base_min_cm": inches(n[0]), "base_max_cm": inches(n[-1])}


def open_of(rx: str, text: str, what: str) -> tuple[int, int]:
    m = find(rx, text, what)
    return int(m[1]), int(m[2])


Q = r"[\"”″']{1,2}"   # the many ways to write inches


# ------------------------------------------------------------ one function per kind of page
def vail(page, now):
    """Stowe, Okemo, Mount Snow, Wildcat, Attitash: the numbers are JSON in the page."""
    m = find(r"FR\.snowReportData\s*=\s*(?=\{)", page, "snow report")
    try:
        d = json.JSONDecoder().raw_decode(page[m.end():])[0]
        val = lambda k: inches(d[k]["Inches"]) if (d.get(k) or {}).get("Inches") not in (None, "") else None
        r = {"new24_cm": val("TwentyFourHourSnowfall"), "new48_cm": val("FortyEightHourSnowfall"), "new7_cm": val("SevenDaySnowfall"),
             "season_cm": val("CurrentSeason"), "base_min_cm": val("BaseDepth"), "base_max_cm": val("BaseDepth"), "surface": d.get("OverallSnowConditions") or None}
    except (ValueError, TypeError, AttributeError) as e:
        raise Unreadable(f"snow report data ({type(e).__name__})") from e
    r["updated"] = stamp(r"Updated (?P<mo>[A-Z][a-z]+) (?P<d>\d+), (?P<y>\d{4}) at (?P<h>\d+):(?P<mi>\d\d) " + AP, d.get("LastUpdatedText") or "", now)
    return r


def vail_lifts(page, now):
    """Lift and trail status, on a page of its own."""
    at = [m.end() for m in re.finditer(r"FR\.TerrainStatusFeed\s*=\s*(?=\{)", page)]
    if not at:
        raise Unreadable("no lift status")
    try:
        d = json.JSONDecoder().raw_decode(page[at[-1]:])[0]
        trails = [t["IsOpen"] for g in d["GroomingAreas"] for t in g["Trails"]]
        lifts = [x["Status"] for x in d["Lifts"]] or [x["Status"] for g in d["GroomingAreas"] for x in g["Lifts"]]
    except (ValueError, TypeError, KeyError) as e:
        raise Unreadable(f"lift status data ({type(e).__name__})") from e
    if not trails or not lifts or d.get("IsSuccessful") is False:
        raise Unreadable("lift status is empty")
    # Status is a word in one copy of the data and a number in the other (1 = Open)
    return {"lifts_open": sum(s in ("Open", 1) for s in lifts), "lifts_total": len(lifts), "trails_open": sum(map(bool, trails)), "trails_total": len(trails)}


def jay(page, now):
    t = lines(page)
    # a number or, since Dec 2026, a range ("6 " - 8 "", "11-15 ""): the top of it, as on the other pages that give ranges
    inch = lambda label: inches(find(label + r"\n(?:\d+(?:\.\d+)?\s*(?:" + Q + r")?\s*[-–]\s*)?(\d+(?:\.\d+)?)\s*\n?" + Q, t, label)[1])
    up = re.search(r"Uphill travel\n?:\s*([^\n]{3,})", t, re.I)
    r = {"new24_cm": inch("Last 24 Hours"), "new48_cm": inch("Last 48 Hours"), "new7_cm": inch("Last 7 Days"), "season_cm": inch("Season Total"),
         "surface": find(r"Primary Surface\n([^\n]+)", t, "surface")[1], "uphill": up and re.split(r"(?<=[.!]) ", up[1])[0],
         "updated": stamp(r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day (?P<mo>[A-Z][a-z]+) (?P<d>\d+) at (?P<h>\d+):(?P<mi>\d\d) " + AP, t, now)}
    r |= base(find(r"Base Depth\n([\d .\-–\n]+)", t, "base depth")[1])
    r["trails_open"], r["trails_total"] = open_of(r"Open Trails\n(\d+)\s*/\s*(\d+)", t, "trails")
    r["lifts_open"], r["lifts_total"] = open_of(r"Open Lifts\n(\d+)\s*/\s*(\d+)", t, "lifts")
    return r


def burke(page, now):
    t = lines(page)
    inch = lambda label: inches(find(r"(\d+(?:\.\d+)?)\s*" + Q + rf"\n{label}\n", t, label)[1])
    r = {"new24_cm": inch("1 Day"), "new48_cm": inch("2 Days"), "new7_cm": inch("7 Days"), "season_cm": inch("Season")}
    r["lifts_open"], r["lifts_total"] = open_of(r"(\d+)/(\d+)\nLifts\n", t, "lifts")
    r["trails_open"], r["trails_total"] = open_of(r"(\d+)/(\d+)\nTrails\n", t, "trails")
    s = find(r"([^\n]+)\nSnow Surface", t, "surface")[1]
    r |= {"surface": None if s == "N/A" else s, "uphill": find(r"([^\n]+)\nUphill Routes", t, "uphill status")[1]}
    r |= base(find(r"([\d.\-– ]+)\s*" + Q + r"\nBase Depth", t, "base depth")[1])
    if re.search(r"Updated \d+/\d+/\d{4}", t):   # gone from the page since Dec 2026: the report is then taken as today's
        r["updated"] = stamp(r"Updated (?P<mo>\d+)/(?P<d>\d+)/(?P<y>\d{4}) at (?P<h>\d+)(?::(?P<mi>\d\d))?\s*" + AP, t, now)
    return r


def smuggs(page, now):
    t = lines(page)
    r = {"new_cm": inches(find(r"(\d+(?:\.\d+)?)\s*" + Q + r"\s*(?:inches)?\nNew Snowfall", t, "new snow")[1]),   # they don't say since when
         "season_cm": inches(find(r"(\d+(?:\.\d+)?)\s*" + Q + r"\s*(?:inches)?\nSeason Total", t, "season total")[1]),
         "surface": find(r"Primary:\s*([^\n]+)", t, "surface")[1],
         "updated": stamp(r"Report Last Updated:\s*(?P<mo>\d+)/(?P<d>\d+)/(?P<y>\d{4}) (?P<h>\d+):(?P<mi>\d\d) " + AP, t, now)}
    made = re.search(r"Man-Made Snow Depth:\s*(\d+)(?:[^\d\n]+(\d+))?", t)
    if made:
        r |= {"base_min_cm": inches(made[1]), "base_max_cm": inches(made[2] or made[1])}
    r["trails_open"], r["trails_total"] = open_of(r"(\d+)\nout of\n(\d+)\nopen\nTrails Open", t, "trails")
    r["lifts_open"], r["lifts_total"] = open_of(r"(\d+)\nout of\n(\d+)\nopen\nLifts Open", t, "lifts")
    return r


def mrg(page, now):
    t = lines(page)
    t = t[find(r"CONDITIONS REPORT\nUpdated:", t, "report", 0).start():]   # the page also has a hidden block from 2017 further down
    rng = lambda label: [float(x) for x in find(label + r":?\s*(\d+(?:\.\d+)?)\s*" + Q + r"?(?:\s*[-–]\s*(\d+(?:\.\d+)?))?", t, label).groups() if x]
    return {"new_cm": inches(rng("New Snow")[-1]), "season_cm": inches(rng("Snowfall to Date")[-1]),
            "trails_open": int(find(r"Trails Open Today:\s*(\d+)", t, "trails")[1]), "lifts_open": int(find(r"Lifts Open Today:\s*(\d+)", t, "lifts")[1]),
            "surface": find(r"Primary:\s*([^\n]+)", t, "surface")[1],
            "updated": stamp(r"Updated:\s*[A-Z][a-z]+day (?P<mo>[A-Z][a-z]+) (?P<d>\d+), (?P<y>\d{4}) (?P<h>\d+):(?P<mi>\d\d) " + AP, t, now)}


def utc_as_local(t: float) -> float:
    """A time read as Vermont time that the page really printed in UTC (Bromley, seen 30 Dec 2026: "12:09 PM" at 7:09 AM)."""
    from zoneinfo import ZoneInfo
    return t + datetime.fromtimestamp(t, ZoneInfo("America/New_York")).utcoffset().total_seconds()


def bromley(page, now):
    t = lines(page)
    r = {"season_cm": inches(find(r"(\d+(?:\.\d+)?)\s*" + Q + r"\s*Season Snowfall", t, "season total")[1]),
         "updated": utc_as_local(stamp(r"Updated:\s*[A-Z][a-z]+day, (?P<mo>[A-Z][a-z]+) (?P<d>\d+)[a-z]{2}, (?P<y>\d{4}) at (?P<h>\d+):(?P<mi>\d\d)(?::\d\d)? " + AP, t, now))}
    for key, label in (("new24_cm", "24[ -]Hour"), ("new48_cm", "48[ -]Hour"), ("new7_cm", "7[ -]Day")):   # only there once they have some
        m = re.search(r"(\d+(?:\.\d+)?)\s*" + Q + rf"\s*(?:Last )?{label}", t, re.I)
        if m:
            r[key] = inches(m[1])
    r["trails_open"], r["trails_total"] = open_of(r"Trails Open:\s*(\d+)\s*/\s*(\d+)", t, "trails")
    r["lifts_open"], r["lifts_total"] = open_of(r"Lifts Open:\s*(\d+)\s*/\s*(\d+)", t, "lifts")
    m = re.search(r"(Uphill travel[^.\n]{3,140})", t, re.I)
    return r | {"uphill": m and m[1]}


def s6(page, now):
    """Only a list of what is open; no snow numbers and no date."""
    t = lines(page)
    up = re.findall(r"UPHILL - ([^\n]+)\n(Open|Closed)", t)
    lifts = re.findall(r"\n(?:Chair \d|Conveyor Lift|[^\n]*Lift)\n(Open|Closed)", t[t.find("\nLifts\n"):t.find("\nTrails\n")])
    trails = re.findall(r"\n(?:Easy|Intermediate|Advanced|Expert)\n[^\n]+\n(Open|Closed)", t)
    if not up or not lifts or len(trails) < 10:
        raise Unreadable("no lift and trail list")
    n = [name for name, s in up if s == "Open"]
    return {"lifts_open": lifts.count("Open"), "lifts_total": len(lifts), "trails_open": trails.count("Open"), "trails_total": len(trails),
            "uphill": f"Open: {', '.join(n)}" if n else "All uphill routes closed"}


def cannon(page, now):
    t = lines(page)
    up = re.search(r"Uphill:?\n?:?\s*([^\n]{3,})", t[t.find("CURRENT CONDITIONS"):])
    r = {"season_cm": inches(find(r"(\d+(?:\.\d+)?)\s*" + Q + r"\nSNOWFALL TO DATE", t, "season total")[1]),
         "trails_open": int(find(r"\n(\d+)\nOPEN TRAILS", t, "trails")[1]), "lifts_open": int(find(r"\n(\d+)\nOPEN LIFTS", t, "lifts")[1]),
         "surface": find(r"PRIMARY SURFACE\n([^\n]+)", t, "surface")[1], "uphill": up and re.split(r"(?<=[.!]) ", up[1])[0],
         "updated": stamp(r"Last Updated: [A-Z][a-z]+ (?P<mo>[A-Z][a-z]{2})[a-z]* (?P<d>\d+) at (?P<h>\d+):(?P<mi>\d\d) " + AP, t, now)}
    for key, label in (("new24_cm", "24"), ("new48_cm", "48")):
        m = re.search(r"(\d+(?:\.\d+)?)\s*" + Q + rf"\n[^\n]*{label}[ -]?(?:HR|HOUR)", t, re.I)
        if m:
            r[key] = inches(m[1])
    return r


def brettonwoods(page, now):
    t = lines(page)
    t = t[find(r"\nAlpine Conditions\n", t, "report").start():]
    two = lambda label: find(label + r"\n([^\n]+)\n([^\n]+)", t, label)
    top = lambda s: inches(re.findall(r"\d+(?:\.\d+)?", s)[-1]) if re.search(r"\d", s) else None
    r = {"new24_cm": None, "new_cm": top(two("Recent")[2]), "season_cm": top(two("Season to Date")[2]),   # upper mountain; "recent" has no hours
         "surface": find(r"Snow Conditions:\n([^\n]+)", t, "surface")[1],
         "updated": stamp(r"Updated:\s*(?P<mo>\d+)/(?P<d>\d+) at (?P<h>\d+)(?::(?P<mi>\d\d))?\s*" + AP, t, now)}
    r |= base(find(r"Base Depth:\n([\d.\-– ]+)\s*(?:inches|" + Q + ")", t, "base depth")[1])   # "6-18 inches", since Dec 2026 '6-18"' 
    a, b = open_of(r"Trail Count\n(\d+)/(\d+)", t, "trails"), open_of(r"Glades Count\n(\d+)/(\d+)", t, "glades")
    r["trails_open"], r["trails_total"] = a[0] + b[0], a[1] + b[1]
    r["lifts_open"], r["lifts_total"] = open_of(r"Lifts Open\n(\d+)/(\d+)", t, "lifts")
    return r


def black(page, now):
    """A typed line: 12 TRAILS OPEN | 3/5 LIFTS OPEN | ... | 20-50" AVG. BASE | 0" NEW 24HR | 18" SEASON. No date."""
    t = lines(page)
    r = {"trails_open": int(find(r"(\d+)\s*(?:/\s*\d+\s*)?TRAILS OPEN", t, "trails")[1]), "new24_cm": inches(find(r"(\d+(?:\.\d+)?)\s*" + Q + r"\s*NEW 24", t, "new snow")[1])}
    r["lifts_open"], r["lifts_total"] = open_of(r"(\d+)\s*/\s*(\d+)\s*LIFTS OPEN", t, "lifts")
    r |= base(find(r"([\d.\-– ]+)\s*" + Q + r"\s*(?:AVG\.?\s*)?BASE", t, "base depth")[1])
    m = re.search(r"(\d+(?:\.\d+)?)\s*" + Q + r"\s*SEASON", t)
    if m and float(m[1]) > 0:   # it stayed at 0 for a while; check() drops it while it is less than the new snow
        r["season_cm"] = inches(m[1])
    s, u = re.search(r"\nConditions:\s*([^\n]+)", t), re.search(r"Uphill Traffic:\s*([^\n]+)", t)
    return r | {"surface": s and s[1], "uphill": u and u[1]}


def bolton(page, now):
    """Their uphill page has today's route status; the snow report itself has nothing readable."""
    t = lines(page)
    s = [f"{n}: {find(n + r' Uphill Route:\s*([A-Z]{4,})', t, n + ' route', 0)[1].lower()}" for n in ("Wilderness", "Timberline")]
    return {"uphill": ", ".join(s)}


def magic(page, now):
    return {"uphill": find(r"UPHILL TRAVEL:\s*([^\n]+)", lines(page), "uphill status", 0)[1]}


def sutton(page, now):
    t = lines(page)
    t = t[find(r"\d+ [A-Z][a-zé]+ \d{4} [–-] \d+H", t, "report", 0).start():]
    cm = lambda label: float(find(label + r"\n(?:\d+\s*-\s*)?(\d+(?:[.,]\d+)?)\s*cm", t, label)[1].replace(",", "."))
    r = {"new24_cm": cm(r"24 H\w*"), "new48_cm": cm(r"48 H\w*"), "new7_cm": cm(r"7 Days"), "season_cm": cm(r"(?:Cumulative|Cumulated|Total|Season)[^\n]*"),
         "updated": stamp(r"(?P<d>\d+) (?P<mo>[A-Z][a-z]+) (?P<y>\d{4}) [–-] (?P<h>\d+)H\s*(?P<mi>\d+)?", t, now)}
    if r["new48_cm"] < r["new24_cm"]:   # they fill in 24 h first; the rest is then behind, not zero
        r["new48_cm"] = r["new7_cm"] = None
    r["trails_open"], r["trails_total"] = open_of(r"Trails\n(\d+)/(\d+)", t, "trails")
    r["lifts_open"], r["lifts_total"] = open_of(r"Chairlifts\n(\d+)/(\d+)", t, "lifts")
    s, u = re.search(r"\nSurface\n([^\n]+)", t), re.search(r"\nAlpine touring\n(Open|Closed[^\n]*|Partial[^\n]*)", t, re.I)
    return r | {"surface": s and s[1], "uphill": u and u[1]}


def owlshead(page, now):
    t = lines(page)
    cm = lambda label: float(find(label + r"\n(\d+(?:[.,]\d+)?) cm", t, label)[1].replace(",", "."))
    r = {"new_cm": cm("of fresh snow"), "new48_cm": cm("Last 48 h"), "new7_cm": cm("Last 7 days"), "season_cm": cm("Total season"),
         "updated": stamp(r"Last modification: (?P<y>\d{4})-(?P<mo>\d\d)-(?P<d>\d\d) (?P<h>\d+):(?P<mi>\d\d)", t, now)}
    r["trails_open"], r["trails_total"] = open_of(r"Trails\n(\d+)/(\d+)", t, "trails")
    r["lifts_open"], r["lifts_total"] = open_of(r"Chairlifts\n(\d+)/(\d+)", t, "lifts")
    u = open_of(r"Alpine touring\n(\d+)/(\d+)", t, "touring routes")
    return r | {"uphill": f"{u[0]} of {u[1]} climbing routes open"}


def orford(page, now):
    t = lines(page)
    t = t[find(r"Update the \d{4}-", t, "report").start():]
    cm = lambda label: float(find(r"(\d+(?:[.,]\d+)?)\ncm\n\d+(?:[.,]\d+)?\ninches\n" + label, t, label)[1].replace(",", "."))
    r = {"new24_cm": cm("24 hours"), "new48_cm": cm("48 hours"), "new7_cm": cm("7 days"), "season_cm": cm("Season"),
         "surface": find(r"\nsurface\n([^\n]+)", t, "surface")[1],
         "updated": stamp(r"Update the (?P<y>\d{4})-(?P<mo>\d\d)-(?P<d>\d\d) at (?P<h>\d+):(?P<mi>\d\d)", t, now)}
    r["trails_open"], r["trails_total"] = open_of(r"(\d+)\n/\s*(\d+)\nTrails", t, "trails")
    r["lifts_open"], r["lifts_total"] = open_of(r"(\d+)\n/\s*(\d+)\nChairlifts", t, "lifts")
    return r


def bromont(page, now):
    t = lines(page)
    m = find(r"Updated on (?P<d>\d\d)-(?P<mo>\d\d)-(?P<y>\d{4}) (?P<h>\d+):(?P<mi>\d\d)", t, "report")
    t = t[m.start():]
    snow = find(r"Accumulations\n(\d+)(?: cm)?\n(\d+)(?: in)?\nLast 24 h\w*\n(\d+)\n\d+\n48 h\w*\n(\d+)\n\d+\n7 days\n(\d+)\n\d+\nTotal", t, "snowfall")
    r = {"new24_cm": float(snow[1]), "new48_cm": float(snow[3]), "new7_cm": float(snow[4]), "season_cm": float(snow[5]),
         "surface": find(r"\nSurface\n([^\n]+)", t, "surface")[1], "updated": stamp(m.re.pattern, t, now)}
    r["lifts_open"], r["lifts_total"] = open_of(r"\nLifts\s[^\n]*IMPORTANT[^\n]*\n(?:[^\d\n][^\n]*\n)?(\d+)\n?/(\d+)", t, "lifts")
    r["trails_open"], r["trails_total"] = open_of(r"\nTrails\n(\d+)\n/(\d+)", t, "trails")
    return r


PARSERS = {f.__name__: f for f in (vail, jay, burke, smuggs, mrg, bromley, s6, cannon, brettonwoods, black, bolton, magic, sutton, owlshead, orford, bromont)}


def read(name: str, page: str, now: float) -> dict:
    return check(PARSERS[name](page, now), now)


# ------------------------------------------------------------ the two state ski associations: one page for all their members
def ski_vermont(page, now) -> dict[str, dict]:
    out = {}
    for card in page.split('<div class="card">')[1:]:
        name = re.search(r'data-resort="([^"]+)"', card)
        if not name or "</a>" not in card:
            continue
        key, t = lines(f"<p>{name[1]}</p>"), lines(card)
        try:
            if "Lifts" in t:
                n = re.search(r"(\d+(?:\.\d+)?)\s*\n?" + Q + r"\s*\n?Last 24hr Snowfall", t)
                r = {"new24_cm": n and inches(n[1]),   # "No Update" is not zero
                     "updated": stamp(r"(?P<y>\d{4})-(?P<mo>\d\d)-(?P<d>\d\d) (?P<h>\d+):(?P<mi>\d\d):\d\d", t, now)}
                r["lifts_open"], r["lifts_total"] = open_of(r"(\d+)\s*/\s*(\d+)\n? ?Lifts", t, "lifts")
                r["trails_open"], r["trails_total"] = open_of(r"(\d+)\s*/\s*(\d+)\n? ?Trails", t, "trails")
                out[key] = check(r, now)
            else:
                s = re.search(r"(Reopen [\d/]+|Plan to Open [\d/]+|Opening Soon|Closed[^\n]*)", t)
                if s:
                    out[key] = {"status_text": s[1], "lifts_open": 0}
        except Unreadable as e:
            out[key] = {"error": str(e)}
    if len(out) < 8:
        raise Unreadable("Ski Vermont's page has changed")
    return out


def ski_nh(page, now) -> dict[str, dict]:
    out = {}
    for item in page.split('<section class="list-item">')[1:]:
        name = re.search(r'list-heading-primary">\s*<a[^>]*>([^<]+)<', item)
        if not name:
            continue
        key, t = lines(f"<p>{name[1]}</p>"), lines(item)
        try:
            r = {"updated": stamp(r"Last Updated:\s*(?P<mo>\d+)\.(?P<d>\d+)\.(?P<y>\d{4}) (?P<h>\d+):(?P<mi>\d\d)" + AP, t, now)}
            if "Open Terrain" in t:
                n = re.search(r"New Snow:\s*(\d+(?:\.\d+)?)\s*" + Q, t)
                b = re.search(r"Base:\s*([\d.\-– ]+)\s*" + Q, t)
                c = re.search(r"Conditions:\s*([^\n]+)", t)
                r |= {"new_cm": n and inches(n[1]), "surface": c and c[1]} | (base(b[1]) if b else {})
                r["trails_open"], r["trails_total"] = open_of(r"(\d+)\s*of\s*(\d+)\s*Trails", t, "trails")
                r["lifts_open"], r["lifts_total"] = open_of(r"(\d+)\s*of\s*(\d+)\s*Lifts", t, "lifts")
                out[key] = check(r, now)
            else:
                s = re.search(r"(Reopen [\d/]+|Plan to Open [\d/]+|Opening Soon|Closed[^\n]*)", t)
                if s:
                    out[key] = r | {"status_text": s[1], "lifts_open": 0}
        except Unreadable as e:
            out[key] = {"error": str(e)}
    if len(out) < 8:
        raise Unreadable("Ski NH's page has changed")
    return out
