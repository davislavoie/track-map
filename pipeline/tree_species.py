#!/usr/bin/env python3
"""Which trees grow on each ski line, from the US Forest Service's TreeMap 2022 -> GEO_DIR/trees/ and "trees" on every spot.

  python -m pipeline.tree_species build     clip TreeMap to REGION, sum each plot's live basal area by species (needs src/treemap/RDS-2025-0032.zip)
  python -m pipeline.tree_species classes   main tree group of every 30 m cell -> trees/groups.tif, the map overlay (build runs it too)
  python -m pipeline.tree_species spots     add "trees" to spots/spots.json.gz (run after pipeline/spots.py, or again after build)

TreeMap gives every forested 30 m cell the forest inventory (FIA) plot that matches it best, and the plot's tree list says which species
it holds. So it is right in general, not tree by tree: a line's mix is the average over all its cells. Basal area (trunk cross-section per
acre) weights big trees more than saplings, which is what you ski between.
Riley et al., TreeMap 2022 CONUS, Forest Service Research Data Archive RDS-2025-0032 (public domain, US federal data).
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import os
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

import numpy as np
import rasterio
import rasterio.enums
from pyproj import Transformer
from rasterio.windows import from_bounds

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.land_common import REGION  # noqa: E402

GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
ZIP = GEO / "src/treemap/RDS-2025-0032.zip"
OUT = GEO / "trees"
# FIA species codes: the ones that matter for skiing here
NAMES = {318: "sugar maple", 316: "red maple", 371: "yellow birch", 375: "paper birch", 379: "gray birch", 372: "black birch", 531: "American beech",
         97: "red spruce", 94: "white spruce", 95: "black spruce", 12: "balsam fir", 261: "eastern hemlock", 129: "eastern white pine",
         241: "northern white-cedar", 833: "northern red oak", 541: "white ash", 746: "quaking aspen", 743: "bigtooth aspen", 762: "black cherry",
         315: "striped maple", 319: "mountain maple", 701: "eastern hophornbeam", 391: "American hornbeam"}
GROUPS = {"maple": (318, 316), "birch": (371, 375, 379, 372), "beech": (531,), "conifer": (97, 94, 95, 12, 261, 129, 241, 105, 125)}


def member(z: zipfile.ZipFile, end: str) -> str:
    return next(n for n in z.namelist() if n.lower().endswith(end.lower()))


def build():
    """Clip the plot-ID raster to REGION and boil the tree table down to {plot: {species: share of live basal area}}."""
    OUT.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ZIP) as z:
        tif = member(z, "TreeMap2022_CONUS.tif")
        if not (OUT / "src.tif").exists():
            with z.open(tif) as f, open(OUT / "src.tif.part", "wb") as g:
                while chunk := f.read(1 << 24):
                    g.write(chunk)
            (OUT / "src.tif.part").rename(OUT / "src.tif")
        with rasterio.open(OUT / "src.tif") as ds:
            to = Transformer.from_crs("EPSG:4326", ds.crs, always_xy=True)
            xs, ys = to.transform([REGION[0], REGION[2], REGION[0], REGION[2]], [REGION[1], REGION[1], REGION[3], REGION[3]])
            w = from_bounds(min(xs), min(ys), max(xs), max(ys), ds.transform).round_offsets().round_lengths()
            ids = ds.read(1, window=w)
            prof = {**ds.profile, "height": ids.shape[0], "width": ids.shape[1], "transform": ds.window_transform(w), "compress": "deflate", "tiled": True, "blockxsize": 256, "blockysize": 256}
            nodata = ds.nodata
        with rasterio.open(OUT / "plots.tif", "w", **prof) as o:
            o.write(ids, 1)
        (OUT / "src.tif").unlink()   # 2+ GB for the whole country; the clip is all we need
        wanted = {int(v) for v in np.unique(ids) if v != nodata and v > 0}
        print(f"{ids.shape[1]} x {ids.shape[0]} cells, {len(wanted)} plots in the region", flush=True)

        with z.open(member(z, "_Tree_Table.csv")) as f:
            rows = csv.reader(io.TextIOWrapper(f, newline=""))
            head = [h.strip().upper() for h in next(rows)]
            col = lambda *names: next(head.index(n) for n in names if n in head)
            i_id, i_sp, i_dia, i_tpa, i_st = col("TM_ID", "TMID"), col("SPCD"), col("DIA"), col("TPA_UNADJ", "TPA"), col("STATUSCD")
            ba = defaultdict(lambda: defaultdict(float))
            for r in rows:
                try:
                    tm = int(float(r[i_id]))
                    if tm not in wanted or r[i_st].strip() != "1":   # live trees only
                        continue
                    dia, tpa = float(r[i_dia]), float(r[i_tpa])
                except (ValueError, IndexError):
                    continue
                ba[tm][int(float(r[i_sp]))] += 0.005454154 * dia * dia * tpa   # square feet per acre
    plots = {}
    for tm, sp in ba.items():
        total = sum(sp.values())
        if total > 0:
            plots[tm] = {"ba": round(total, 1), "share": {k: round(v / total, 3) for k, v in sorted(sp.items(), key=lambda kv: -kv[1]) if v / total >= .02}}
    (OUT / "plots.json").write_text(json.dumps({"names": NAMES, "groups": GROUPS, "plots": plots}, separators=(",", ":")))
    print(f"{len(plots)} plots with live trees -> {OUT / 'plots.json'}")
    classes()


CLASSES = ("maple", "birch", "beech", "conifer", "mixed")   # groups.tif value = index + 1, 0 = no trees


def main_group(p) -> int:
    """The group with most of the plot's basal area; "mixed" (5) when none has a third, or conifers share it closely with hardwoods."""
    g = {k: sum(p["share"].get(str(c), p["share"].get(c, 0)) for c in codes) for k, codes in GROUPS.items()}
    k, v = max(g.items(), key=lambda kv: kv[1])
    return CLASSES.index(k) + 1 if v >= 1 / 3 else 5


def classes():
    d = json.loads((OUT / "plots.json").read_text())
    with rasterio.open(OUT / "plots.tif") as ds:
        ids, prof = ds.read(1), ds.profile
    lut = np.zeros(int(ids.max()) + 1, "u1")
    for k, p in d["plots"].items():
        if int(k) < len(lut):
            lut[int(k)] = main_group(p)
    out = lut[np.clip(ids, 0, len(lut) - 1)] * (ids > 0)
    with rasterio.open(OUT / "groups.tif", "w", **{**prof, "dtype": "uint8", "nodata": 0}) as o:
        o.write(out.astype("u1"), 1)
        o.build_overviews([2, 4, 8, 16], rasterio.enums.Resampling.mode)
    print("groups:", {c: int((out == i + 1).sum()) for i, c in enumerate(CLASSES)})


def mixer():
    """f(line) -> {"top": [[name, share], ...], "groups": {group: share}, "cells": n} for a [[lon, lat], ...] line, or None off the map."""
    d = json.loads((OUT / "plots.json").read_text())
    plots = {int(k): v for k, v in d["plots"].items()}
    ds = rasterio.open(OUT / "plots.tif")
    ids = ds.read(1)
    to = Transformer.from_crs("EPSG:4326", ds.crs, always_xy=True)

    def mix(line):
        lon, lat = np.asarray(line, float).T[:2]
        x, y = to.transform(lon, lat)
        rows, cols = rasterio.transform.rowcol(ds.transform, x, y)
        acc, n = defaultdict(float), 0
        for r, c in zip(rows, cols):
            if 0 <= r < ids.shape[0] and 0 <= c < ids.shape[1] and (p := plots.get(int(ids[r, c]))):
                n += 1
                for sp, share in p["share"].items():
                    acc[int(sp)] += share
        if not n:
            return None
        share = {sp: v / n for sp, v in acc.items()}
        top = [[NAMES.get(sp, f"species {sp}"), round(v, 2)] for sp, v in sorted(share.items(), key=lambda kv: -kv[1])[:5] if v >= .05]
        return {"top": top, "groups": {g: round(sum(share.get(sp, 0) for sp in codes), 2) for g, codes in GROUPS.items()}, "cells": n}
    return mix


def add_to_spots():
    f = GEO / "spots/spots.json.gz"
    d = json.loads(gzip.decompress(f.read_bytes()))
    mix, n = mixer(), 0
    for s in d["spots"]:
        s["trees"] = mix(s["line"])
        n += s["trees"] is not None
    tmp = f.with_suffix(".part")
    tmp.write_bytes(gzip.compress(json.dumps(d, separators=(",", ":")).encode()))
    tmp.replace(f)
    print(f"{n} of {len(d['spots'])} spots got their tree mix")


if __name__ == "__main__":
    {"build": build, "classes": classes, "spots": add_to_spots}[sys.argv[1]]()
