"""Writes GEO_DIR/grid/grid.json: the 10 m EPSG:3857 grid that every grid/*.tif shares (instant; others wait for it)."""
import json
import math
import os
import sys
from pathlib import Path

from pyproj import Transformer

GEO = Path(os.getenv("GEO_DIR", Path.home() / ".cache/track-map-data"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.area import REGION  # noqa: E402
RES = 10


def spec(region=REGION, res=RES):
    t = Transformer.from_crs(4326, 3857, always_xy=True)
    (w, s), (e, n) = t.transform(*region[:2]), t.transform(*region[2:])
    w, s = (math.floor(v / res) * res for v in (w, s))
    e, n = (math.ceil(v / res) * res for v in (e, n))
    return {"crs": "EPSG:3857", "transform": [res, 0, w, 0, -res, n],   # a, b, c, d, e, f (affine order)
            "width": (e - w) // res, "height": (n - s) // res, "bounds": [w, s, e, n]}


if __name__ == "__main__":
    out = GEO / "grid" / "grid.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(spec()))
    tmp.replace(out)
    print(out, out.read_text())
