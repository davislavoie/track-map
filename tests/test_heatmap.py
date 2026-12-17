import io
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.features import heatmap as hm


def walk(y=0.0, back=0, n=200, hole=False):
    """West to east for 2 km at about 10° N 20° E, `y` metres north of the line, `back` extra laps."""
    lon = np.linspace(20, 20.018, n)
    if hole:
        lon = np.r_[lon[:60], lon[-60:]]
    lon = np.concatenate([lon if i % 2 == 0 else lon[::-1] for i in range(back + 1)])
    return {"detail": {"lon": lon.tolist(), "lat": [10 + y / 111_195] * len(lon)}, "points": len(lon)}


def tracks(*acts):
    return hm.Tracks("r", [str(i) for i in range(len(acts))], list(acts))


def tile_of(lon, lat, z):
    w = hm.world([lon], [lat])[0] * 2 ** z
    return int(w[0]), int(w[1])


def peak(tr, z=15, lon=20.009):
    x, y = tile_of(lon, 10, z)
    got = hm.counts(tr, np.arange(len(tr.ids)), z, x, y)
    return 0 if got is None else int(got[0].max())


def test_counts_outings_not_points_or_laps():
    slow, laps = walk(n=3000), walk(back=9)
    assert peak(tracks(walk(), slow, laps)) == 3
    assert tracks(slow, laps).busiest(np.arange(2)) == 2


def test_gps_error_still_adds_up_but_other_trails_do_not():
    assert peak(tracks(walk(), walk(8), walk(-8)), 16) == 3
    assert peak(tracks(walk(), walk(60)), 16) == 1


def test_hole_is_not_drawn():
    assert peak(tracks(walk(hole=True)), 17) == 0
    thinned = {**walk(hole=True), "points": 10_000}     # a long straight leg of a simplified track is real
    assert peak(tracks(thinned), 17) == 1


def test_bits_round_trip():
    assert hm.chosen(hm.encode([0, 7, 8, 20]), 21).tolist() == [0, 7, 8, 20]
    assert hm.chosen(hm.encode([]), 21).tolist() == []
    for bad in ("!!", "A", hm.encode([99])):
        with pytest.raises(hm.HTTPException):
            hm.chosen(bad, 21)


@pytest.fixture
def client():
    hm._tracks.clear(); hm._tiles.clear(); hm._tops.clear()
    acts = {str(i): walk() for i in range(3)}
    app = FastAPI()
    app.include_router(hm.router, prefix="/api")
    app.state.store = SimpleNamespace(lock=threading.Lock(), updated=1.0, acts=acts, index=[{"id": str(i)} for i in (2, 1, 0)])
    return TestClient(app)


def test_tiles(client):
    info = client.get("/api/heatmap").json()
    assert info["ids"] == ["0", "1", "2"]
    base = f"/api/heatmap/{info['rev']}/{hm.encode([0, 2])}"
    assert client.get(base).json() == {"outings": 2, "max": 2}
    x, y = tile_of(20.009, 10, 15)
    for theme in ("light", "dark"):
        r = client.get(f"{base}/{theme}/15/{x}/{y}.png")
        img = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA"))
        assert r.status_code == 200 and img.shape == (512, 512, 4) and img[..., 3].max() > 250 and (img[..., 3] == 0).mean() > .8
    far = client.get(f"{base}/dark/15/3/3.png")
    assert np.asarray(Image.open(io.BytesIO(far.content)).convert("RGBA"))[..., 3].max() == 0
    assert client.get(f"{base}/dark/18/3/3.png").status_code == 404
    assert client.get(f"{base}/dark/3/8/3.png").status_code == 404
    assert client.get(f"{base}/pink/3/3/3.png").status_code == 422
    assert client.get(f"/api/heatmap/old/{hm.encode([0])}").status_code == 404


def test_lines_continue_across_tile_edges():
    tr = tracks(walk())
    x, y = tile_of(20.009, 10, 16)
    a, b = (hm.counts(tr, np.arange(1), 16, x + d, y)[1] for d in (0, 1))
    # The strip both tiles draw (padding) must look the same from either side
    assert np.array_equal(a[:, -2 * hm.PAD + 4:-4] > 0, b[:, 4:2 * hm.PAD - 4] > 0)
