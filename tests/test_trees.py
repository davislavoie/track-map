import json

import numpy as np
import rasterio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rasterio.transform import from_origin

from app.features import trees


def fake(tmp_path, monkeypatch):
    """A 2 x 2 plots.tif over (-73, 44) .. (-72.998, 44.002): plot 7 in the top-left cell, no trees elsewhere."""
    ids = np.array([[7, 0], [0, 0]], "i4")
    with rasterio.open(tmp_path / "plots.tif", "w", driver="GTiff", width=2, height=2, count=1, dtype="int32", crs="EPSG:4326",
                       transform=from_origin(-73, 44.002, .001, .001)) as o:
        o.write(ids, 1)
    (tmp_path / "plots.json").write_text(json.dumps({
        "names": {"318": "sugar maple", "97": "red spruce"},
        "groups": {"maple": [318], "conifer": [97]},
        "plots": {"7": {"ba": 80, "share": {"318": .6, "97": .37, "999": .03}}}}))
    monkeypatch.setattr(trees, "TREES", tmp_path)
    monkeypatch.setattr(trees, "PLOTS", tmp_path / "plots.tif")
    trees._plots.cache_clear()


def test_point_mix(tmp_path, monkeypatch):
    fake(tmp_path, monkeypatch)
    m = trees.point_mix(44.0015, -72.9995)
    assert m == {"top": [["sugar maple", .6, "maple"], ["red spruce", .37, "conifer"]], "groups": {"maple": .6, "conifer": .37}, "main": "maple"}
    assert trees.point_mix(44.0005, -72.9985) is None   # cell without trees
    assert trees.point_mix(45, -72) is None             # off the raster


def test_point_endpoint(tmp_path, monkeypatch):
    fake(tmp_path, monkeypatch)
    app = FastAPI()
    app.include_router(trees.router, prefix="/api")
    c = TestClient(app)
    assert c.get("/api/trees/point", params={"lat": 44.0015, "lon": -72.9995}).json()["main"] == "maple"
    assert c.get("/api/trees/point", params={"lat": 45, "lon": -72}).status_code == 404
