#!/usr/bin/env python3
"""Towns and villages for place search -> GEO_DIR/land/towns.json

  python pipeline/towns.py      ~1 minute; reads the OpenStreetMap extracts pipeline/land_osm.py downloaded (land/osm/*.osm.pbf)

OSM place nodes (city, town, village, hamlet) inside the map's region, with population when tagged.
"""
import json
import multiprocessing
from concurrent.futures import ProcessPoolExecutor

import land_osm
from land_common import LAND

KINDS = {"city": "City", "town": "Town", "village": "Village", "hamlet": "Hamlet"}


def want(t):
    return t.get("place") in KINDS and bool(t.get("name"))


def main():
    land_osm.want_node = want   # read_nodes keeps the points this says yes to
    jobs = [j for s in land_osm.STATES for j in land_osm.blobs(LAND / "osm" / f"{s}.osm.pbf")]
    with ProcessPoolExecutor(6) as ex:
        pts = {p[0]: p for r in ex.map(land_osm.read_nodes, jobs, chunksize=8) for p in r[3]}
    W, S, E, N = land_osm.REGION
    out = []
    for i, t, x, y in pts.values():
        if not (W <= x <= E and S <= y <= N):
            continue
        try:
            pop = int(str(t.get("population", "")).replace(",", ""))
        except ValueError:
            pop = None
        out.append({"osm": i, "name": t["name"], "place": t["place"], "label": KINDS[t["place"]], "state": t.get("is_in:state_code") or t.get("addr:state"),
                    "lat": round(y, 6), "lon": round(x, 6), "pop": pop})
    out.sort(key=lambda r: r["name"])
    (LAND / "towns.json").write_text(json.dumps({"source": "© OpenStreetMap contributors (ODbL)", "towns": out}))
    print(len(out), "towns ->", LAND / "towns.json")


if __name__ == "__main__":
    multiprocessing.set_start_method("fork")   # workers see the patched want_node
    main()
