"""Notes on ski lines, and finding one line by its id."""
import gzip
import json
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features import notes, segments, spots
from test_spots import make


def write(f, *places):
    rows = [{**make(k, la, lo), "id": f"{la:.4f}_{-lo:.4f}"} for k, (la, lo) in enumerate(places)]
    f.write_bytes(gzip.compress(json.dumps({"spots": rows}).encode()))
    os.utime(f, ns=(1, write.t)); write.t += 10 ** 9


write.t = 10 ** 18


@pytest.fixture
def env(tmp_path, monkeypatch):
    f = tmp_path / "spots.json.gz"
    write(f, (44.5, -72.5), (44.6, -72.6))
    monkeypatch.setattr(spots, "FILE", f)
    monkeypatch.setattr(spots, "_live", {})
    monkeypatch.setattr(segments, "DATA_DIR", tmp_path)
    app = FastAPI()
    app.state.store = None
    app.include_router(spots.router, prefix="/api")
    app.include_router(notes.router, prefix="/api")
    return TestClient(app), f


def test_one_line_by_id_or_by_place(env):
    c, f = env
    assert c.get("/api/spots/line/44.5000_72.5000").json()["id"] == "44.5000_72.5000"
    assert c.get("/api/spots/line/44.5005_72.5005").json()["id"] == "44.5000_72.5000"      # moved 70 m
    assert c.get("/api/spots/line/44.5100_72.5000").status_code == 404 and c.get("/api/spots/line/nonsense").status_code == 404


def test_notes_are_kept_when_the_lines_change(env):
    c, f = env
    for sid in ("44.5000_72.5000", "44.6000_72.6000"):
        r = c.put(f"/api/notes/{sid}", json={"skied": True, "rating": "thick", "note": " tight at the bottom "})
        assert r.status_code == 200 and r.json()["note"] == "tight at the bottom" and not r.json()["gone"]
    write(f, (44.5004, -72.5))           # the first moved a little, the second is gone
    got = {n["id"]: n for n in c.get("/api/notes").json()}
    assert got["44.5000_72.5000"]["spot"]["id"] == "44.5004_72.5000" and not got["44.5000_72.5000"]["gone"]
    assert got["44.6000_72.6000"]["gone"] and got["44.6000_72.6000"]["spot"]["id"] == "44.6000_72.6000"
    assert c.put("/api/notes/44.6000_72.6000", json={"rating": "skip"}).status_code == 200
    assert c.request("DELETE", "/api/notes/44.6000_72.6000", headers={"content-type": "application/json"}).status_code == 200 and len(c.get("/api/notes").json()) == 1


def test_other_websites_and_nonsense_are_refused(env):
    c, _ = env
    url = "/api/notes/44.5000_72.5000"
    assert c.put(url, json={}, headers={"origin": "https://evil.example"}).status_code == 403
    assert c.put(url, content="{}", headers={"content-type": "text/plain"}).status_code == 415
    assert c.put(url, json={"rating": "nope"}).status_code == 422 and c.put(url, json={"note": "x" * 2001}).status_code == 422
    assert c.put("/api/notes/1.0_1.0", json={}).status_code == 404 and c.get("/api/notes").json() == []
