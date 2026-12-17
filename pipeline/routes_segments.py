"""Download BRouter's routing data (OpenStreetMap, 5 x 5 degree files, rebuilt about weekly) for the Plan tab.

  python pipeline/routes_segments.py      into GEO_DIR/routes/segments4, about 150 MB; only fetches what changed
Then restart the brouter container so that it opens the new files.
Data (c) OpenStreetMap contributors, ODbL, prepared by https://brouter.de
"""
import os
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path

import requests

URL = "https://brouter.de/brouter/segments4/"
TILES = ["W75_N40", "W75_N45"]   # 75-70 W, 40-50 N: New England, the Adirondacks and southern Quebec
OUT = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data")) / "routes" / "segments4"
HEADERS = {"User-Agent": "track-map/1.0 (self-hosted map)"}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for t in TILES:
        f, part = OUT / f"{t}.rd5", OUT / f"{t}.part"
        since = {"If-Modified-Since": formatdate(f.stat().st_mtime, usegmt=True)} if f.exists() else {}
        with requests.get(f"{URL}{t}.rd5", headers={**HEADERS, **since}, stream=True, timeout=60) as r:
            if r.status_code == 304:
                print(t, "is up to date")
                continue
            r.raise_for_status()
            with part.open("wb") as o:
                for chunk in r.iter_content(1 << 20):
                    o.write(chunk)
            size = part.stat().st_size
            if size != int(r.headers.get("Content-Length", size)) or size < 1_000_000:
                part.unlink()
                raise SystemExit(f"{t}: incomplete download, kept the old file")
            part.replace(f)
            if "Last-Modified" in r.headers:
                stamp = parsedate_to_datetime(r.headers["Last-Modified"]).timestamp()
                os.utime(f, (stamp, stamp))
        print(t, f"{size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
