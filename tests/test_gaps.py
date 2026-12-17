import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import gaps, winter


def test_room():
    h = np.zeros((200, 200)); assert gaps.room(h, .5).min() == 4           # nothing to hit anywhere
    h[:, 90] = 5; h[:, 100] = 5                                            # two hedges, 5 m apart
    c = gaps.room(h, .5)
    assert c[100, 95] == 1 and c[100, 90] == 0                             # a 2.5 m circle does not quite fit between them
    assert c[100, 30] == 4
    assert gaps.room(np.full((50, 50), 9.), .5).max() == 0
    assert gaps.room(np.full((50, 50), .4), .5).min() >= 1                 # knee-high does not count


def test_level():
    assert gaps.level(.85) is None and gaps.level(.2) is None              # z16 and deeper: full resolution
    assert gaps.level(3.4) == 2                                            # z14: overview factor 8


def test_tiles(tmp_path, monkeypatch):
    monkeypatch.setattr(winter, "CACHE", tmp_path)
    app = FastAPI(); app.include_router(gaps.router, prefix="/api"); c = TestClient(app)
    calls = []
    monkeypatch.setattr(gaps, "render", lambda *t: calls.append(t) or b"picture")
    for _ in range(2):
        assert c.get("/api/gaps/15/9758/11853.png").content == b"picture"
    assert len(calls) == 1
    assert c.get("/api/gaps/15/0/0.png").status_code == 204
    assert c.get("/api/gaps/12/0/0.png").status_code == 404
    monkeypatch.setattr(gaps, "render", lambda *t: 1 / 0)
    assert c.get("/api/gaps/15/9759/11853.png").status_code == 502
