import io

import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.features import traces


def png(rgba):
    buf = io.BytesIO()
    Image.fromarray(np.array(rgba, "u1"), "RGBA").save(buf, "PNG")
    return buf.getvalue()


def test_recolor_keeps_clear_pixels_clear_and_paints_lines_one_colour():
    src = np.zeros((2, 2, 4), "u1")
    src[0, 0] = (10, 200, 30, 255)      # a line, in the source's direction colour
    src[1, 1] = (200, 10, 30, 64)       # a faint line
    out = np.asarray(Image.open(io.BytesIO(traces.recolor(png(src)))).convert("RGBA"))
    assert out[0, 1, 3] == 0 and out[1, 0, 3] == 0
    assert tuple(out[0, 0, :3]) == traces.COLOR and tuple(out[1, 1, :3]) == traces.COLOR
    assert out[0, 0, 3] > out[1, 1, 3] > 64          # stronger where more traces overlap, faint ones lifted
    assert traces.recolor(png(np.zeros((2, 2, 4), "u1"))) == b""


def test_tiles(monkeypatch):
    asked = []
    monkeypatch.setattr(traces.fetch, "get", lambda url, ttl, timeout: asked.append(url) or png(np.full((2, 2, 4), 255, "u1")))
    app = FastAPI(); app.include_router(traces.router, prefix="/api")
    c = TestClient(app)
    assert c.get("/api/traces/14/4800/6000.png").status_code == 204 and not asked      # outside the region: OSM never asked
    r = c.get("/api/traces/14/4865/5895.png")                                         # Mount Mansfield
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and asked == ["https://gps.tile.openstreetmap.org/lines/14/4865/5895.png"]
    assert c.get("/api/traces/19/0/0.png").status_code == 404
