"""The public map must have nothing of anybody's own in it: every address it answers is on the list below, and a planted secret never comes out."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREFIXES = {"cams", "features", "foliage", "gaps", "here", "land", "places", "powder", "resorts", "routes", "shelters", "snow", "spots", "status", "swims", "terrain", "traces", "trees", "winter", "zones"}
PRIVATE = ["notes", "notes/x", "activities", "activities/1", "activities/1/photos", "photos", "photos/x/preview", "heatmap", "routes", "routes/1", "routes/1/export.gpx", "routes/1/duplicate",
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
       "files": {f: c.get("/" + f).status_code for f in json.loads(sys.argv[2])}, "manifest": c.get("/manifest.webmanifest").text, "raw": c.get("/index.html").text,
       "stowe": c.get("/api/resorts/stowe/road/0.jpg").status_code, "head": dict(c.get("/").headers), "loaded": sorted(m for m in sys.modules if m.startswith("app.")), "store": main.app.state.store is None}
from app.features import cams
out["own_cams"] = len(cams.OWN)       # resort and summit cams: their owners' permission is needed to show them publicly
r = c.get("/api/spots?mode=terrain&private=true&skied=true&avalanche=true&limit=60")
out["spots"] = r.json() if r.status_code == 200 else r.status_code
print("RESULT" + json.dumps(out))
"""


OWN_FILES = ["features/heatmap.js", "features/segments.js", "features/stats.js", "features/stats.css",
             "features/../features/heatmap.js", "tiles/my-tracks.jpg", "tiles/heatmap.jpg", "tiles/photos.jpg", "tiles/planned-routes.jpg"]


def line(name, access, at=(-72.8, 44.5)):
    return {"id": name, "name": name, "peak": name, "top": 900., "bottom": 600., "drop": 300., "length": 900., "slope": [10., 18., 25.], "steep30": .01, "max_near": 25., "open": .8,
            "open_lo": .6, "thick": 0., "src": 1, "tree_q": .9, "hectares": 9., "aspect": 40., "solar": 1., "sx": [0.] * 8, "forest": {"1": 1.}, "cut": None, "access": access,
            "mapped": 0., "natural": 0., "height": 15., "parking": [], "parking_top": [], "ski_line": None, "trail_top": None, "land": [],
            "line": [[at[0], at[1]], [at[0] - .001, at[1] + .001]], "profile": [[0, 900], [900, 600]]}


def probe(tmp_path, public, **more):
    import gzip
    (tmp_path / "geo/spots").mkdir(parents=True, exist_ok=True); (tmp_path / "own").mkdir(exist_ok=True)
    (tmp_path / "geo/spots/spots.json.gz").write_bytes(gzip.compress(json.dumps({"spots": [line("Open line", {"1": .95}), line("Private line", {"1": .5, "4": .5}, (-72.6, 44.7))]}).encode()))
    (tmp_path / "own/my_zones.json").write_text(json.dumps({"zones": [{"id": "planted", "name": "SECRET-ZONE", "kind": "tour", "status": "open", "confidence": "high", "parking": None}]}))
    env = {**os.environ, "GEO_DIR": str(tmp_path / "geo"), "DATA_DIR": str(tmp_path / "own"), "CACHE_DIR": str(tmp_path / "cache"), "PUBLIC": public, "APP_NAME": "", **more, "PYTHONPATH": os.pathsep.join([str(ROOT), os.getenv("PYTHONPATH", "")])}
    r = subprocess.run([sys.executable, "-c", PROBE, json.dumps(PRIVATE), json.dumps([*OWN_FILES, "openapi.json", "robots.txt", "tiles/powder.jpg", "features/spots.js", "features/_snow_text.js", "features/routes.js", "features/_routes_logic.js"])], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert "RESULT" in r.stdout, r.stderr[-2000:]
    return json.loads(r.stdout.split("RESULT")[1])


def test_public_map_has_nothing_personal(tmp_path):
    d = probe(tmp_path, "1")
    assert d["routes"] and {p.split("/")[2] for p, _ in d["routes"]} <= PREFIXES
    # nothing can be saved or deleted: the only other calls plan, import or write out a route that is not stored (routes.py)
    assert {(p, m) for p, m in d["routes"] if m not in ("GET", "HEAD")} <= {("/api/routes/plan", "POST"), ("/api/routes/import", "POST"), ("/api/routes/export.{kind}", "POST")}
    assert set(d["private"].values()) == {404}
    assert d["store"] and not {"app.mine", "app.photos"} & set(d["loaded"])
    assert "SECRET-ZONE" not in d["zones"] and d["own_zone"] == 404
    assert not {"heatmap", "segments", "stats"} & set(d["features"]) and {"spots", "trails", "land", "routes"} <= set(d["features"])
    assert "data-public" in d["page"] and not any(x in d["page"] for x in ("api/activities", "api/photos", "features/heatmap.js"))
    s = d["spots"]
    assert sorted(x["name"] for x in s["spots"]) == ["Open line", "Private line"]      # private land is shown on the public map too (marked, with a warning)
    assert not {"skied", "been"} & set(s["spots"][0]) and "hidden_skied" not in s


def test_public_map_hands_out_no_personal_files_and_has_its_own_name(tmp_path):
    d = probe(tmp_path, "1", APP_NAME='Kv "&" ista')
    assert {f: d["files"][f] for f in OWN_FILES} == dict.fromkeys(OWN_FILES, 404) and d["files"]["openapi.json"] == 404
    assert all(d["files"][f] == 200 for f in ("robots.txt", "tiles/powder.jpg", "features/spots.js", "features/_snow_text.js", "features/routes.js", "features/_routes_logic.js"))
    assert json.loads(d["manifest"])["name"] == 'Kv "&" ista' and "<title>Kv &quot;&amp;&quot; ista</title>" in d["page"]
    for x in (d["page"], d["raw"], d["manifest"]):
        assert "Track Map" not in x and "activities" not in x.lower()
    assert d["head"]["x-content-type-options"] == "nosniff" and "frame-ancestors 'none'" in d["head"]["content-security-policy"] and "script-src 'self' blob: 'sha256-" in d["head"]["content-security-policy"]


def test_public_map_shows_no_cams_of_others(tmp_path):
    d = probe(tmp_path, "1")
    assert d["stowe"] == 404 and d["own_cams"] == 0     # road cameras (New England 511, free to share) are all the public map has


def test_lines_can_be_taken_off_the_public_map(tmp_path):
    (tmp_path / "geo/spots").mkdir(parents=True)
    listed = tmp_path / "geo/spots/removed.json"
    listed.write_text(json.dumps({"ids": ["Open line", "Private line"]}))
    assert probe(tmp_path, "1")["spots"] == 503       # both lines are gone
    listed.write_text(json.dumps({"areas": [[-72.8006, 44.5004, -72.8004, 44.5006]]}))      # between two points of the open line
    assert [x["name"] for x in probe(tmp_path, "1")["spots"]["spots"]] == ["Private line"]
    listed.write_text(json.dumps({"areas": [[-72.7, 44.55, -72.65, 44.6]]}))     # touches neither
    assert len(probe(tmp_path, "1")["spots"]["spots"]) == 2


def test_snow_survives_a_restart(tmp_path, monkeypatch):
    import time
    import numpy as np
    from app.features import spots
    monkeypatch.setattr(spots, "SAVED", tmp_path / "c/live.json.gz")
    b = {"stamp": (5, 0), "spots": [{}, {}]}
    v = {"depth_cm": np.array([1.5, np.nan]), "state": [None, {"wet": True}], "times": {"cells": 1}, "stamp": (5, 0), "at": time.time()}
    assert spots.kept(b) == {}
    spots.keep(v)
    got = spots.kept(b)
    assert np.array_equal(got["depth_cm"], v["depth_cm"], equal_nan=True) and got["state"] == v["state"] and got["stamp"] == b["stamp"]
    assert spots.kept({**b, "stamp": (6, 0)}) == {} and spots.kept({**b, "spots": [{}]}) == {}
    spots.keep({**v, "at": time.time() - 13 * 3600})
    assert spots.kept(b) == {}
    spots.SAVED.write_bytes(b"half a file")
    assert spots.kept(b) == {}


def test_one_visitor_cannot_ask_for_everything():
    from app.guard import RULES, Guard, visitor
    now = [0.]
    g = Guard(None, clock=lambda: now[0])
    burst, rate = RULES[1][2:]
    assert not any(g.wait("a", "/api/spots") for _ in range(burst)) and g.wait("a", "/api/here") > 0
    assert g.wait("b", "/api/spots") == 0 and g.wait("a", "/api/land/info") == 0 and g.wait("a", "/app.js") == 0
    now[0] += 1.01 / rate
    assert g.wait("a", "/api/spots") == 0 and g.wait("a", "/api/spots") > 0
    at = lambda ip: visitor({"type": "http", "client": (ip, 1), "headers": [(b"cf-connecting-ip", b"9.9.9.9")]})
    assert at("1.2.3.4") == "1.2.3.4" and at("2001:db8::1") == at("2001:db8::2") != at("2001:db8:0:1::1")     # a made-up header changes nothing


def test_own_map_still_has_it_all(tmp_path):
    d = probe(tmp_path, "0")
    assert "SECRET-ZONE" in d["zones"] and "data-public" not in d["page"] and "api/activities" in d["page"]
    assert {"heatmap", "routes"} <= set(d["features"]) and not {"segments", "stats"} & set(d["features"]) and "app.mine" in d["loaded"]   # those two shelved 30 Dec
    assert d["spots"]["checked"] == 2 and "skied" in d["spots"]["spots"][0]
    assert set(d["files"][f] for f in OWN_FILES) == {200} and "<title>Track Map</title>" in d["page"] and "content-security-policy" not in d["head"]


def test_public_pages_can_load_every_file_they_import():
    from app.delivery import IMPORT, Static
    from app.mode import PAGE
    root = ROOT / "static"
    files = Static(root, page=PAGE)
    for name in PAGE:
        page = root / "features" / f"{name}.js"
        for other in IMPORT.findall(page.read_text()):
            assert not files.own((page.parent / other).resolve()), f"{name}.js needs {other}"
