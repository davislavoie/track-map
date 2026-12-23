"""Speed work: compression and 304s, versioned static files, answers made once per change, the photo cache and its privacy,
and the faster tile code giving the same pictures."""
import gzip
import io
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient
from PIL import Image

from app import data, delivery, pictures
from app.features import terrain as T


# ------------------------------------------------------------ compression and 304
@pytest.fixture
def plain():
    app = FastAPI()
    big = {"x": list(range(3000))}

    @app.get("/big")
    def _big():
        return JSONResponse(big)

    @app.get("/small")
    def _small():
        return {"a": 1}

    @app.get("/picture")
    def _picture():
        return Response(b"\x89PNG" + bytes(5000), media_type="image/png", headers={"Cache-Control": "max-age=60"})

    @app.post("/big")
    def _post():
        return JSONResponse(big)

    app.add_middleware(delivery.Deliver)
    return TestClient(app)


def test_json_is_gzipped_once_and_revalidated(plain):
    r = plain.get("/big", headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and r.headers["cache-control"] == "no-cache" and "Accept-Encoding" in r.headers["vary"]
    assert r.json()["x"][-1] == 2999
    tag = r.headers["etag"]
    again = plain.get("/big", headers={"Accept-Encoding": "gzip", "If-None-Match": tag})
    assert again.status_code == 304 and again.content == b""
    assert plain.get("/big", headers={"If-None-Match": 'W/"nope"'}).status_code == 200
    unzipped = plain.get("/big", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in unzipped.headers and unzipped.headers["etag"] == tag     # same content, same tag


def test_small_pictures_and_posts(plain):
    assert "content-encoding" not in plain.get("/small", headers={"Accept-Encoding": "gzip"}).headers
    p = plain.get("/picture", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in p.headers and p.headers["cache-control"] == "max-age=60"
    assert plain.get("/picture", headers={"If-None-Match": p.headers["etag"]}).status_code == 304
    post = plain.post("/big", headers={"Accept-Encoding": "gzip"})
    assert post.headers["content-encoding"] == "gzip" and "etag" not in post.headers


def test_zipped_cache_stays_under_its_limit():
    z = delivery.Zipped(limit=40_000)
    for i in range(50):
        body = np.random.default_rng(i).integers(0, 255, 5000, dtype=np.uint8).tobytes()
        assert gzip.decompress(z.make(str(i), body)) == body
    assert z.size <= 40_000 and z.look("49") is not None and z.look("0") is None


# ------------------------------------------------------------ static files
@pytest.fixture
def site(tmp_path):
    (tmp_path / "features").mkdir()
    (tmp_path / "vendor").mkdir()
    (tmp_path / "index.html").write_text('<html><head><link rel="stylesheet" href="style.css">\n</head><body><script type="module" src="app.js"></script></body></html>')
    (tmp_path / "style.css").write_text("body{}")
    (tmp_path / "app.js").write_text("import * as m from './vendor/lib.mjs';\nimport { b } from './b.js';\nimport('./features/x.js');\n")
    (tmp_path / "b.js").write_text("export const b = 1;\n")
    (tmp_path / "vendor/lib.mjs").write_text("export default 1;")
    (tmp_path / "features/x.js").write_text("import { t } from './_text.js';\nexport function init() {}\n")
    (tmp_path / "features/_text.js").write_text("export const t = 1;\n")
    (tmp_path / "features/x.css").write_text(".x{}")
    (tmp_path / "icon.png").write_bytes(b"\x89PNG")
    s = delivery.Static(tmp_path, data=("api/start",))
    app = FastAPI()
    app.get("/")(lambda: Response(s.page(), media_type="text/html"))
    app.mount("/", s)
    return tmp_path, s, TestClient(app)


def test_page_names_every_script_with_its_version(site):
    root, s, c = site
    page = c.get("/").text
    v = {n: s.url(n) for n in ("app.js", "b.js", "vendor/lib.mjs", "features/x.js", "features/_text.js", "style.css")}
    assert '<script type="importmap">' in page and page.index("importmap") < page.index("modulepreload")
    assert f'src="{v["app.js"]}"' in page and f'href="{v["style.css"]}"' in page
    for n in ("app.js", "b.js", "vendor/lib.mjs"):           # what the page needs at once
        assert f'<link rel="modulepreload" href="{v[n]}">' in page
    for n in ("features/x.js", "features/_text.js"):          # the features, after them
        assert f'<link rel="modulepreload" href="{v[n]}" fetchpriority="low">' in page
    assert '<link rel="preload" as="fetch" href="api/start" crossorigin>' in page
    assert f'"./features/x.js":"./{v["features/x.js"]}"' in page and '<link rel="preload" as="style" href="features/x.css">' in page
    (root / "b.js").write_text("export const b = 2;\n")       # an edit gives a new version at once
    time.sleep(.01)
    assert s.url("b.js") != v["b.js"] and s.url("b.js") in c.get("/").text


def test_versioned_files_are_kept_for_good_and_others_checked(site):
    _, s, c = site
    good = c.get("/" + s.url("app.js"))
    assert good.headers["cache-control"] == delivery.FOREVER and "import" in good.text
    assert c.get("/app.js?v=old").headers["cache-control"] == "no-cache"
    plain = c.get("/app.js")
    assert plain.headers["cache-control"] == "no-cache"
    assert c.get("/app.js", headers={"If-None-Match": plain.headers["etag"]}).status_code == 304
    assert c.get("/vendor/lib.mjs?v=6.22.0").headers["cache-control"] == delivery.FOREVER     # maplibre's worker
    assert c.get("/icon.png").headers["cache-control"].startswith("public, max-age=")
    assert c.get("/../index.html").status_code == 404 or "importmap" not in c.get("/../index.html").text


# ------------------------------------------------------------ answers made once per change
def test_activity_list_is_remade_only_when_something_changed(monkeypatch):
    from app import mine as main
    entry = {"id": "a", "name": "Walk", "start": 1, "bbox": [1.123456789, 2.0, 3.0, 4.0], "stats": {"distance": 1234.56789, "gain": None}}
    store = SimpleNamespace(lock=threading.Lock(), updated=1.0, index=[entry], tracks={"type": "FeatureCollection", "features": []})
    pics = SimpleNamespace(by_activity={})
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "photos", pics)
    monkeypatch.setattr(main, "_made", (None, None, b""))
    first = main.overview()
    assert b'"bbox":[1.12346,' in first and b'"distance":1234.568' in first and b'"photos":0' in first
    assert main.overview() is first
    pics.by_activity = {"a": [{"id": "p"}]}                   # new photos
    second = main.overview()
    assert b'"photos":1' in second
    store.updated = 2.0                                       # new activities
    assert main.overview() is not second


def test_store_keeps_its_time_when_nothing_changed(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "CACHE_DIR", tmp_path)
    act = {"v": data.CACHE_VERSION, "id": "a", "start": 1_700_000_000, "device": None, "gps_name": "walk", "title": None, "bbox": [0, 0, 1, 1],
           "computed": {"distance": 1000, "elapsed": 600, "moving": 600, "gain": 0, "loss": 0, "avg_hr": None, "max_hr": None, "max_speed": None,
                        "min_ele": None, "max_ele": None}, "overview": [[0, 0], [1, 1]], "detail": {"t": [0, 600]}, "points": 2}
    ids = ["a"]
    monkeypatch.setattr(data, "influx", lambda q: [{"columns": ["key", "value"], "values": [["ActivityID", i] for i in ids]}])
    monkeypatch.setattr(data, "fetch_summaries", lambda: {})
    monkeypatch.setattr(data, "build_activity", lambda aid: {**act, "id": aid, "start": act["start"] + 3600 * len(aid) * (aid != "a")})
    s = data.Store()
    s.refresh()
    first = s.updated
    time.sleep(.01)
    s.refresh()
    assert s.updated == first and s.checked > first
    ids.append("b")
    s.refresh()
    assert s.updated > first and len(s.index) == 2


# ------------------------------------------------------------ photos
@pytest.fixture
def photo_app(monkeypatch, tmp_path):
    from app import mine as main
    calls = []
    monkeypatch.setattr(main, "pictures", delivery.PhotoCache(tmp_path))
    monkeypatch.setattr(main, "photo_key", lambda: "k")
    monkeypatch.setattr(main.photos, "allowed", {"mine"})
    monkeypatch.setattr(main.photos, "image", lambda pid, size: calls.append(pid) or (b"RIFF-" + pid.encode(), "image/webp"))
    return main, calls, tmp_path


def test_photos_are_cached_but_still_checked(photo_app, monkeypatch):
    main, calls, folder = photo_app
    assert main.photo("mine", "thumbnail").body == b"RIFF-mine" and main.photo("mine", "thumbnail").body == b"RIFF-mine"
    assert calls == ["mine"] and (folder / "mine.thumbnail.webp").exists()
    (folder / "other.thumbnail.webp").write_bytes(b"secret")    # a copy that is no longer allowed: never served
    with pytest.raises(main.HTTPException):
        main.photo("other", "thumbnail")
    monkeypatch.setattr(main.photos, "allowed", set())          # taken off the activity
    with pytest.raises(main.HTTPException):
        main.photo("mine", "thumbnail")
    monkeypatch.setattr(main.photos, "allowed", {"mine"})
    monkeypatch.setattr(main, "photo_key", lambda: None)         # Immich switched off
    with pytest.raises(main.HTTPException):
        main.photo("mine", "thumbnail")


def test_photo_cache_forgets_what_is_not_allowed_old_or_too_much(tmp_path):
    c = delivery.PhotoCache(tmp_path, limit=25)
    for pid in ("a", "b", "c", "gone"):
        c.put(pid, "thumbnail", b"x" * 10, "image/jpeg")
        time.sleep(.01)
    c.keep({"a", "b", "c"})
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.thumbnail.jpg", "c.thumbnail.jpg"]   # 'gone' not allowed, then the oldest
    assert c.get("c", "thumbnail") == (b"x" * 10, "image/jpeg") and c.get("gone", "thumbnail") is None
    c.age = -1
    assert c.get("c", "thumbnail") is None


# ------------------------------------------------------------ pictures
def test_indexed_png_is_exact():
    table = np.array([[0, 0, 0, 0], [10, 20, 30, 165], [200, 100, 0, 255]])
    idx = np.random.default_rng(1).integers(0, 3, (64, 64)).astype("u1")
    got = np.asarray(Image.open(io.BytesIO(pictures.indexed(idx, table))).convert("RGBA"))
    assert np.array_equal(got, table[idx])


def test_averaged_classes_match_the_float_version():
    cls = np.random.default_rng(2).integers(0, 7, (1024, 1024)).astype("u1")
    cls[:400, :400] = 0
    t = T.SLOPE_LUT.astype("float32")
    rgba = t[cls]
    a = rgba[..., 3:].reshape(256, 4, 256, 4, 1)
    c = (rgba[..., :3].reshape(256, 4, 256, 4, 3) * a).sum((1, 3))
    a = a.sum((1, 3))
    want = np.round(np.concatenate([c / np.maximum(a, 1), a / 16], -1))
    got = T._average(cls, T.SLOPE_LUT, 4).astype(float)
    assert np.abs(got - want).max() <= 1 and got[:100, :100, 3].max() == 0


def test_slope_classes_at_the_edges():
    assert T.slope_class(np.array([19.99, 20.0, 44.99, 45.0, np.nan, -9999])).tolist() == [0, 1, 5, 6, 0, 0]


@pytest.mark.skipif(not T._path("slope").exists() or not T._path("horizon").exists(), reason="terrain not built")
def test_one_spot_gets_the_same_sun_as_the_map():
    from datetime import date
    x, y = T.merc(-72.815, 44.54)
    ts, alt, az = T.day_steps(date(2026, 1, 15), 44.54, -72.815)
    at = T._sun_masks((x - 5, y - 5, x + 5, y + 5), (1, 1), ts, alt, az)
    assert T._sun_at(x, y, alt, az).tolist() == [bool(at(i)[0][0, 0]) for i in range(len(ts))]
