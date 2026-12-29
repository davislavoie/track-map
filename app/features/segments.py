"""Segments: a stretch of one of your tracks, timed every time you pass along it again.

  GET    /api/segments                  all segments with effort count and best time
  POST   /api/segments                  {name, activity_id, start, end}: start/end are indices into that activity's track
  GET    /api/segments/{id}             one segment with every effort, ranked
  PATCH  /api/segments/{id}             {name}
  DELETE /api/segments/{id}
  GET    /api/segments/activity/{id}    the efforts in one activity, with their rank
  GET    /api/segments/suggestions      climbs repeated on at least 3 outings that aren't segments yet

Only the segments are stored (SQLite, DATA_DIR/segments.sqlite). Efforts are worked out from the tracks and kept in
memory, so new activities are matched as they come in and a better matcher never leaves old results behind.

Matching walks along the segment and the track together: the track has to pass the start in the right direction, stay
within NEAR of the line while moving forward along it, and cross the end. See follow() for what is forgiven.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import sqlite3
import sys
import threading
import time
from contextlib import closing
from urllib.parse import urlsplit

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated

from ..data import DATA_DIR, R_EARTH, elevation_gain_loss

log = logging.getLogger("track-map")
router = APIRouter()

STEP = 10.0             # m between samples of segments and tracks
NEAR = 25.0             # m from the segment's line that still counts as on it
GAP = 100.0             # m: a longer jump between recorded points is a hole, not a straight line
MIN_LENGTH, MAX_LENGTH = 200.0, 100_000.0
MAX_SEGMENTS = 300


# ---------------------------------------------------------------- requests that change something

# Names this map is opened by (MAP_HOSTS in compose.yml), plus <name>.<tailnet>.ts.net and the test client's.
HOSTS = {h.strip().lower() for h in os.getenv("MAP_HOSTS", "").split(",") if h.strip()} | {"localhost", "127.0.0.1", "testserver"}


def own_host(host: str) -> bool:
    name = host.lower().rsplit(":", 1)[0] if host.count(":") == 1 else host.lower()
    return name in HOSTS or (name.endswith(".ts.net") and name.split(".", 1)[0] in HOSTS)


def guard(request: Request) -> None:
    """The map has no login, so another website open in the same browser must not be able to change things here.
    A JSON body makes browsers ask first (CORS preflight, never granted); the origin check says no outright.
    The Host check stops DNS rebinding, where a site points its own name at this server so that Origin and Host agree."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Send JSON")
    host, origin = request.headers.get("host", ""), request.headers.get("origin")
    if not own_host(host):
        raise HTTPException(403, "Open the map by its own address")
    if (origin is not None and urlsplit(origin).netloc.lower() != host.lower()) or request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        raise HTTPException(403, "Only this map's own pages can do that")


def connect(name: str, schema: str) -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATA_DIR / name, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript(schema)
    return db


SCHEMA = """CREATE TABLE IF NOT EXISTS segments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, category TEXT NOT NULL, created REAL NOT NULL,
  activity_id TEXT NOT NULL, start_t REAL NOT NULL, end_t REAL NOT NULL, line TEXT NOT NULL)"""


# ---------------------------------------------------------------- tracks as evenly spaced samples

class Track:
    """A recording as samples at most STEP apart. `tin`/`tout`: when that spot was reached and left again, so a pause
    doesn't blur the moment a line was crossed. `jump[i]`: length of the hole before sample i (0 = none)."""

    def __init__(self, act: dict):
        d = act["detail"]
        lon, lat, t = (np.asarray(d[k], float) for k in ("lon", "lat", "t"))
        # Thinned recordings have long straight legs between points; raw ones only have them where data is missing.
        gap = math.inf if act.get("points", 0) > len(lon) else GAP
        kx, ky = scale_at(float(lat.mean()))
        xs, ys = (lon * kx).tolist(), (lat * ky).tolist()
        keep = [0]                              # drop the jitter of standing still: 5 m from the last kept point
        px, py = xs[0], ys[0]
        for i in range(1, len(xs)):
            if (xs[i] - px) ** 2 + (ys[i] - py) ** 2 >= 25:
                keep.append(i)
                px, py = xs[i], ys[i]
        k = np.array(keep)
        leave = t[np.r_[k[1:] - 1, len(t) - 1]]
        legs = np.hypot(np.diff(np.array(xs)[k]), np.diff(np.array(ys)[k]))
        n = np.where(legs > gap, 1, np.maximum(1, np.ceil(legs / STEP))).astype(int)
        leg = np.repeat(np.arange(len(legs)), n)
        f = (np.arange(len(leg)) - np.repeat(np.cumsum(n) - n, n)) / np.repeat(n, n)

        def fill(a, b=None):                    # a at the leg's start, b at its end
            b = a if b is None else b
            return np.r_[a[k[:-1]][leg] * (1 - f) + b[k[1:]][leg] * f, b[k[-1]]] if len(k) > 1 else a[k]
        self.lon, self.lat = fill(lon), fill(lat)
        gone = np.zeros(len(t))
        gone[k] = leave
        self.tin = fill(gone, t)
        self.tout = self.tin.copy()
        at = np.r_[np.cumsum(n) - n, len(leg)] if len(k) > 1 else np.array([0])     # samples that are kept points
        self.tin[at], self.tout[at] = t[k], leave
        self.step = np.r_[0.0, np.repeat(legs / n, n)] if len(k) > 1 else np.zeros(1)
        self.jump = np.where(self.step > gap, self.step, 0.0)
        e = np.array([np.nan if v is None else v for v in d["e"]], float) if d.get("e") else None
        ok = None if e is None else ~np.isnan(e)
        self.e = np.interp(self.tin, t[ok], e[ok]) if ok is not None and ok.sum() > 1 else None
        self.box = (lon.min(), lat.min(), lon.max(), lat.max())


def scale_at(lat: float) -> tuple[float, float]:
    """Metres per degree of longitude and latitude."""
    k = math.radians(1) * R_EARTH
    return k * math.cos(math.radians(lat)), k


class Line:
    """A segment's line: samples STEP apart, in metres from its start."""

    def __init__(self, lon, lat):
        self.lon, self.lat = np.asarray(lon, float), np.asarray(lat, float)
        self.kx, self.ky = scale_at(float(self.lat.mean()))
        x, y = (self.lon - self.lon[0]) * self.kx, (self.lat - self.lat[0]) * self.ky
        at = np.r_[0, np.cumsum(np.hypot(np.diff(x), np.diff(y)))]
        self.length = float(at[-1])
        even = np.linspace(0, self.length, max(2, round(self.length / STEP) + 1))
        self.x, self.y = np.interp(even, at, x), np.interp(even, at, y)
        self.gap = float(even[1])
        self.xs, self.ys = self.x.tolist(), self.y.tolist()
        m = min(len(even) - 1, 3)               # direction of travel over the first and last 30 m
        self.way_in, self.way_out = unit(self.x[m] - self.x[0], self.y[m] - self.y[0]), unit(self.x[-1] - self.x[-1 - m], self.y[-1] - self.y[-1 - m])
        pad = 2 * NEAR
        self.box = (self.lon.min() - pad / self.kx, self.lat.min() - pad / self.ky, self.lon.max() + pad / self.kx, self.lat.max() + pad / self.ky)


def unit(x: float, y: float) -> tuple[float, float]:
    h = math.hypot(x, y) or 1.0
    return x / h, y / h


# ---------------------------------------------------------------- the matcher

def match(line: Line, tr: Track) -> list[tuple[float, float]]:
    """Every (start, end) in seconds since the activity began at which `tr` runs along `line` in its direction."""
    # The track has to reach into the line's box (a partial pass is sorted out later)
    if tr.box[0] > line.box[2] or tr.box[2] < line.box[0] or tr.box[1] > line.box[3] or tr.box[3] < line.box[1]:
        return []
    x, y = (tr.lon - line.lon[0]) * line.kx, (tr.lat - line.lat[0]) * line.ky
    near = np.hypot(x, y) <= NEAR
    if not near.any() or not (np.hypot(x - line.x[-1], y - line.y[-1]) <= NEAR).any():
        return []
    side = x * line.way_in[0] + y * line.way_in[1]      # < 0: still before the start
    at = np.flatnonzero(near)
    runs = np.split(at, np.flatnonzero(np.diff(at) > 1) + 1)
    xs, ys = x.tolist(), y.tolist()
    steps, jumps = tr.step.tolist(), tr.jump.tolist()
    out, last = [], -9.0                                # last: where the previous effort ended, in samples
    for run in runs:
        lo = max(run[0] - 1, 0)
        s = side[lo:run[-1] + 2]
        over = lo + np.flatnonzero((s[:-1] < 0) & (s[1:] >= 0))
        # Someone waiting at the start may cross it a few times: the last crossing is when they set off.
        starts = [(int(i), float(side[i] / (side[i] - side[i + 1]))) for i in over[::-1][:4] if not jumps[i + 1]]
        if not starts:                                  # recording began on the line, or joined it from the side
            i = int(run[np.argmin(np.hypot(x[run], y[run]))])
            starts = [(i, 0.0)]
        for i, f in starts:
            end = follow(line, xs, ys, steps, jumps, i)
            if end is None:
                continue
            j, g = end
            # On laps, the end of one is the start of the next. A start during the last effort only counts if it leads
            # to the same finish: then they came back to the start and set off again, and that is the real start.
            again = i + f < last - 2
            if again and abs(j + g - last) > 2:
                continue
            t0 = tr.tout[i] + f * (tr.tin[i + 1] - tr.tout[i]) if f else tr.tout[i]
            t1 = tr.tout[j] + g * (tr.tin[j + 1] - tr.tout[j]) if g else tr.tin[j]
            if t1 > t0 and line.length / (t1 - t0) < 45:        # faster than that is broken timing
                if again:
                    out.pop()
                out.append((float(t0), float(t1)))
                last = j + g
                break
    return out


def follow(line: Line, xs, ys, steps, jumps, i: int) -> tuple[int, float] | None:
    """Walk the track from sample i along the line. Returns where it crosses the end (sample, fraction), or None.

    Forgiven: up to 20% of the length further than NEAR from the line (bad GPS under trees), a detour or a step back
    of up to 150 m (10% on long segments), and up to 25% missing to holes in the recording. Cutting off part of the
    line is not."""
    sx, sy, n, gap, length = line.xs, line.ys, len(line.xs), line.gap, line.length
    near2 = NEAR * NEAR
    stall, off_max = max(150.0, .1 * length), .2 * length + 30
    k, since, off, lost, cut, walked = 0, 0.0, 0.0, 0.0, 0.0, 0.0
    ex, ey, (ux, uy) = sx[-1], sy[-1], line.way_out
    best = None                                 # closest sample to the end, in case the gate is never crossed
    for j in range(i, len(xs)):
        step = steps[j] if j > i else 0.0
        x, y = xs[j], ys[j]
        walked += step
        if j > i and jumps[j]:
            lost += step
            if lost > .25 * length:
                return None
        # Best sample of the line around here: close to the point, and about as far on as the track moved
        hi = min(n, k + 2 + int((step * 1.5 + 60) / gap))
        want, score, to = k + step / gap, 1e18, -1
        for q in range(max(0, k - 3), hi):
            d2 = (sx[q] - x) ** 2 + (sy[q] - y) ** 2
            if d2 <= near2:
                s = math.sqrt(d2) + 1.5 * abs(q - want)
                if s < score:
                    score, to = s, q
        if to < 0:
            off += 0 if jumps[j] else step
            since += step
        elif to > k:
            cut += max(0.0, (to - k) * gap - 1.5 * step - gap)
            k, since = to, 0.0
        else:
            since += step
        if since > stall + (jumps[j] or 0) or off > off_max or cut > .1 * length + 30 or walked > 1.4 * length + 2 * stall:
            break
        if (n - 1 - k) * gap <= NEAR:
            d = math.hypot(x - ex, y - ey)
            if d <= NEAR and (best is None or d < best[0]):
                best = (d, j)
            if j > i and not jumps[j]:
                a = (xs[j - 1] - ex) * ux + (ys[j - 1] - ey) * uy
                b = (x - ex) * ux + (y - ey) * uy
                if a < 0 <= b:
                    f = -a / (b - a)
                    if math.hypot(xs[j - 1] + f * (x - xs[j - 1]) - ex, ys[j - 1] + f * (y - ys[j - 1]) - ey) <= NEAR:
                        return j - 1, f
            if best and d > 2 * NEAR:
                break
    return (best[1], 0.0) if best else None


def mean_hr(detail: dict, t0: float, t1: float) -> float | None:
    """Average over time (each reading counts until the next, at most a minute)."""
    if not detail.get("hr"):
        return None
    t = np.asarray(detail["t"], float)
    hr = np.array([np.nan if v is None else v for v in detail["hr"]], float)
    hold = np.minimum(np.r_[np.diff(t), 0], 60)
    w = np.clip(np.minimum(t + hold, t1) - np.maximum(t, t0), 0, None)
    w[~(hr > 0)] = 0
    return float(np.nansum(np.nan_to_num(hr) * w) / w.sum()) if w.sum() > .5 * min(t1 - t0, hold.sum()) and w.sum() else None


# ---------------------------------------------------------------- what's known about the current activities

class Book:
    """Tracks, segments and their efforts, worked out once and kept in memory."""

    def __init__(self):
        self.lock = threading.RLock()
        self.tracks: dict[str, Track] = {}
        self.lines: dict[int, Line] = {}
        self.efforts: dict[tuple[int, str], list[dict]] = {}
        self.suggested: dict | None = None      # {"key", "items"}

    def track(self, act: dict) -> Track:
        tr = self.tracks.get(act["id"])
        if tr is None:
            tr = self.tracks[act["id"]] = Track(act)
        return tr

    def rows(self) -> list[dict]:
        with closing(connect("segments.sqlite", SCHEMA)) as db:
            return [dict(r) for r in db.execute("SELECT * FROM segments ORDER BY id")]

    def line(self, row: dict) -> Line:
        if row["id"] not in self.lines:
            pts = [p.split() for p in row["line"].split(",")]
            ln = Line([float(p[0]) for p in pts], [float(p[1]) for p in pts])
            ln.e = [float(p[2]) for p in pts] if len(pts[0]) > 2 else None
            self.lines[row["id"]] = ln
        return self.lines[row["id"]]

    def all_efforts(self, row: dict, entries: list[dict], acts: dict) -> list[dict]:
        """Ranked within the kind of activity: a ride and a hike up the same road don't compete."""
        line, out = self.line(row), []
        with self.lock:
            for e in entries:
                key = (row["id"], e["id"])
                if key not in self.efforts:
                    act = acts[e["id"]]
                    self.efforts[key] = [
                        {"t0": round(a, 1), "elapsed": round(b - a, 1), "speed": line.length / (b - a),
                         "hr": mean_hr(act["detail"], a, b)} for a, b in match(line, self.track(act))]
                out += [{**x, "activity": e["id"], "name": e["name"], "category": e["category"], "start": e["start"] + x["t0"]}
                        for x in self.efforts[key]]
        out.sort(key=lambda x: (x["elapsed"], x["start"]))
        seen: dict[str, int] = {}
        for x in out:
            x["rank"] = seen[x["category"]] = seen.get(x["category"], 0) + 1
        for x in out:
            x["of"] = seen[x["category"]]
        return out


book = Book()


def snapshot(store) -> tuple[list[dict], dict]:
    with store.lock:
        if not store.updated:
            raise HTTPException(503, "Still loading activities")
        return list(store.index), dict(store.acts)


def encode_line(tr: Track, t0: float, t1: float) -> str:
    on = (tr.tout >= t0) & (tr.tin <= t1)
    cols = [tr.lon[on], tr.lat[on]] + ([tr.e[on]] if tr.e is not None else [])
    return ",".join(" ".join(f"{v:.{6 if c < 2 else 1}f}" for c, v in enumerate(p)) for p in zip(*cols))


def describe(row: dict, efforts: list[dict]) -> dict:
    line = book.line(row)
    gain, loss = elevation_gain_loss(line.e) if line.e else (None, None)
    mine = [e for e in efforts if e["category"] == row["category"]]
    return {"id": row["id"], "name": row["name"], "category": row["category"], "length": line.length, "gain": gain, "loss": loss,
            "coords": [[round(a, 6), round(b, 6)] for a, b in zip(line.lon.tolist(), line.lat.tolist())],
            "efforts": len(efforts), "outings": len({e["activity"] for e in efforts}),
            "best": min(mine, key=lambda e: e["rank"], default=None), "last": max(mine, key=lambda e: e["start"], default=None)}


# ---------------------------------------------------------------- climbs repeated often

CLIMB_GAIN, CLIMB_GRADE, CLIMB_DIP = 25.0, .025, 15.0    # m of climbing, average steepness, m it may drop in between
MIN_OUTINGS = 3


def climbs(tr: Track) -> list[tuple[int, int]]:
    """Sample ranges that climb at least CLIMB_GAIN without dropping more than CLIMB_DIP on the way."""
    if tr.e is None or len(tr.e) < 20:
        return []
    e = np.convolve(np.pad(tr.e, 2, mode="edge"), np.ones(5) / 5, "valid")     # ~50 m
    at = np.cumsum(tr.step)
    out, lo, hi = [], 0, 0
    for i in range(1, len(e) + 1):
        if i == len(e) or e[i] < e[hi] - CLIMB_DIP:
            if e[hi] - e[lo] >= CLIMB_GAIN:
                # Cut off the flat approach: the part where climbing beats CLIMB_GRADE by the most
                v = (e - CLIMB_GRADE * at)[lo:hi + 1]
                low = np.minimum.accumulate(v)
                b = int(np.argmax(v - low))
                a = int(np.argmin(v[:b + 1]))
                a, b = a + lo, b + lo
                if e[b] - e[a] >= CLIMB_GAIN and at[b] - at[a] >= 300 and not tr.jump[a + 1:b + 1].any():
                    out.append((a, b))
            lo = hi = i if i < len(e) else hi
        elif e[i] > e[hi]:
            hi = i
        elif e[i] < e[lo]:
            lo = hi = i
    return out


def overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Shared time as a part of the shorter of the two."""
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0])) / max(1e-9, min(a[1] - a[0], b[1] - b[0]))


def suggest(entries: list[dict], acts: dict, taken: list[Line], track=None) -> list[dict]:
    track = track or book.track
    use = [e for e in entries if e["category"] in ("ride", "run", "hike", "ski") and not e["type"].startswith("resort")]
    found = []
    for e in use:
        tr = track(acts[e["id"]])
        for a, b in climbs(tr):
            found.append((e, Line(tr.lon[a:b + 1], tr.lat[a:b + 1]), (float(tr.tout[a]), float(tr.tin[b])), float(tr.e[b] - tr.e[a])))
    groups = []
    for e, line, span, gain in found:
        hits = {}
        for o in use:
            got = match(line, track(acts[o["id"]]))
            if got:
                hits[o["id"]] = got
        if len(hits) >= MIN_OUTINGS:
            groups.append((len(hits) * math.sqrt(gain), e, line, span, gain, hits))
    groups.sort(key=lambda g: -g[0])
    # Nearly the same climb turns up once per outing, and as a longer or shorter version: keep the best-scoring one.
    covered: dict[str, list] = {}
    for line in taken:
        for o in use:
            covered.setdefault(o["id"], []).extend(match(line, track(acts[o["id"]])))
    out = []
    for score, e, line, span, gain, hits in groups:
        if any(overlap(span, c) > .6 for c in covered.get(e["id"], ())):
            continue
        for aid, spans in hits.items():
            covered.setdefault(aid, []).extend(spans)
        t = np.asarray(acts[e["id"]]["detail"]["t"], float)
        out.append({"activity_id": e["id"], "from": e["name"], "category": e["category"], "length": line.length, "gain": gain,
                    "start": int(np.abs(t - span[0]).argmin()), "end": int(np.abs(t - span[1]).argmin()),
                    "outings": len(hits), "efforts": sum(map(len, hits.values())),
                    "coords": [[round(a, 6), round(b, 6)] for a, b in zip(line.lon.tolist(), line.lat.tolist())]})
        if len(out) >= 20:
            break
    return out


def refresh(store) -> None:
    """Match anything new, then look for climbs to suggest (the slow part, so only here)."""
    entries, acts = snapshot(store)
    rows = book.rows()
    for row in rows:
        book.all_efforts(row, entries, acts)
    key = (tuple(e["id"] for e in entries), tuple(r["id"] for r in rows))
    if book.suggested is None or book.suggested["key"] != key:
        t = time.time()
        items = suggest(entries, acts, [book.line(r) for r in rows])
        book.suggested = {"key": key, "items": items}
        log.info("segments: %d, climbs suggested: %d (%.1fs)", len(rows), len(items), time.time() - t)


async def background():
    while True:
        await asyncio.sleep(5)
        try:
            main = sys.modules.get("app.mine")      # imported by then; importing it at the top would be circular
            if main and main.store.updated:
                await asyncio.to_thread(refresh, main.store)
        except Exception as e:
            log.warning("segments: %s", e)


# ---------------------------------------------------------------- endpoints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class NewSegment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    activity_id: str = Field(min_length=1, max_length=64)
    start: int = Field(ge=0, le=1_000_000)
    end: int = Field(ge=0, le=1_000_000)


class Rename(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name


def find(segment_id: int) -> dict:
    row = next((r for r in book.rows() if r["id"] == segment_id), None)
    if row is None:
        raise HTTPException(404, "No such segment")
    return row


def full(store, row: dict) -> dict:
    efforts = book.all_efforts(row, *snapshot(store))
    return {**describe(row, efforts), "list": efforts}


@router.get("/segments")
def segments(request: Request):
    entries, acts = snapshot(request.app.state.store)
    return {"segments": [describe(r, book.all_efforts(r, entries, acts)) for r in book.rows()]}


@router.get("/segments/suggestions")
def suggestions(request: Request):
    s = book.suggested
    return {"ready": s is not None, "items": s["items"] if s else []}


@router.get("/segments/activity/{activity_id}")
def for_activity(request: Request, activity_id: str):
    entries, acts = snapshot(request.app.state.store)
    if not any(e["id"] == activity_id for e in entries):
        raise HTTPException(404, "No such activity")
    out = []
    for row in book.rows():
        efforts = book.all_efforts(row, entries, acts)
        mine = [e for e in efforts if e["activity"] == activity_id]
        if mine:
            best = next(e for e in efforts if e["category"] == mine[0]["category"])
            out += [{"segment": row["id"], "segment_name": row["name"], "length": book.line(row).length,
                     "best": best["elapsed"], **e} for e in sorted(mine, key=lambda e: e["t0"])]
    return {"efforts": out}


@router.get("/segments/{segment_id}")
def segment(request: Request, segment_id: int):
    return full(request.app.state.store, find(segment_id))


@router.post("/segments", status_code=201, dependencies=[Depends(guard)])
def create(request: Request, new: NewSegment):
    entries, acts = snapshot(request.app.state.store)
    entry = next((e for e in entries if e["id"] == new.activity_id), None)
    if entry is None:
        raise HTTPException(404, "No such activity")
    act = acts[new.activity_id]
    t = act["detail"]["t"]
    if not new.start < new.end < len(t):
        raise HTTPException(422, "The end has to come after the start")
    tr = book.track(act)
    text = encode_line(tr, t[new.start], t[new.end])
    row = {"id": -1, "name": new.name, "category": entry["category"], "activity_id": new.activity_id,
           "start_t": t[new.start], "end_t": t[new.end], "line": text, "created": time.time()}
    with book.lock:
        if text.count(",") < 2:
            raise HTTPException(422, "Too short: pick at least 200 m")
        book.lines.pop(-1, None)
        line = book.line(row)
        book.lines.pop(-1, None)
        if not MIN_LENGTH <= line.length <= MAX_LENGTH:
            raise HTTPException(422, "Pick a stretch between 650 ft and 60 miles (200 m and 100 km)")
        if not match(line, tr):
            raise HTTPException(422, "The recording has too many gaps here to time it; try another stretch")
        with closing(connect("segments.sqlite", SCHEMA)) as db, db:
            if db.execute("SELECT COUNT(*) FROM segments").fetchone()[0] >= MAX_SEGMENTS:
                raise HTTPException(409, f"There are already {MAX_SEGMENTS} segments; delete some first")
            cols = [c for c in row if c != "id"]
            row["id"] = db.execute(f"INSERT INTO segments ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                                   [row[c] for c in cols]).lastrowid
    return full(request.app.state.store, row)


@router.patch("/segments/{segment_id}", dependencies=[Depends(guard)])
def rename(request: Request, segment_id: int, new: Rename):
    find(segment_id)
    with closing(connect("segments.sqlite", SCHEMA)) as db, db:
        db.execute("UPDATE segments SET name = ? WHERE id = ?", (new.name, segment_id))
    return full(request.app.state.store, find(segment_id))


@router.delete("/segments/{segment_id}", dependencies=[Depends(guard)])
def delete(segment_id: int):
    find(segment_id)
    with closing(connect("segments.sqlite", SCHEMA)) as db, db:
        db.execute("DELETE FROM segments WHERE id = ?", (segment_id,))
    return {"deleted": segment_id}
