"""OpenStreetMap extracts (Geofabrik) -> GEO_DIR/land/osm.pkl: [(kind, osm id, tags, shapely geometry in lon/lat)].

A small reader for the .osm.pbf format (protobuf wire format + numpy), so no osmium/GDAL vector driver is needed.
Data © OpenStreetMap contributors, ODbL.
"""
import datetime as dt
import pickle
import struct
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import requests
import shapely
from shapely.geometry import LineString, Point, Polygon

from land_common import HEADERS, LAND, REGION

STATES = ["vermont", "new-hampshire", "new-york"]
PAD = 0.05
WAY_KEYS = {"highway", "aerialway", "waterway", "landuse", "natural", "amenity", "power", "leisure", "tourism", "gladed"}
LANDUSE = {"winter_sports", "quarry"}
NATURAL = {"cliff", "water", "scree", "bare_rock", "arete", "ridge", "glade", "grassland", "wetland"}
ROUTES = {"hiking", "foot", "ski", "piste", "snowmobile", "snowshoe"}


# ---------- protobuf ----------
def fields(b):
    """(field number, value) pairs; length-delimited values as memoryviews."""
    i, n = 0, len(b)
    while i < n:
        k = s = 0
        while True:
            c = b[i]; i += 1
            k |= (c & 127) << s; s += 7
            if c < 128: break
        w = k & 7
        if w == 0:
            v = s = 0
            while True:
                c = b[i]; i += 1
                v |= (c & 127) << s; s += 7
                if c < 128: break
            yield k >> 3, v
        elif w == 2:
            ln = s = 0
            while True:
                c = b[i]; i += 1
                ln |= (c & 127) << s; s += 7
                if c < 128: break
            yield k >> 3, b[i:i + ln]; i += ln
        else:
            size = 8 if w == 1 else 4
            yield k >> 3, b[i:i + size]; i += size


def varints(b) -> np.ndarray:
    a = np.frombuffer(b, np.uint8)
    if not len(a):
        return np.empty(0, np.int64)
    last = a < 128
    group = np.concatenate(([0], np.cumsum(last)[:-1]))
    start = np.concatenate(([0], np.nonzero(last)[0][:-1] + 1))
    shift = (np.arange(len(a)) - start[group]) * 7
    out = np.zeros(group[-1] + 1, np.uint64)
    np.bitwise_or.at(out, group, (a & 127).astype(np.uint64) << shift.astype(np.uint64))
    return out.astype(np.int64)


def zigzag(b):
    v = varints(b)
    return (v >> 1) ^ -(v & 1)


def blobs(path):
    with open(path, "rb") as f:
        while h := f.read(4):
            head = dict(fields(f.read(struct.unpack(">I", h)[0])))
            kind, size = bytes(head[1]).decode(), head[3]
            if kind == "OSMData":
                yield str(path), f.tell(), size
            f.seek(size, 1)


def block(job):
    path, off, size = job
    with open(path, "rb") as f:
        f.seek(off)
        blob = dict(fields(memoryview(f.read(size))))
    raw = memoryview(zlib.decompress(blob[3]) if 3 in blob else blob[1])
    strings, groups, gran, lat0, lon0 = [], [], 100, 0, 0
    for k, v in fields(raw):
        if k == 1: strings = [bytes(x) for _, x in fields(v)]
        elif k == 2: groups.append(v)
        elif k == 17: gran = v
        elif k == 19: lat0 = v
        elif k == 20: lon0 = v
    return strings, groups, gran, lat0, lon0


def tags_of(d, strings):
    if 2 not in d:
        return {}
    return {strings[k].decode("utf-8", "replace"): strings[v].decode("utf-8", "replace") for k, v in zip(varints(d[2]).tolist(), varints(d[3]).tolist())}


# ---------- what to keep ----------
def want_node(t):
    return (t.get("amenity") in ("parking", "shelter") or t.get("highway") == "trailhead" or t.get("information") == "trailhead"
            or t.get("natural") in ("peak", "saddle", "cliff") or t.get("tourism") in ("alpine_hut", "wilderness_hut"))


def want_way(t):
    if any(k.startswith("piste:") for k in t): return True
    if not WAY_KEYS & t.keys(): return False
    return ("highway" in t or "aerialway" in t or "waterway" in t or t.get("landuse") in LANDUSE or t.get("natural") in NATURAL
            or t.get("amenity") == "parking" or t.get("power") == "line" or "gladed" in t)


def want_rel(t):
    return (t.get("type") == "route" and t.get("route") in ROUTES) or (t.get("type") in ("multipolygon", "site") and want_way(t))


def read_nodes(job):
    """Coordinates inside REGION plus the tagged points, and whether the block also has ways/relations."""
    strings, groups, gran, lat0, lon0 = block(job)
    ids, xs, ys, pts, other = [], [], [], [], False
    for g in groups:
        for k, v in fields(g):
            if k != 2:
                other = True
                break
            d = dict(fields(v))
            i = np.cumsum(zigzag(d[1]))
            y, x = (lat0 + gran * np.cumsum(zigzag(d[8]))) * 1e-9, (lon0 + gran * np.cumsum(zigzag(d[9]))) * 1e-9
            keep = (x > REGION[0] - PAD) & (x < REGION[2] + PAD) & (y > REGION[1] - PAD) & (y < REGION[3] + PAD)
            ids.append(i[keep]); xs.append(x[keep]); ys.append(y[keep])
            if keep.any() and 10 in d:
                kv = varints(d[10])
                # key/value pairs alternate and 0 ends a node, so walk only nodes that have tags
                ends = np.nonzero(kv == 0)[0]
                starts = np.concatenate(([0], ends[:-1] + 1))
                for n in np.nonzero((ends > starts) & keep)[0]:
                    s = kv[starts[n]:ends[n]].tolist()
                    t = {strings[a].decode(): strings[b].decode("utf-8", "replace") for a, b in zip(s[::2], s[1::2])}
                    if want_node(t):
                        pts.append((int(i[n]), t, float(x[n]), float(y[n])))
    cat = lambda a, t: np.concatenate(a) if a else np.empty(0, t)
    return cat(ids, np.int64), cat(xs, float), cat(ys, float), pts, other


def read_rels(job):
    strings, groups, *_ = block(job)
    out = []
    for g in groups:
        for k, v in fields(g):
            if k != 4: break
            d = dict(fields(v))
            t = tags_of(d, strings)
            if want_rel(t):
                mem = np.cumsum(zigzag(d[9])) if 9 in d else np.empty(0, np.int64)
                roles = [strings[r].decode() for r in varints(d.get(8, b""))]
                out.append((d[1], t, [(int(m), r) for m, r, ty in zip(mem, roles, varints(d.get(10, b""))) if ty == 1]))
    return out


NODES = None   # (ids, lon, lat): set before the workers fork
MEMBERS = set()


def read_ways(job):
    strings, groups, *_ = block(job)
    ids, xs, ys = NODES
    out = []
    for g in groups:
        for k, v in fields(g):
            if k != 3: break
            d = dict(fields(v))
            if 8 not in d: continue
            t = tags_of(d, strings)
            if d[1] not in MEMBERS and not want_way(t): continue
            refs = np.cumsum(zigzag(d[8]))
            j = np.clip(np.searchsorted(ids, refs), 0, len(ids) - 1)
            ok = ids[j] == refs
            if ok.sum() >= 2:   # ways crossing the edge of REGION are cut there
                out.append((d[1], t, np.column_stack([xs[j[ok]], ys[j[ok]]]), bool(ok.all() and refs[0] == refs[-1] and len(refs) > 3)))
    return out


def rings(parts):
    lines = [shapely.linestrings(p) for p in parts]
    return list(shapely.get_parts(shapely.polygonize([shapely.unary_union(lines)]))) if lines else []


def area_like(t):
    return (t.get("area") == "yes" or t.get("amenity") == "parking" or t.get("landuse") in LANDUSE or "gladed" in t and "piste:type" not in t
            or t.get("natural") in NATURAL - {"cliff", "arete", "ridge"})


def main():
    global NODES, MEMBERS
    src = LAND / "osm"
    src.mkdir(parents=True, exist_ok=True)
    jobs, dates = [], {}
    for s in STATES:
        p = src / f"{s}.osm.pbf"
        if not p.exists():
            with requests.get(f"https://download.geofabrik.de/north-america/us/{s}-latest.osm.pbf", headers=HEADERS, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(p.with_suffix(".part"), "wb") as f:
                    for c in r.iter_content(1 << 20): f.write(c)
            p.with_suffix(".part").replace(p)
        with open(p, "rb") as f:   # header block: the extract's own timestamp
            head = dict(fields(f.read(struct.unpack(">I", f.read(4))[0])))
            h = dict(fields(memoryview(zlib.decompress(dict(fields(memoryview(f.read(head[3]))))[3]))))
            if 32 in h: dates[s] = dt.datetime.fromtimestamp(h[32], dt.UTC).date().isoformat()
        jobs += blobs(p)
    print(len(jobs), "blocks", dates, flush=True)

    with ProcessPoolExecutor(12) as ex:
        res = list(ex.map(read_nodes, jobs, chunksize=8))
    ids = np.concatenate([r[0] for r in res]); xs = np.concatenate([r[1] for r in res]); ys = np.concatenate([r[2] for r in res])
    ids, first = np.unique(ids, return_index=True)
    NODES = ids, xs[first], ys[first]
    pts = {p[0]: p for r in res for p in r[3]}
    rest = [j for j, r in zip(jobs, res) if r[4]]
    print(len(ids), "nodes,", len(pts), "points,", len(rest), "way/relation blocks", flush=True)
    with ProcessPoolExecutor(12) as ex:
        rels = {r[0]: r for rr in ex.map(read_rels, rest, chunksize=4) for r in rr}
    MEMBERS = {m for r in rels.values() for m, _ in r[2]}
    with ProcessPoolExecutor(12) as ex:   # forked after NODES and MEMBERS are set
        ways = {w[0]: w for ww in ex.map(read_ways, rest, chunksize=4) for w in ww}
    print(len(ways), "ways,", len(rels), "relations", flush=True)

    out = [("n", i, t, Point(x, y)) for i, t, x, y in pts.values()]
    for i, t, xy, closed in ways.values():
        if want_way(t):
            out.append(("w", i, t, Polygon(xy) if closed and area_like(t) else LineString(xy)))
    for i, t, members in rels.values():
        mine = [(ways[m], role) for m, role in members if m in ways]
        if not mine: continue
        if t.get("type") == "route":
            out.append(("r", i, t, shapely.multilinestrings([shapely.linestrings(w[2]) for w, _ in mine])))
        else:
            outer = shapely.unary_union(rings([w[2] for w, role in mine if role != "inner"]))
            inner = shapely.unary_union(rings([w[2] for w, role in mine if role == "inner"]))
            if not outer.is_empty:
                out.append(("r", i, t, outer.difference(inner)))
    with open(LAND / "osm.pkl", "wb") as f:
        pickle.dump({"dates": dates, "features": out}, f)
    print(len(out), "features ->", LAND / "osm.pkl")


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("fork")   # workers share NODES without copying
    if "--check" in sys.argv:
        STATES = ["vermont"]
    main()
