#!/usr/bin/env python3
"""Names that tell ski lines apart: "Bald Mountain, east side" is 119 lines on several Bald Mountains, so add where each one goes.

  GEO_DIR=... python pipeline/spot_names.py        rewrites the names in GEO_DIR/spots/spots.json.gz (after spots.py, tops and trees)

The qualifier, first that fits:
  the named brook or river the line runs down to (its bottom within STREAM_M):        "Bald Mountain, east side, above Jail Branch"
  else a named trail at its top (within TRAIL_M):                                    "..., from the Long Trail"
  else the public land it is on:                                                     "..., Groton State Forest"
Lines that still share a name get " (2)", " (3)" when the app loads them (app/features/spots.py). Ids don't change, so saved notes
and share links keep working. About a minute for all of Vermont.
"""
from __future__ import annotations

import gzip
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.features import land  # noqa: E402

GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
FILE = GEO / "spots/spots.json.gz"
STREAM_M, TRAIL_M = 700, 300


def base(s: dict) -> str:
    """The name spots.py gave it, without a qualifier from an earlier run."""
    return s.get("name_base") or s["name"]


def stream_below(s: dict) -> str | None:
    lon, lat = s["line"][-1][:2]
    x, y = (float(v) for v in land.to_merc(lon, lat))
    m, p = STREAM_M / land.ground(lat), shapely.Point(x, y)
    near = [(p.distance(g), n) for _, _, n, _, g in land.features("stream", (x - m, y - m, x + m, y + m), ("river", "stream")) if n]
    near = [t for t in near if t[0] <= m]
    return min(near)[1] if near else None


def qualifier(s: dict, peak_name: str) -> str | None:
    w = stream_below(s)
    if w and w.lower() not in peak_name.lower():
        return f"above {w}"
    t = s.get("trail_top") or {}
    if t.get("name") and (t.get("distance_m") or 1e9) <= TRAIL_M and t["name"].lower() not in peak_name.lower():
        return f"from the {t['name']}" if not t["name"].lower().startswith("the ") else f"from {t['name']}"
    land_name = (s.get("land") or [{}])[0].get("name")
    if land_name and land_name.lower() not in peak_name.lower():
        return land_name
    return None


def main():
    t0 = time.time()
    data = json.loads(gzip.decompress(FILE.read_bytes()))
    spots = data["spots"]
    common = Counter(base(s) for s in spots)
    named = 0
    for s in spots:
        b = s["name_base"] = base(s)
        q = qualifier(s, s.get("peak") or b) if common[b] > 1 else None   # a name nobody else has needs nothing more
        s["name"] = f"{b}, {q}" if q else b
        named += bool(q)
    left = Counter(s["name"] for s in spots)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), 6))
    tmp.replace(FILE)
    print(f"{len(spots)} lines: {named} got a qualifier; names shared by more than one line: {sum(n for n in left.values() if n > 1)} "
          f"(was {sum(n for n in common.values() if n > 1)}); {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
