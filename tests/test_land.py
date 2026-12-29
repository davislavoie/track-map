"""Land feature on a small made-up map: raster sampling, owner lookup, nearest, vector tiles. No real data needed."""
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
import shapely
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import land as L

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

LAT, LON = 44.0, -72.5
X, Y = (round(float(v), -1) for v in L.to_merc(LON, LAT))   # centre of the map


@pytest.fixture
def world(tmp_path, monkeypatch):
    grid = tmp_path / "grid"; grid.mkdir()
    tf = rasterio.Affine(10, 0, X - 6000, 0, -10, Y + 6000)
    def write(name, a, nodata):
        with rasterio.open(grid / f"{name}.tif", "w", driver="GTiff", width=1200, height=1200, count=1, dtype=a.dtype, crs="EPSG:3857", transform=tf, nodata=nodata, tiled=True, blockxsize=512, blockysize=512) as d:
            d.write(a, 1); d.update_tags(vintage="test 2023")
    o = np.full((1200, 1200), .2, "f4"); o[:, 600:] = .9; o[:100] = -1   # east half open, top strip no data
    write("openness", o, -1)
    a = np.full((1200, 1200), 4, "u1"); a[:, :600] = 1
    write("access", a, 0)
    f = np.full((1200, 1200), 1, "u1"); f[600:] = 3
    write("forest_type", f, 0)
    db = sqlite3.connect(tmp_path / "land.sqlite")
    db.executescript("CREATE TABLE feat(id INTEGER PRIMARY KEY, layer TEXT, kind TEXT, name TEXT, attrs TEXT, wkb BLOB);"
                     "CREATE VIRTUAL TABLE box USING rtree(id, x0, x1, y0, y1, +layer TEXT); CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);")
    rows = [("land", "SF", "Test State Forest", shapely.box(X - 6000, Y - 6000, X, Y + 6000), {"cls": 1, "typ": 2, "fee": True, "access_note": "Public Access"}),
            ("land", "PCL", "Easement", shapely.box(X - 3000, Y - 3000, X, Y), {"cls": 3, "typ": 6, "fee": False, "access_note": "no public access"}),
            ("parking", "lot", "Shut lot", shapely.Point(X + 100, Y), {"quality": 1, "winter": "no"}),
            ("parking", "state", "Good lot", shapely.Point(X + 1000, Y), {"quality": 1, "winter": "yes"}),
            ("notice", "deer", "Deer wintering area", shapely.box(X, Y, X + 500, Y + 500), {"note": "Go around."}),
            ("trail", "path", "Ridge", shapely.LineString([(X, Y - 2000), (X + 2000, Y - 2000)]), {})]
    for i, (layer, kind, name, g, at) in enumerate(rows, 1):
        db.execute("INSERT INTO feat VALUES(?,?,?,?,?,?)", (i, layer, kind, name, json.dumps(at), shapely.to_wkb(g)))
        b = g.bounds
        db.execute("INSERT INTO box VALUES(?,?,?,?,?,?)", (i, b[0], b[2], b[1], b[3], layer))
    db.commit(); db.close()
    monkeypatch.setattr(L, "GRID", grid); monkeypatch.setattr(L, "DB", tmp_path / "land.sqlite")
    L._local.__dict__.clear(); L._tile.cache_clear(); L._mvt.cache_clear()


def at(dx, dy):
    lon, lat = L.to_lonlat(X + dx, Y + dy)
    return lat, lon


def test_points_and_missing_layers(world):
    p = [at(-500, 5), at(500, 5), at(0, 5990), at(99999, 0)]
    v = L.sample_points([a for a, _ in p], [b for _, b in p], ["openness", "canopy"])
    assert v["openness"][:2] == pytest.approx([.2, .9])
    assert np.isnan(v["openness"][2:]).all() and np.isnan(v["canopy"]).all()   # nodata, off the map, layer not built


def test_line_is_in_ground_metres(world):
    (a, b), (c, d) = at(-1000, 5), at(1000, 5)
    v = L.sample_line([[b, a], [d, c]], 20, ["openness"])
    assert v["distance"][-1] == pytest.approx(2000 * L.ground(LAT), rel=1e-3)
    assert v["openness"][0] == pytest.approx(.2) and v["openness"][-1] == pytest.approx(.9)


def test_polygon_summary(world):
    ring = [at(dx, dy)[::-1] for dx, dy in ((-1000, -1000), (1000, -1000), (1000, 1000), (-1000, 1000))]
    s = L.sample_polygon(ring, ["openness", "forest_type", "canopy"])
    assert s["openness"]["mean"] == pytest.approx(.55, abs=.01)
    assert s["forest_type"][1] == pytest.approx(.5, abs=.01) and s["forest_type"][3] == pytest.approx(.5, abs=.01)
    assert s["canopy"] is None


def test_owner_prefers_owned_land_and_never_promises_private_access(world):
    o = L.owner(*at(-1000, -1000))
    assert o["access"] == 1 and [u["name"] for u in o["units"]] == ["Test State Forest", "Easement"]
    o = L.owner(*at(1000, 0))
    assert o["access"] == 4 and not o["units"] and "ask the owner" in o["access_label"]


def test_nearest_parking_skips_lots_closed_in_winter(world):
    p = L.nearest_parking(*at(0, 0))[0]
    assert p["name"] == "Good lot" and p["distance_m"] == pytest.approx(1000 * L.ground(LAT), abs=1)
    assert L.nearest("parking", *at(0, 0))[0]["name"] == "Shut lot"
    assert L.nearest("cliff", *at(0, 0)) == []


def test_trail_joins_its_pieces_and_no_others(world):
    db = sqlite3.connect(L.DB)
    for i, (name, pts) in enumerate([("Ridge", [(2010, -2000), (3000, -2000)]), ("Ridge", [(5000, -2000), (5500, -2000)]), (None, [(1000, -1990), (1000, -1500)])], 100):
        g = shapely.LineString([(X + a, Y + b) for a, b in pts]); b = g.bounds
        db.execute("INSERT INTO feat VALUES(?,?,?,?,?,?)", (i, "trail", "path", name, "{}", shapely.to_wkb(g)))
        db.execute("INSERT INTO box VALUES(?,?,?,?,?,?)", (i, b[0], b[2], b[1], b[3], "trail"))
    db.commit(); db.close(); L._local.__dict__.clear()
    t = L.trail(*at(500, -1995))
    assert t["name"] == "Ridge" and t["length_m"] == pytest.approx(2990 * L.ground(LAT), rel=.005)   # over the 10 m gap, not the far one
    assert L.trail(*at(1000, -1700))["name"] is None
    assert L.trail(*at(1000, 3000)) is None
    s = L.trail(*at(500, -1995), shape=True)   # the hover glow: the same line, no profile
    assert s["name"] == "Ridge" and s["length_m"] == t["length_m"] and "profile" not in s and len(s["geometry"]["coordinates"]) == len(t["geometry"]["coordinates"])


def test_river_joins_its_pieces_and_prefers_the_river_to_a_brook(world, monkeypatch):
    from app.features import routes
    monkeypatch.setattr(routes.dem, "sample", lambda lon, lat: None)    # no terrain model here: no drop, no profile
    db = sqlite3.connect(L.DB)
    for i, (kind, name, pts) in enumerate([("river", "Mad River", [(0, 1000), (2000, 1000)]), ("river", "Mad River", [(2015, 1000), (4000, 1000)]),
                                           ("river", "Mad River", [(9000, 1000), (9500, 1000)]), ("stream", "Tiny Brook", [(1000, 1010), (1000, 1600)])], 200):
        g = shapely.LineString([(X + a, Y + b) for a, b in pts]); b = g.bounds
        db.execute("INSERT INTO feat VALUES(?,?,?,?,?,?)", (i, "stream", kind, name, "{}", shapely.to_wkb(g)))
        db.execute("INSERT INTO box VALUES(?,?,?,?,?,?)", (i, b[0], b[2], b[1], b[3], "stream"))
    db.commit(); db.close(); L._local.__dict__.clear()
    r = L.river(*at(1000, 1005))
    assert r["name"] == "Mad River" and r["kind"] == "river" and "drop_m" not in r
    assert r["length_m"] == pytest.approx(3985 * L.ground(LAT), rel=.005)          # over the 15 m gap, not to the far piece
    assert L.river(*at(1000, 1400))["name"] == "Tiny Brook" and L.river(*at(1000, 1400), streams=False) is None
    assert L.river(*at(1000, 3000)) is None


def test_a_winding_trail_in_pieces_is_one_smooth_line_to_write_along():
    wavy = lambda a, b: shapely.LineString([(x, 500 + 20 * np.sin(x / 15)) for x in range(a, b + 1, 5)])
    p = {"name": "Ridge", "layer": "trail"}
    out = list(L._to_write_along([(wavy(0, 1000), p), (wavy(1000, 2000), p), (wavy(0, 50), {**p, "name": None})]))
    assert len(out) == 1 and out[0][0].geom_type == "LineString" and len(out[0][0].coords) <= 3 and out[0][0].length == pytest.approx(2000, rel=.02)


def test_api(world):
    app = FastAPI(); app.include_router(L.router, prefix="/api")
    c = TestClient(app)
    d = c.get(f"/api/land/point?lat={at(200, 200)[0]}&lon={at(200, 200)[1]}").json()
    assert d["notices"][0]["kind"] == "deer" and d["forest"]["type"] == "Hardwood" and d["forest"]["openness"] == pytest.approx(.9)
    assert d["trail"]["name"] == "Ridge" and d["forest"]["canopy_pct"] is None
    assert c.get("/api/land/point?lat=10&lon=-72").status_code == 422
    assert c.get("/api/land/info").json()["rasters"]["openness"]["vintage"] == "test 2023"
    z = 12
    tx, ty = int((X + L.HALF) / (2 * L.HALF) * 2**z), int((L.HALF - Y) / (2 * L.HALF) * 2**z)
    r = c.get(f"/api/land/tiles/access/{z}/{tx}/{ty}.png")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    assert c.get(f"/api/land/tiles/access/{z}/0/0.png").status_code == 204
    assert c.get(f"/api/land/tiles/nope/{z}/0/0.png").status_code == 404
    assert c.get(f"/api/land/tiles/openness/{z}/{tx}/{ty}.png").status_code == 200


def decode(b):
    """Enough of a vector tile reader to check our writer."""
    from land_osm import fields, varints, zigzag
    layer = dict(fields(memoryview(b)))[3]
    parts = list(fields(layer))
    keys = [bytes(v).decode() for k, v in parts if k == 3]
    vals = [dict(fields(v)) for k, v in parts if k == 4]
    vals = [bytes(v[1]).decode() if 1 in v else v[4] for v in vals]
    out = []
    for f in (dict(fields(v)) for k, v in parts if k == 2):
        tags = varints(f[2]).tolist()
        cmd, i, cur, pts, ops = varints(f[4]).tolist(), 0, [0, 0], [], []
        while i < len(cmd):
            op, n = cmd[i] & 7, cmd[i] >> 3; i += 1; ops.append((op, n))
            if op != 7:
                for _ in range(n):
                    cur = [cur[j] + ((cmd[i + j] >> 1) ^ -(cmd[i + j] & 1)) for j in (0, 1)]; i += 2
                    pts.append(tuple(cur))
        out.append((f[3], {keys[a]: vals[v] for a, v in zip(tags[::2], tags[1::2])}, pts, ops))
    return out


def test_vector_tile_round_trip():
    poly = shapely.Polygon([(0, 0), (0, 100), (100, 100), (100, 0)], [[(20, 20), (40, 20), (40, 40), (20, 40)]])
    got = decode(L.encode_mvt("x", [(shapely.Point(5, 300), {"name": "Lot", "quality": 2, "none": None}), (shapely.LineString([(0, 0), (10, -5), (10, -5), (300, 4000)]), {"name": "Lot"}), (poly, {})]))
    assert got[0][:3] == (1, {"name": "Lot", "quality": 2}, [(5, 300)])
    assert got[1][0] == 2 and got[1][2] == [(0, 0), (10, -5), (300, 4000)]
    assert got[2][0] == 3 and len(got[2][2]) == 8 and [o for o, _ in got[2][3]] == [1, 2, 7] * 2
    area = lambda p: sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1]))
    assert area(got[2][2][:4]) > 0 > area(got[2][2][4:])   # outer ring positive, hole negative


def test_osm_reader_numbers():
    from land_osm import varints, zigzag
    assert varints(bytes([1, 0x96, 1, 0xFF, 0xFF, 0xFF, 0xFF, 0x0F])).tolist() == [1, 150, 2**32 - 1]
    assert zigzag(bytes([0, 1, 2, 3])).tolist() == [0, -1, 1, -2]


def test_winter_closures():
    from land_store import winter_closed
    assert winter_closed({"motor_vehicle:conditional": "no @ (Nov-Apr)"}) and winter_closed({"winter_service": "no"})
    assert not winter_closed({"highway": "tertiary"})


def test_openness_formula():
    from land_openness import from_lidar
    L_ = np.zeros((13, 3)); L_[3] = [5, 85, 10]; L_[1] = [10, 15, 70]   # bare hardwood, spruce-fir, sapling thicket
    hard, fir, thicket = from_lidar(L_)
    assert hard > .9 and fir < .2 and fir < thicket < .7
