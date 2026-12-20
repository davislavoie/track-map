"""Winter backcountry heat from OpenStreetMap's public GPS traces -> GEO_DIR/grid/winter_traces.tif.

OpenStreetMap's GPS tiles mix every season and sport. Traces uploaded as "trackable" or "identifiable" come with times through the
API (api/0.6/trackpoints), so here we keep only December to April, away from plowed roads and outside ski areas: mostly backcountry
skiing, skinning and snowshoeing. Each 20 m cell counts how many different traces passed, not points, so one slow track can't
outweigh ten people. Private traces have no times and are left out.

  python winter_traces.py            download (cached, resumable) then build        python winter_traces.py build    only build

Polite to OpenStreetMap's volunteer server: one request every 2 s, a generic User-Agent, every page kept on disk so nothing is fetched
twice. Data © OpenStreetMap contributors (ODbL).
"""
import gzip
import json
import math
import os
import re
import sys
import time
from pathlib import Path

import numpy as np
import requests

GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
RAW = GEO / "traces" / "raw"
OUT = GEO / "grid" / "winter_traces.tif"
URL = "https://api.openstreetmap.org/api/0.6/trackpoints?bbox={w},{s},{e},{n}&page={p}"
UA = {"User-Agent": "track-map/1.0 (self-hosted map; winter GPS trace heatmap)"}
BOX = (-73.45, 42.72, -71.45, 45.02)   # Vermont
STEP = 0.1                             # small boxes: the server hands out points trace by trace, and in a big box the road traces
                                       # (car apps upload a lot) can use up the page limit before the mountain ones come
MAX_PAGES = 40                         # 200,000 points per box: the busy valleys go on for ever, the mountains don't
MONTHS = {12, 1, 2, 3, 4}
CELL = 20                              # metres (EPSG:3857 units on the shared grid, 2 x 2 of its 10 m cells)
ROAD_M, R = 120, 6378137.0


def boxes():
    """Boxes with backcountry in them: at least 15% of a 10 x 10 sample more than 400 m from a plowed road."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from app.features import land
    w, s, e, n = BOX
    for i in range(math.ceil((e - w) / STEP)):
        for j in range(math.ceil((n - s) / STEP)):
            b = round(w + i * STEP, 3), round(s + j * STEP, 3), round(min(e, w + (i + 1) * STEP), 3), round(min(n, s + (j + 1) * STEP), 3)
            la, lo = np.meshgrid(np.linspace(b[1], b[3], 10), np.linspace(b[0], b[2], 10))
            d = land.sample_points(la.ravel(), lo.ravel(), ["road_distance"])["road_distance"]
            if np.mean(np.nan_to_num(d, nan=0) > 400) >= .15:
                yield b


def download():
    RAW.mkdir(parents=True, exist_ok=True)
    for b in boxes():
        for p in range(MAX_PAGES):
            f = RAW / f"{b[0]}_{b[1]}_{p}.gpx.gz"
            if f.exists():
                if f.stat().st_size < 200:   # an empty page: the box is done
                    break
                continue
            for attempt in range(4):
                try:
                    r = requests.get(URL.format(w=b[0], s=b[1], e=b[2], n=b[3], p=p), headers=UA, timeout=60)
                    if r.status_code == 429 or r.status_code >= 500:
                        raise requests.HTTPError(r.status_code)
                    r.raise_for_status()
                    break
                except requests.RequestException as ex:
                    print("retry", b, p, ex, flush=True)
                    time.sleep(30 * (attempt + 1))
            else:
                sys.exit(f"giving up at {b} page {p}")
            n = r.content.count(b"<trkpt")
            f.write_bytes(gzip.compress(r.content if n else b""))
            print(time.strftime("%H:%M:%S"), b, "page", p, n, "points", flush=True)
            time.sleep(2)
            if n < 5000:
                break


TRK = re.compile(rb"<trk>(.*?)</trk>", re.S)
PT = re.compile(rb'<trkpt lat="([-\d.]+)" lon="([-\d.]+)">\s*<time>(\d{4})-(\d\d)')


def tracks():
    """(lat array, lon array) per winter trace segment found in the pages."""
    for f in sorted(RAW.glob("*.gpx.gz")):
        for t in TRK.findall(gzip.decompress(f.read_bytes())):
            pts = [(float(a), float(o)) for a, o, _, m in PT.findall(t) if int(m) in MONTHS]
            if len(pts) >= 20:
                a = np.array(pts)
                yield a[:, 0], a[:, 1]


def build():
    import rasterio
    from rasterio.transform import Affine
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from app.features import land
    g = json.loads((GEO / "grid" / "grid.json").read_text())
    w0, s0, e0, n0 = g["bounds"]
    W, H = round((e0 - w0) / CELL), round((n0 - s0) / CELL)
    count = np.zeros((H, W), "u2")
    kept = 0
    for lat, lon in tracks():
        x = np.radians(lon) * R
        y = np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)) * R
        c, r = ((x - w0) // CELL).astype(int), ((n0 - y) // CELL).astype(int)
        ok = (c >= 0) & (c < W) & (r >= 0) & (r < H)
        if not ok.any():
            continue
        v = land.sample_points(lat[ok], lon[ok], ["road_distance", "land_flags"])
        far = np.nan_to_num(v["road_distance"], nan=0) > ROAD_M
        resort = (np.nan_to_num(v["land_flags"], nan=0).astype(int) & 1) > 0
        keep = far & ~resort
        if keep.sum() < 10:
            continue
        cells = np.unique(r[ok][keep] * W + c[ok][keep])          # each trace counts once per cell
        np.add.at(count.reshape(-1), cells, 1)
        kept += 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp.tif")
    with rasterio.open(tmp, "w", driver="GTiff", width=W, height=H, count=1, dtype="uint16", crs="EPSG:3857", nodata=0,
                       transform=Affine(CELL, 0, w0, 0, -CELL, n0), tiled=True, blockxsize=512, blockysize=512, compress="zstd") as d:
        d.write(count, 1)
        d.update_tags(source="OpenStreetMap public GPS traces (ODbL), Dec-Apr, off plowed roads, outside ski areas",
                      traces=str(kept), built=time.strftime("%Y-%m-%d"))
    # no overviews: GDAL can only average them, which washes thin lines out; the map shows this from zoom 10, where reads stay small
    tmp.replace(OUT)
    print("winter traces:", kept, "segments; cells with a trace:", int((count > 0).sum()), "max", int(count.max()))


if __name__ == "__main__":
    if sys.argv[1:] != ["build"]:
        download()
    build()
