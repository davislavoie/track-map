import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import powder


def test_table_fades_out_below_the_threshold():
    t = powder.table()
    assert t.shape == (256, 4) and t[0, 3] == 0 and t[int(.19 * 200), 3] == 0 and t[200, 3] > 180
    assert t[int(.43 * 200)][:3].tolist() == [122, 43, 143]


def test_endpoints_without_data(tmp_path, monkeypatch):
    monkeypatch.setattr(powder, "GEO", tmp_path)
    app = FastAPI(); app.include_router(powder.router, prefix="/api"); c = TestClient(app)
    assert c.get("/api/powder/info").json() == {"ready": False, "version": None}
    assert c.get("/api/powder/12/1200/1480.png").status_code == 503
    assert c.get("/api/powder/season").status_code == 503
    assert c.get("/api/powder/30/0/0.png").status_code == 404
