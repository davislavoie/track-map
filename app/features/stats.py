"""Totals, records, streaks and goals, from the same list entries the map shows (/api/activities).

  GET /api/stats         everything the Stats tab needs, in metres and seconds
  PUT /api/stats/goals   {year, category, metric, target}; target null removes the goal. Saved in DATA_DIR/stats.sqlite

Days, weeks (from Monday) and months are in New York time, also for activities recorded elsewhere. An activity counts
on the day it started. A day without a recording isn't proof of a rest day, so `gaps` lists the long empty stretches.
"""
from __future__ import annotations

import time
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import segments

router = APIRouter()
ZONE = ZoneInfo("America/New_York")
CATEGORIES = ("ride", "run", "hike", "ski", "water", "other")   # the order of CATS in app.js
SUMS = ("distance", "moving", "gain", "loss")
GAP_DAYS = 28
MILE = 1609.344


def local_day(t: float) -> date:
    return datetime.fromtimestamp(t, ZONE).date()


def shape(entries: list[dict]) -> list[dict]:
    """The parts of the list entries that matter here, oldest first."""
    return sorted(({"id": e["id"], "name": e["name"], "category": e["category"], "type": e["type"], "start": e["start"],
                    "day": local_day(e["start"]), **{k: e["stats"].get(k) or 0 for k in SUMS}} for e in entries), key=lambda a: a["start"])


def total(acts: list[dict]) -> dict:
    return {"n": len(acts), "days": len({a["day"] for a in acts}), **{k: sum(a[k] for a in acts) for k in SUMS}}


def group(acts: list[dict], key) -> dict:
    out = defaultdict(list)
    for a in acts:
        out[key(a)].append(a)
    return out


# ---------------------------------------------------------------- the parts

PERIODS = {
    "week": lambda d: d - timedelta(days=d.weekday()),
    "month": lambda d: d.replace(day=1),
    "year": lambda d: d.replace(month=1, day=1),
}


def periods(acts: list[dict]) -> dict:
    """Per week, month and year: totals per category. Only periods with a recording."""
    return {name: [{"start": str(start), "by": {c: total(g) for c, g in group(mine, lambda a: a["category"]).items()}}
                   for start, mine in sorted(group(acts, lambda a: first(a["day"])).items())]
            for name, first in PERIODS.items()}


def same_day(d: date, year: int) -> date:
    """That day in another year (29 February becomes the 28th)."""
    try:
        return d.replace(year=year)
    except ValueError:
        return d.replace(year=year, day=28)


def year_to_date(acts: list[dict], today: date) -> dict:
    """This year and last: running totals per day with a recording, and last year's total up to the same date."""
    out = {}
    for name, year, until in (("this", today.year, today), ("last", today.year - 1, same_day(today, today.year - 1))):
        mine = [a for a in acts if a["day"].year == year]
        run, days = dict.fromkeys(SUMS, 0), []
        for d, g in sorted(group(mine, lambda a: a["day"]).items()):
            for k in SUMS:
                run[k] += sum(a[k] for a in g)
            days.append({"day": str(d), "n": len(g), **run})
        out[name] = {"year": year, "days": days, "to_date": total([a for a in mine if a["day"] <= until])}
    return out


def records(acts: list[dict], n: int = 5) -> dict:
    def top(rows, key):
        return sorted((r for r in rows if r[key] > 0), key=lambda r: -r[key])[:n]

    def brief(a):
        return {**{k: a[k] for k in ("id", "name", "category", "start", *SUMS)}, "day": str(a["day"])}
    days = [{"day": str(d), **total(g), "activities": [{"id": a["id"], "name": a["name"], "category": a["category"]} for a in g]}
            for d, g in group(acts, lambda a: a["day"]).items()]
    return {"days": {k: top(days, k) for k in ("distance", "gain", "moving")},
            "activities": {k: [brief(a) for a in top(acts, k)] for k in ("distance", "gain", "moving")}}


def runs(days: list[date], step: int) -> list[tuple[date, date]]:
    """Unbroken stretches of dates `step` days apart."""
    out = []
    for d in sorted(set(days)):
        if out and (d - out[-1][1]).days == step:
            out[-1] = (out[-1][0], d)
        else:
            out.append((d, d))
    return out


def streaks(acts: list[dict], today: date) -> dict:
    """Longest and current run of days and weeks with a recording. Today or this week may still be to come."""
    out = {}
    for name, step, first in (("day", 1, lambda d: d), ("week", 7, PERIODS["week"])):
        found = [{"length": (b - a).days // step + 1, "from": str(a), "to": str(b + timedelta(days=step - 1)), "last": b}
                 for a, b in runs([first(a["day"]) for a in acts], step)]
        now = found[-1] if found and (first(today) - found[-1]["last"]).days <= step else None
        best = max(found, key=lambda r: (r["length"], r["last"]), default=None)
        out[name] = {k: r and {x: r[x] for x in ("length", "from", "to")} for k, r in (("longest", best), ("current", now))}
    return out


def eddington(acts: list[dict], unit: float) -> dict:
    """The largest E for which E days had at least E miles (or km) of riding, and what the next one takes."""
    days = sorted((sum(a["distance"] for a in g) / unit for g in group(acts, lambda a: a["day"]).values()), reverse=True)
    e = 0
    while e < len(days) and days[e] >= e + 1:
        e += 1
    return {"number": e, "next": e + 1, "days_needed": e + 1 - sum(d >= e + 1 for d in days), "days": len(days)}


def season_of(d: date) -> int | None:
    """Ski seasons run November to May; named by the year they start in."""
    return d.year if d.month >= 11 else d.year - 1 if d.month <= 5 else None


def ski_seasons(acts: list[dict]) -> dict:
    """Vertical is descent: what you skied. Lifts are in the climbing number of resort days, so those stay apart."""
    ski = [a for a in acts if a["category"] == "ski" and a["type"] != "snowshoeing"]
    out = []
    for y, g in sorted(group(ski, lambda a: season_of(a["day"])).items(), key=lambda x: x[0] or 0, reverse=True):
        if y is None:
            continue
        parts = group(g, lambda a: "resort" if a["type"].startswith("resort") else "touring")
        best = max(group(g, lambda a: a["day"]).items(), key=lambda x: sum(a["loss"] for a in x[1]))
        out.append({"season": f"{y}–{(y + 1) % 100:02d}", "start": str(date(y, 11, 1)), **total(g),
                    "first": str(g[0]["day"]), "last": str(g[-1]["day"]),
                    "resort": total(parts["resort"]), "touring": total(parts["touring"]),
                    "best_day": {"day": str(best[0]), "loss": sum(a["loss"] for a in best[1])}})
    return {"seasons": out, "outside": sum(season_of(a["day"]) is None for a in ski)}


def gaps(acts: list[dict], today: date) -> list[dict]:
    days = sorted({a["day"] for a in acts})
    return [{"from": str(a + timedelta(days=1)), "to": str(b - timedelta(days=1)), "days": (b - a).days - 1}
            for a, b in zip(days, [*days[1:], today + timedelta(days=1)]) if (b - a).days - 1 >= GAP_DAYS]


def build(entries: list[dict], now: float) -> dict:
    acts, today = shape(entries), local_day(now)
    sets = {"all": acts, **{c: [a for a in acts if a["category"] == c] for c in CATEGORIES}}
    sets = {k: v for k, v in sets.items() if v or k == "all"}
    rides = sets.get("ride", [])
    return {
        "today": str(today), "timezone": ZONE.key, "categories": [c for c in CATEGORIES if c in sets],
        "total": {k: total(v) for k, v in sets.items()},
        "first": str(acts[0]["day"]) if acts else None, "last": str(acts[-1]["day"]) if acts else None,
        "periods": periods(acts),
        "ytd": {k: year_to_date(v, today) for k, v in sets.items()},
        "records": {k: records(v) for k, v in sets.items()},
        "streaks": {k: streaks(v, today) for k, v in sets.items()},
        "eddington": {"mi": eddington(rides, MILE), "km": eddington(rides, 1000)} if rides else None,
        "ski": ski_seasons(acts),
        "gaps": gaps(acts, today),
    }


# ---------------------------------------------------------------- goals

SCHEMA = """CREATE TABLE IF NOT EXISTS goals (
  year INTEGER NOT NULL, category TEXT NOT NULL, metric TEXT NOT NULL, target REAL NOT NULL, updated REAL NOT NULL,
  PRIMARY KEY (year, category, metric))"""
LIMITS = {"distance": 1e8, "gain": 1e7, "moving": 366 * 86_400, "days": 366}   # m, m, s, days


class Goal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    year: int = Field(ge=2000, le=2100)
    category: Literal["all", "ride", "run", "hike", "ski", "water", "other"]
    metric: Literal["distance", "gain", "moving", "days"]
    target: float | None = Field(default=None, gt=0, allow_inf_nan=False)


def goals(acts: list[dict], today: date) -> list[dict]:
    """Saved goals with where they stand, and where an even pace through the year would be today."""
    with closing(segments.connect("stats.sqlite", SCHEMA)) as db:
        rows = [dict(r) for r in db.execute("SELECT year, category, metric, target FROM goals ORDER BY year DESC, rowid")]
    for g in rows:
        mine = [a for a in acts if a["day"].year == g["year"] and g["category"] in ("all", a["category"])]
        g["done"] = total(mine)[g["metric"]]
        length = (date(g["year"] + 1, 1, 1) - date(g["year"], 1, 1)).days
        g["elapsed"] = min(1, max(0, ((today - date(g["year"], 1, 1)).days + 1) / length))
    return rows


_cache: tuple = (None, None, None)      # ((store, its updated time, day), entries, result)


def current(store) -> tuple[dict, list[dict], date]:
    global _cache
    entries, _ = segments.snapshot(store)
    now = time.time()
    key = (id(store), store.updated, local_day(now))
    if _cache[0] != key:
        _cache = (key, shape(entries), build(entries, now))
    return _cache[2], _cache[1], key[2]


@router.get("/stats")
def stats(request: Request):
    body, acts, today = current(request.app.state.store)
    return {**body, "goals": goals(acts, today)}


@router.put("/stats/goals", dependencies=[Depends(segments.guard)])
def set_goal(request: Request, goal: Goal):
    if goal.target is not None and goal.target > LIMITS[goal.metric]:
        raise HTTPException(422, "That goal is larger than a year allows")
    with closing(segments.connect("stats.sqlite", SCHEMA)) as db, db:
        key = (goal.year, goal.category, goal.metric)
        if goal.target is None:
            db.execute("DELETE FROM goals WHERE year = ? AND category = ? AND metric = ?", key)
        else:
            db.execute("INSERT INTO goals VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET target = excluded.target, updated = excluded.updated",
                       (*key, goal.target, time.time()))
    _, acts, today = current(request.app.state.store)
    return {"goals": goals(acts, today)}
