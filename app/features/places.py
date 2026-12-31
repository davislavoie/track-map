"""Place search: type a name ("camels hump", "bolton") or a coordinate ("44.31, -72.88") and jump there.

  GET /api/places?q=...&lat=&lon=   {"places": [{"name", "kind", "label", "lat", "lon", "ele_m"?, "bbox"?}]}, at most 8

Names come from the land store (GEO_DIR/land/land.sqlite, table feat: peaks, named trails, ski runs, parking, huts, lakes,
trailheads, resorts), from resorts.json, towns and villages (GEO_DIR/land/towns.json, pipeline/towns.py), and from the finder's ski lines (GEO_DIR/spots/spots.json.gz: "above Ranch Brook" finds
them; a result carries "line", the id the page opens like a share link). Segments of one name that are near each other are one place with a bbox.
The index is built on first use and rebuilt when the sqlite file changes. A missing file gives no places, not an error.
"""
from __future__ import annotations

import bisect
import heapq
import json
import logging
import math
import pickle
import os
import re
import sqlite3
import threading
import unicodedata
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
from fastapi import APIRouter, Query

log = logging.getLogger("track-map")
router = APIRouter()
GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
DB = GEO / "land" / "land.sqlite"
SPOTS = GEO / "spots" / "spots.json.gz"
TOWNS = GEO / "land" / "towns.json"     # pipeline/towns.py
RESORTS = json.loads(Path(__file__).with_name("resorts.json").read_text())["resorts"]
R = 6378137.0
MERGE_M = 2000            # same name and kind this close: one place
LIMIT = 8
QMAX = 80

# (layer, kind) -> (kind, label). Kinds are what the front end draws an icon for.
PEAK = {("peak", "peak"): ("peak", "Peak"), ("peak", "saddle"): ("saddle", "Saddle or gap")}
TRAILS = {("trail", "path"): "Trail", ("trail", "footway"): "Path", ("trail", "track"): "Track", ("trail", "bridleway"): "Bridleway",
          ("trail", "steps"): "Steps", ("route", "hiking"): "Hiking trail", ("route", "ski"): "Ski trail",
          ("route", "snowmobile"): "Snowmobile trail", ("route", "catamount"): "Trail"}
SKI = {"glade": "Glade", "skitour": "Backcountry ski line", "backcountry": "Backcountry ski line", "downhill": "Ski run", "nordic": "Nordic ski trail"}
HUT = {"shelter": "Shelter", "alpine_hut": "Hut", "wilderness_hut": "Hut"}
WATER = {"lake", "pond", "reservoir", "water", "pool", "quarry_lake", "lagoon", "cove", "basin"}
# how much a kind matters when names tie (lower first)
IMPORTANCE = {"town": 0, "peak": 0, "resort": 1, "saddle": 2, "trail": 3, "ski": 4, "parking": 5, "trailhead": 5, "hut": 6, "water": 7, "line": 8}
LINE = {"trail", "ski", "line"}   # these get a bbox
LAYERS = ("peak", "trail", "route", "piste", "parking", "hut", "water", "resort", "trailhead")


def _classify(layer: str, kind: str):
    if layer == "parking":
        return "parking", "Parking"
    if layer == "trailhead":
        return "trailhead", "Trailhead"
    if layer == "resort":
        return "resort", "Ski resort"
    if layer == "piste" and kind in SKI:
        return "ski", SKI[kind]
    if layer == "hut" and kind in HUT:
        return "hut", HUT[kind]
    if layer == "water" and kind in WATER:
        return "water", "Lake or pond"
    if (layer, kind) in PEAK:
        return PEAK[(layer, kind)]
    if (layer, kind) in TRAILS:
        return "trail", TRAILS[(layer, kind)]
    return None


# ------------------------------------------------------------ text
def _word(w: str) -> str:
    return {"mt": "mount", "mtn": "mount", "st": "saint"}.get(w, w)


def _norm(s: str) -> list[str]:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"['’`´]", "", s)              # Camel's -> camels
    return re.sub(r"[\W_]+", " ", s).split()


def _alts(tok: str) -> list[str]:
    """Words a typed token may start: "st" is saint or st, "mt"/"mtn" are mount (names are written out)."""
    return ["saint", "st"] if tok == "st" else [_word(tok)]


# ------------------------------------------------------------ index
class _Index:
    def __init__(self, entries: list[dict]):
        self.entries = entries
        postings: dict[str, list[int]] = defaultdict(list)
        for i, e in enumerate(entries):
            for w in set(e["nname"].split()):
                postings[w].append(i)
        self.postings = dict(postings)
        self.vocab = sorted(self.postings)


def _lonlat(x: float, y: float) -> tuple[float, float]:
    return x / R * 180 / math.pi, (2 * math.atan(math.exp(y / R)) - math.pi / 2) * 180 / math.pi


def _merge(group: list[dict]) -> list[dict]:
    """Same name and kind within MERGE_M of each other: one place, with the bbox of all of them."""
    if len(group) == 1:
        return group
    group.sort(key=lambda e: e["id"])
    B = np.array([e["b"] for e in group], float)
    n, parent = len(group), list(range(len(group)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n - 1):
        cl = math.cos(math.radians(group[i]["lat"]))
        dx = np.maximum(0, np.maximum(B[i, 0] - B[i + 1:, 2], B[i + 1:, 0] - B[i, 2])) * 111320 * cl
        dy = np.maximum(0, np.maximum(B[i, 1] - B[i + 1:, 3], B[i + 1:, 1] - B[i, 3])) * 110574
        for j in np.nonzero(np.hypot(dx, dy) <= MERGE_M)[0] + i + 1:
            parent[find(int(j))] = find(i)
    clusters: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        clusters[find(i)].append(i)
    out = []
    for idx in clusters.values():
        first = group[idx[0]]
        b = [min(B[idx, 0]), min(B[idx, 1]), max(B[idx, 2]), max(B[idx, 3])]
        ele = next((group[i]["ele"] for i in idx if group[i]["ele"] is not None), None)
        b = [float(v) for v in b]
        out.append({**first, "b": b, "lat": (b[1] + b[3]) / 2, "lon": (b[0] + b[2]) / 2, "ele": ele})
    return out


def _build(path: Path) -> _Index:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = con.execute(f"SELECT id, layer, kind, name, attrs, wkb FROM feat WHERE name IS NOT NULL AND name <> '' "
                           f"AND layer IN ({','.join('?' * len(LAYERS))})", LAYERS).fetchall()
    finally:
        con.close()
    items = []
    for fid, layer, kind, name, attrs, wkb in rows:
        c = _classify(layer, kind)
        if not c:
            continue
        k, label = c
        x0, y0, x1, y1 = (float(v) for v in shapely.bounds(shapely.from_wkb(wkb)))
        lo0, la0 = _lonlat(x0, y0)
        lo1, la1 = _lonlat(x1, y1)
        try:
            ele = round(float((json.loads(attrs or "{}")).get("ele")))
        except (TypeError, ValueError):
            ele = None
        items.append(_item(fid, name, k, label, [lo0, la0, lo1, la1], ele))
    for r in RESORTS:   # ours: opens the resort's page; outranks OSM's copies of it (see _consolidate)
        it = _item(-1 - len(items), r["name"], "resort", f"Ski resort, {r['state']}", [r["lon"], r["lat"], r["lon"], r["lat"]], None)
        it["resort"], it["rank"] = r["id"], -1
        items.append(it)
    items += _towns()
    items += _lines()
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for it in items:
        groups[(it["nname"], it["kind"])].append(it)
    entries = []
    for g in groups.values():
        for e in _merge(g):
            e["lat"], e["lon"] = round(e["lat"], 6), round(e["lon"], 6)
            if e["kind"] not in LINE:
                e.pop("b")
            entries.append(e)
    log.info("places: %d from %d rows", len(entries), len(rows))
    return _Index(entries)


def _towns() -> list[dict]:
    """Cities, towns and villages first among equal names; hamlets (many, often named after a lake or pond) after everything but ski lines."""
    try:
        towns = json.loads(TOWNS.read_text())["towns"]
    except (OSError, ValueError, KeyError):
        return []
    out = []
    for t in towns:
        e = _item(-1_000_000 - t["osm"], t["name"], "town", t["label"], [t["lon"], t["lat"], t["lon"], t["lat"]], None)
        if t["place"] == "hamlet":
            e["rank"] = 7.5
        out.append(e)
    return out


def _lines() -> list[dict]:
    """The finder's ski lines, best first (so a group of neighbours with one name opens its best line)."""
    try:   # the lines the spot finder already holds: parsing the file again here cost 1.7 GB
        from . import spots as finder
        spots = finder.base()["spots"]
    except Exception:
        log.exception("places: no ski lines")
        return []
    out = []
    for rank, sp in enumerate(sorted(spots, key=lambda x: -x.get("score", 0))):
        if not sp.get("name") or not sp.get("access"):
            continue
        xs, ys = [p[0] for p in sp["line"]], [p[1] for p in sp["line"]]
        it = _item(-10_000_000 + rank, sp["name"], "line", "Ski line the finder picked", [min(xs), min(ys), max(xs), max(ys)], round(sp["top"]))
        it["line"] = sp["id"]
        out.append(it)
    return out


def _item(fid, name, kind, label, b, ele) -> dict:
    nname = " ".join(_word(w) for w in _norm(name))
    return {"id": fid, "name": name, "nname": nname, "kind": kind, "label": label, "b": b,
            "lat": (b[1] + b[3]) / 2, "lon": (b[0] + b[2]) / 2, "ele": ele}


_lock = threading.Lock()
_state: dict = {"stamp": None, "index": None}
_EMPTY = _Index([])


def _index() -> _Index | None:
    try:
        st = DB.stat()
    except OSError:
        return None
    try:
        sp = SPOTS.stat().st_mtime_ns
    except OSError:
        sp = None
    try:
        tw = TOWNS.stat().st_mtime_ns
    except OSError:
        tw = None
    stamp = (st.st_mtime_ns, st.st_size, sp, tw)
    if _state["stamp"] == stamp:
        return _state["index"]
    with _lock:
        if _state["stamp"] != stamp:
            _state["index"] = _from_disk(stamp) or _built(stamp)
            _state["stamp"] = stamp
        return _state["index"]


# The built index on disk: after a restart it loads in well under a second instead of being rebuilt (5 s alone, 40 s while the
# rest of the server starts up: the first search waited that long, Davis 31 Dec). Keyed by the sources and this code.
INDEX_CACHE = Path(os.getenv("CACHE_DIR", "/tmp")) / "places-index.pkl"


def _key(stamp) -> str:
    code = Path(__file__).stat().st_mtime_ns, Path(__file__).with_name("resorts.json").stat().st_mtime_ns
    return repr((stamp, code))


def _from_disk(stamp) -> _Index | None:
    try:
        with INDEX_CACHE.open("rb") as f:
            key, idx = pickle.load(f)
        return idx if key == _key(stamp) else None
    except Exception:
        return None


def _built(stamp) -> _Index:
    try:
        idx = _build(DB)
    except Exception:
        log.exception("places: could not read %s", DB)
        return _EMPTY
    try:
        tmp = INDEX_CACHE.with_suffix(".tmp")
        with tmp.open("wb") as f:
            pickle.dump((_key(stamp), idx), f, protocol=pickle.HIGHEST_PROTOCOL)
        tmp.replace(INDEX_CACHE)
    except OSError as e:
        log.warning("places: index not kept on disk: %s", e)
    return idx


# ------------------------------------------------------------ coordinates
def _part(p: str) -> str:
    return (rf"(?P<{p}sign>[-+])?\s*(?P<{p}d>\d{{1,3}}(?:\.\d+)?)\s*(?:°|º|deg\b|d\b)?\s*"
            rf"(?:(?P<{p}m>\d{{1,2}}(?:\.\d+)?)\s*(?:'|′|’|m\b)\s*)?"
            rf"(?:(?P<{p}s>\d{{1,2}}(?:\.\d+)?)\s*(?:\"|″|''|s\b)\s*)?"
            rf"(?P<{p}h>[NSEW])?")


COORD = re.compile(rf"\s*{_part('a')}\s*[,;/]?\s*{_part('b')}\s*", re.I)


def _value(m, p: str) -> float | None:
    v = float(m[f"{p}d"]) + (float(m[f"{p}m"]) / 60 if m[f"{p}m"] else 0) + (float(m[f"{p}s"]) / 3600 if m[f"{p}s"] else 0)
    if m[f"{p}sign"] == "-":
        v = -v
    h = (m[f"{p}h"] or "").upper()
    if h in ("S", "W"):
        v = -abs(v)
    return v


def parse_coords(q: str) -> tuple[float, float] | None:
    m = COORD.fullmatch(q)
    if not m:
        return None
    lat, lon = _value(m, "a"), _value(m, "b")
    if (m["ah"] or "").upper() in ("E", "W") or (m["bh"] or "").upper() in ("N", "S"):   # written lon first
        lat, lon = lon, lat
    if abs(lat) > 90 or abs(lon) > 180:
        return None
    return lat, lon


# ------------------------------------------------------------ search
def _km(a: float, b: float, c: float, d: float) -> float:
    p1, p2 = math.radians(a), math.radians(c)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(d - b) / 2) ** 2
    return 6371 * 2 * math.asin(min(1, math.sqrt(h)))


def _matches(idx: _Index, toks: list[str]) -> set[int]:
    found = None
    for t in toks:
        ids: set[int] = set()
        for a in _alts(t):
            i = bisect.bisect_left(idx.vocab, a)
            while i < len(idx.vocab) and idx.vocab[i].startswith(a):
                ids.update(idx.postings[idx.vocab[i]])
                i += 1
        found = ids if found is None else found & ids
        if not found:
            break
    return found or set()


def search(q: str, lat: float | None = None, lon: float | None = None, limit: int = LIMIT) -> list[dict]:
    q = (q or "")[:QMAX].strip()
    if not q:
        return []
    c = parse_coords(q)
    if c:
        la, lo = c
        return [{"name": f"{la:.5f}, {lo:.5f}", "kind": "coordinates", "label": "Coordinates", "lat": round(la, 6), "lon": round(lo, 6)}]
    if len(q) < 2:
        return []
    idx = _index()
    if idx is None:
        return []
    toks = _norm(q)
    if not toks:
        return []
    qn = " ".join(_word(t) for t in toks)
    here = lat is not None and lon is not None
    scored = []
    for i in _matches(idx, toks):
        e = idx.entries[i]
        # exact name first; then what matters (peaks, towns, resorts before tracks), so "mans" finds Mount Mansfield before Mansfield Lane
        exact, prefix = e["nname"] == qn, e["nname"].startswith(qn)
        d = _km(lat, lon, e["lat"], e["lon"]) if here else 0.0
        scored.append(((not exact, e.get("rank", IMPORTANCE.get(e["kind"], 9)), not prefix, d), i))
    out = []
    ours = idx.__dict__.setdefault("ours", [e for e in idx.entries if e.get("resort")])
    for e in _consolidate([idx.entries[i] for _, i in heapq.nsmallest(limit * 4, scored, key=lambda t: t[0])], ours)[:limit]:
        r = {"name": e["name"], "kind": e["kind"], "label": e["label"], "lat": e["lat"], "lon": e["lon"]}
        if e.get("ele") is not None:
            r["ele_m"] = e["ele"]
        if "b" in e:
            r["bbox"] = [round(v, 6) for v in e["b"]]
        if e.get("line"):
            r["line"] = e["line"]
        if e.get("resort"):
            r["resort"] = e["resort"]
        out.append(r)
    return out


DUP_KINDS = {"resort", "parking", "trailhead"}
RESORT_WORDS = {"resort", "ski", "area", "skiing", "lodge", "base", "the"}
MAX_LINES = 2


def _core(nname: str) -> str:
    return " ".join(w for w in nname.split() if w not in RESORT_WORDS)


def _consolidate(cands: list[dict], all_ours: list[dict] = ()) -> list[dict]:
    """One row per real thing (Davis, 31 Dec: "Jay peak" gave the resort twice, its parking and three ski lines). A resort from
    resorts.json swallows OSM's resort areas, parkings and trailheads named after it within 5 km, and takes the best place among
    them; at most MAX_LINES finder lines."""
    cands = list(cands)
    pos = {id(e): k for k, e in enumerate(cands)}
    ours = [e for e in cands if e.get("resort")]
    extra = [r for r in all_ours if id(r) not in pos]   # "jay peak resort" doesn't match our "Jay Peak", but OSM's copy does
    drop, lines = set(), 0
    for k, e in enumerate(cands):
        if e.get("resort"):
            continue
        if e["kind"] == "line":
            lines += 1
            if lines > MAX_LINES:
                drop.add(id(e))
            continue
        if e["kind"] not in DUP_KINDS:
            continue
        c = _core(e["nname"])
        for r in ours + extra:
            rc = _core(r["nname"])
            if rc and c and (c.startswith(rc) or rc.startswith(c)) and _km(e["lat"], e["lon"], r["lat"], r["lon"]) <= 5:
                drop.add(id(e))
                if id(r) not in pos: cands.append(r); ours.append(r); extra.remove(r); pos[id(r)] = k
                else: pos[id(r)] = min(pos[id(r)], k)
                break
    keep = [e for e in cands if id(e) not in drop]
    return sorted(keep, key=lambda e: pos[id(e)])


def warm_up(_store):
    _index()


@router.get("/places")
def api_places(q: str = "", lat: float | None = Query(None, ge=-90, le=90), lon: float | None = Query(None, ge=-180, le=180)):
    return {"places": search(q, lat, lon)}
