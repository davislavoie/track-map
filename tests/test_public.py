"""The public map must have nothing of anybody's own in it: every address it answers is on the list below, and a planted secret never comes out."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREFIXES = {"features", "gaps", "here", "land", "places", "powder", "resorts", "shelters", "snow", "spots", "status", "terrain", "traces", "trees", "winter", "zones"}
PRIVATE = ["activities", "activities/1", "activities/1/photos", "photos", "photos/x/preview", "heatmap", "routes", "routes/1", "routes/1/export.gpx", "routes/status",
           "segments", "segments/1", "segments/suggestions", "stats"]
PROBE = """
import json, sys
from fastapi.testclient import TestClient
from app import main
c = TestClient(main.app)     # not entered: no background jobs
walk = lambda rs: [x for r in rs for x in (walk(r.routes) if not hasattr(r, "path") and hasattr(r, "routes") else [r])]
api = sorted({(r.path, m) for r in main.app.routes if getattr(r, "path", "").startswith("/api") for m in getattr(r, "methods", None) or ()})
out = {"routes": api, "page": c.get("/").text, "features": c.get("/api/features").json(), "zones": c.get("/api/zones").text,
       "private": {p: c.get("/api/" + p).status_code for p in json.loads(sys.argv[1])}, "own_zone": c.get("/api/zones/planted").status_code,
       "loaded": sorted(m for m in sys.modules if m.startswith("app.")), "store": main.app.state.store is None}
r = c.get("/api/spots?mode=terrain&private=true&skied=true&avalanche=true&limit=60")
out["spots"] = r.json() if r.status_code == 200 else r.status_code
print("RESULT" + json.dumps(out))
"""


def line(name, access):
    return {"id": name, "name": name, "peak": name, "top": 900., "bottom": 600., "drop": 300., "length": 900., "slope": [10., 18., 25.], "steep30": .01, "max_near": 25., "open": .8,
            "open_lo": .6, "thick": 0., "src": 1, "tree_q": .9, "hectares": 9., "aspect": 40., "solar": 1., "sx": [0.] * 8, "forest": {"1": 1.}, "cut": None, "access": access,
            "mapped": 0., "natural": 0., "height": 15., "parking": [], "parking_top": [], "ski_line": None, "trail_top": None, "land": [],
            "line": [[-72.8, 44.5], [-72.801, 44.501]], "profile": [[0, 900], [900, 600]]}


def probe(tmp_path, public):
    import gzip
    (tmp_path / "geo/spots").mkdir(parents=True, exist_ok=True); (tmp_path / "own").mkdir(exist_ok=True)
    (tmp_path / "geo/spots/spots.json.gz").write_bytes(gzip.compress(json.dumps({"spots": [line("Open line", {"1": .95}), line("Private line", {"1": .5, "4": .5})]}).encode()))
    (tmp_path / "own/my_zones.json").write_text(json.dumps({"zones": [{"id": "planted", "name": "SECRET-ZONE", "kind": "tour", "status": "open", "confidence": "high", "parking": None}]}))
    env = {**os.environ, "GEO_DIR": str(tmp_path / "geo"), "DATA_DIR": str(tmp_path / "own"), "CACHE_DIR": str(tmp_path / "cache"), "PUBLIC": public, "PYTHONPATH": os.pathsep.join([str(ROOT), os.getenv("PYTHONPATH", "")])}
    r = subprocess.run([sys.executable, "-c", PROBE, json.dumps(PRIVATE)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert "RESULT" in r.stdout, r.stderr[-2000:]
    return json.loads(r.stdout.split("RESULT")[1])


def test_public_map_has_nothing_personal(tmp_path):
    d = probe(tmp_path, "1")
    assert d["routes"] and {p.split("/")[2] for p, _ in d["routes"]} <= PREFIXES
    assert {m for _, m in d["routes"]} <= {"GET", "HEAD"}                      # nothing can be saved or deleted
    assert set(d["private"].values()) == {404}
    assert d["store"] and not {"app.mine", "app.photos"} & set(d["loaded"])
    assert "SECRET-ZONE" not in d["zones"] and d["own_zone"] == 404
    assert not {"heatmap", "routes", "segments", "stats"} & set(d["features"]) and {"spots", "trails", "land"} <= set(d["features"])
    assert "data-public" in d["page"] and not any(x in d["page"] for x in ("api/activities", "api/photos", "features/routes.js", "features/heatmap.js"))
    s = d["spots"]
    assert [x["name"] for x in s["spots"]] == ["Open line"] and s["checked"] == 1      # asked for private land: still not there
    assert not {"skied", "been"} & set(s["spots"][0]) and "hidden_skied" not in s


def test_own_map_still_has_it_all(tmp_path):
    d = probe(tmp_path, "0")
    assert "SECRET-ZONE" in d["zones"] and "data-public" not in d["page"] and "api/activities" in d["page"]
    assert {"heatmap", "routes", "segments", "stats"} <= set(d["features"]) and "app.mine" in d["loaded"]
    assert d["spots"]["checked"] == 2 and "skied" in d["spots"]["spots"][0]
