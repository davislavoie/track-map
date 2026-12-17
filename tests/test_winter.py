"""Winter base map: toning, falling back between sources, caching. No network."""
import io

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.features import winter as w

N = w.SIZE
px = lambda *v: np.broadcast_to(np.array(v, "u1")[:, None, None], (4, N, N)).copy()
HARDWOOD, SPRUCE, SNOW, LAKE = px(140, 120, 110, 150), px(45, 60, 45, 140), px(235, 235, 240, 230), px(40, 50, 60, 12)
# two tiles at zoom 15: one well inside Vermont, one well inside New Hampshire
VT, NH = (15, 9758, 11853), (15, 9890, 11900)


@pytest.fixture
def quiet(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "CACHE", tmp_path)
    monkeypatch.setattr(w, "satellite", lambda box: np.full((3, N, N), 120, "u1"))
    monkeypatch.setattr(w, "relief", lambda box: (None, 1.0))
    monkeypatch.setattr(w, "even", lambda a, box: (a, True))    # brightness already even: tiles may be kept
    monkeypatch.setattr(w, "vermont", lambda box: HARDWOOD)
    monkeypatch.setattr(w, "new_hampshire", lambda box: SPRUCE)
    app = FastAPI(); app.include_router(w.router, prefix="/api")
    return TestClient(app)


def test_look():
    tone = lambda a, **k: w.snowy(a, **k)[0, 0]
    assert tone(HARDWOOD).min() > 170                       # leafless woods read as snow
    assert tone(SPRUCE).max() < 80                          # evergreens stay dark
    assert tone(SNOW).min() > 235
    lake = tone(LAKE)
    assert lake[2] > lake[0] + 20                           # water is blue...
    dark = tone(LAKE, flat=0.0); assert dark[2] - dark[0] < 15                     # ...but a dark slope is a shadow
    f = w.far(np.stack([np.full((4, 4), v, "u1") for v in (150, 150, 150)]), np.full((4, 4), .7))
    assert f[0, 0, 2] > f[0, 0, 0]                          # shade is blue


def shade(r):
    return np.asarray(Image.open(io.BytesIO(r.content))).mean()


def test_photos_by_state_and_cache(quiet, monkeypatch):
    assert w.touches(w.lonlat_box(w.tile_box(*VT)), w.VT_BOX) and not w.touches(w.lonlat_box(w.tile_box(*VT)), w.NH_BOX)
    a = quiet.get("/api/winter/%d/%d/%d.jpg" % VT)
    assert a.status_code == 200 and shade(a) > 170
    assert shade(quiet.get("/api/winter/%d/%d/%d.jpg" % NH)) < 100
    monkeypatch.setattr(w, "render", lambda *t: 1 / 0)      # from now on only the cache can answer
    assert quiet.get("/api/winter/%d/%d/%d.jpg" % VT).content == a.content


def test_a_failed_photo_is_not_kept(quiet, monkeypatch):
    def down(box):
        raise OSError("no answer")
    monkeypatch.setattr(w, "vermont", down)
    assert quiet.get("/api/winter/%d/%d/%d.jpg" % VT).status_code == 200      # the satellite picture instead
    assert not list(w.CACHE.rglob("*.jpg"))


def test_outside(quiet):
    assert quiet.get("/api/winter/10/0/0.jpg").status_code == 204
    assert quiet.get("/api/winter/30/0/0.jpg").status_code == 404
    assert quiet.get("/api/winter/10/5000/0.jpg").status_code == 404


def test_prune_drops_old_styles_first(tmp_path, monkeypatch):
    monkeypatch.setattr(w, "CACHE", tmp_path); monkeypatch.setattr(w, "CACHE_GB", 1500 / 1e9)
    for s in ("0", w.STYLE):
        p = tmp_path / str(s) / "13" / "1"; p.mkdir(parents=True); (p / "2.jpg").write_bytes(b"x" * 1000)
    w.prune()
    assert [p.parts[-4] for p in tmp_path.rglob("*.jpg")] == [w.STYLE]


def test_even_matches_the_satellite_and_is_kept(quiet, tmp_path, monkeypatch):
    import rasterio
    from rasterio.transform import from_bounds
    box = w.tile_box(*VT)
    (tmp_path / "grid").mkdir()
    with rasterio.open(tmp_path / "grid/winter_gain.tif", "w", driver="GTiff", crs="EPSG:3857", transform=from_bounds(*box, 8, 8), width=8, height=8, count=1, dtype="uint8", nodata=0) as d:
        d.write(np.full((1, 8, 8), 70, "u1"))
    monkeypatch.undo()                                          # the real evening-out this time
    monkeypatch.setattr(w, "CACHE", tmp_path); monkeypatch.setattr(w, "satellite", lambda box: np.full((3, N, N), 120, "u1"))
    monkeypatch.setattr(w, "relief", lambda box: (None, 1.0)); monkeypatch.setattr(w, "vermont", lambda box: HARDWOOD)
    monkeypatch.setattr(w, "GEO", tmp_path / "nothing")
    plain = shade(quiet.get("/api/winter/%d/%d/%d.jpg" % VT))
    assert not (tmp_path / w.STYLE).exists()                    # not evened out yet: not kept
    monkeypatch.setattr(w, "GEO", tmp_path)
    assert shade(quiet.get("/api/winter/%d/%d/%d.jpg" % VT)) == pytest.approx(plain * .7, abs=3)
    assert (tmp_path / w.STYLE / "15").exists()


def test_coarse_tiles_come_from_photo_tiles(quiet, tmp_path):
    z, x, y = 12, 1219, 1481
    far = shade(quiet.get(f"/api/winter/{z}/{x}/{y}.jpg"))            # nothing ready yet: the satellite, not kept
    assert not (tmp_path / w.STYLE / "12").exists()
    for i in (0, 1):
        for j in (0, 1):
            w.keep(tmp_path / w.STYLE / "13" / str(2 * x + i) / f"{2 * y + j}.jpg", w.jpeg(Image.new("RGB", (N, N), (30, 30, 30))))
    assert shade(quiet.get(f"/api/winter/{z}/{x}/{y}.jpg")) == pytest.approx(30, abs=2) != far
    assert (tmp_path / w.STYLE / "12").exists()
