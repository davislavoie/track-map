"""Webcams on the map: the resorts' and summits' own cams, and the DOTs' road cameras.

  GET /api/cams             every camera: id, label, where it is, who runs it, whether a still exists, and how to watch it live
  GET /api/cams/{id}.jpg    a small still (360 px wide) to draw on the map, a few minutes old at most

Resort and summit cams (resorts.json, checked by hand): their players can't be drawn on a map, so the still comes from the
player's own snapshot address where it has one (Brownrice, YouTube, ipcamlive, plain pictures); the others get a camera pin
that opens the player. Only on the own map: showing other people's cams publicly takes each owner's permission.
Road cameras: New England 511 (the Vermont and New Hampshire DOTs), free to use and redistribute with credit, so on both maps.
Positions come from cctvStatusData (daily); pictures from cctvSnapshotData, one big file per state (about 10 MB, every 20 minutes
at most, and only while somebody is looking).
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from PIL import Image

from .. import fetch
from ..area import REGION
from ..mode import PUBLIC
from . import _resorts_roads as roads

log = logging.getLogger("track-map")
router = APIRouter(prefix="/cams")
RESORTS = json.loads(Path(__file__).with_name("resorts.json").read_text())
WIDTH = 360                       # px: the still drawn on the map (shown at 120-180 css px, sharp on a phone)
LARGE = 1280                      # px: the still in the viewer
STILL_TTL = 5 * 60                # s: a resort or summit cam's still
STATUS_TTL = 86400                # s: where the road cameras are
PAD = .25                         # degrees around the map's area: road cameras just outside it still help
WASHINGTON = (44.2706, -71.3033)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def snapshot(src: str, kind: str | None = None) -> str | None:
    """Where a player keeps a still of what it shows, if it has one we know."""
    u = urlparse(src)
    if kind == "image":
        return src
    if u.netloc == "player.brownrice.com" and u.path.startswith("/embed/"):
        return f"https://player.brownrice.com/snapshot/{u.path.split('/')[2]}"
    if "youtube" in u.netloc and u.path.startswith("/embed/") and u.path != "/embed/live_stream":
        return f"https://i.ytimg.com/vi/{u.path.split('/')[2]}/hqdefault_live.jpg"
    if u.netloc.endswith("ipcamlive.com") and "alias" in parse_qs(u.query):
        return f"https://{u.netloc}/player/snapshot.php?alias={parse_qs(u.query)['alias'][0]}"
    return None


def own_cams() -> list[dict]:
    """The resorts' and summits' cams, from resorts.json. One map spot per resort (its cams are shown together)."""
    out = []
    for r in RESORTS["resorts"]:
        for n, c in enumerate(r.get("cams", [])):
            out.append({"id": f"{r['id']}-{n}", "group": r["id"], "place": r["name"], "label": c["label"], "lat": r["lat"], "lon": r["lon"], "kind": "resort",
                        "still": snapshot(c["src"], c.get("kind")), "player": None if c.get("kind") in ("link", "image") else c["src"],
                        "page": c.get("page") or (c["src"] if c.get("kind") == "link" else r.get("url")), "by": c.get("by") or r["name"]})
    s = RESORTS.get("summit_cams") or {}
    for n, c in enumerate(s.get("cams", [])):
        out.append({"id": f"washington-{n}", "group": "washington", "place": s.get("name", "Mount Washington"), "label": c["label"], "lat": WASHINGTON[0], "lon": WASHINGTON[1],
                    "kind": "summit", "still": snapshot(c["src"], c.get("kind")), "player": None if c.get("kind") in ("link", "image") else c["src"],
                    "page": c.get("page") or s.get("page"), "by": c.get("by") or s.get("name")})
    return out


OWN = [] if PUBLIC else own_cams()
STILLS = {c["id"]: c["still"] for c in OWN if c["still"]}


# ------------------------------------------------------------ road cameras
_road_lock = threading.Lock()
_road: dict = {"at": 0.0, "cams": [], "ids": {}}          # positions: {"cams": [...], "ids": {our id: (net, 511 id)}}
_pics: dict[str, tuple[float, dict]] = {}                # net: (when read, {511 id: (small jpg, taken)})
_pics_lock = threading.Lock()
_loading: set[str] = set()


def road_cams() -> list[dict]:
    """The DOTs' cameras inside the map's area (plus a little), from the status feed. Offline and blacked-out ones are left out."""
    with _road_lock:
        if time.time() - _road["at"] < STATUS_TTL and _road["cams"]:
            return _road["cams"]
        cams, ids = [], {}
        for net in roads.NETS:
            try:
                root = roads.parse(fetch.get(roads.URL.format(net, "cctvStatusData"), STATUS_TTL, timeout=60))
            except Exception as e:
                log.warning("road cameras %s: %s", net, e)
                continue
            for e in root.iter("cctvStatus"):
                at = roads.spot(e)
                if not at or e.findtext("blackout") == "true" or "online" not in (e.findtext("status") or "").lower():
                    continue
                if not (REGION[1] - PAD <= at[0] <= REGION[3] + PAD and REGION[0] - PAD <= at[1] <= REGION[2] + PAD):
                    continue
                cid = "road-" + slug(e.get("id"))[:60] + "-" + hashlib.sha1(e.get("id").encode()).hexdigest()[:4]
                ids[cid] = (net, e.get("id"))
                road, way, name = e.findtext("equipLoc/roadway"), e.findtext("equipLoc/direction"), tidy(e.findtext("name") or e.get("id"))
                if re.search(r"\b(North|South|East|West)\b", name):   # the name says which way it looks (the feed's direction field sometimes disagrees)
                    way = None
                cams.append({"id": cid, "group": cid, "place": name, "label": " ".join(x for x in (road, f"looking {way.lower()}" if way and way != "Unknown" else None) if x) or "Road camera",
                             "lat": at[0], "lon": at[1], "kind": "road", "still": True, "player": None, "page": "https://newengland511.org/", "by": roads.CREDIT})
        _road.update(at=time.time(), cams=cams, ids=ids)
        return cams


def tidy(name: str) -> str:
    """'WATERBURY I-89 North' -> 'Waterbury I-89 North', 'Springfield VT-11 NH Border CCTV' -> 'Springfield VT-11 NH Border'."""
    name = re.sub(r"\s*\bCCTV\b(-?\d+)?", "", name).strip()
    name = re.sub(r"\b1-(89|91|93|95)\b", r"I-\1", name)                      # "Waterbury 1-89 Exit 10"
    return re.sub(r"\b([A-Z][A-Z.']{2,})\b", lambda m: m.group(1).title() if not re.fullmatch(r"(RWIS|US|VT|NH|NB|SB|EB|WB)", m.group(1)) else m.group(1), name)


def taken(s: str | None) -> float | None:
    """'2026:12:28:23:26:19' (local time, the feed says nothing of zones) as seconds."""
    try:
        return datetime.strptime(s or "", "%Y:%m:%d:%H:%M:%S").timestamp()
    except ValueError:
        return None


def small(jpg: bytes, width: int = WIDTH) -> bytes:
    im = Image.open(io.BytesIO(jpg))
    im.draft("RGB", (width * 2, width * 2))          # JPEG: decode at a fraction of the size, much faster
    im = im.convert("RGB")
    if im.width > width:
        im = im.resize((width, max(1, round(im.height * width / im.width))), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=74, optimize=True, progressive=True)
    return out.getvalue()


def load_pictures(net: str) -> None:
    """Read one state's snapshot file and keep a small still of every camera. Runs in the background."""
    try:
        data = fetch.get(roads.URL.format(net, "cctvSnapshotData"), roads.PICTURES, timeout=180)
        root = roads.parse(data)
        got = {}
        for e in root.iter("cctvSnapshot"):
            jpg = roads.pictures_one(e)
            if jpg:
                try:
                    got[e.get("id")] = (small(jpg), taken(e.findtext("timestamp")), jpg)   # the original too, for the viewer
                except Exception:
                    pass
        with _pics_lock:
            _pics[net] = (time.time() - (fetch.age(roads.URL.format(net, "cctvSnapshotData")) or 0), got)
    except Exception as e:
        log.warning("road camera pictures %s: %s", net, e)
    finally:
        _loading.discard(net)


_pool = ThreadPoolExecutor(2, thread_name_prefix="cams")


def road_picture(cid: str) -> tuple[bytes, float | None] | None:
    """The still, or None while it is being read (the first look in a while starts the download)."""
    road_cams()
    net, rid = _road["ids"].get(cid, (None, None))
    if not net:
        raise KeyError(cid)
    with _pics_lock:
        at, pics = _pics.get(net, (0.0, {}))
        stale = time.time() - at > roads.PICTURES
        if stale and net not in _loading:
            _loading.add(net)
            _pool.submit(load_pictures, net)
    return pics.get(rid)


# ------------------------------------------------------------ resort and summit stills
_kept: dict[str, tuple[float, bytes]] = {}
_kept_lock = threading.Lock()


def own_picture(cid: str, large: bool = False) -> bytes:
    url = STILLS[cid]
    if large:
        return small(fetch.get(url, 60, timeout=20), LARGE)
    with _kept_lock:
        hit = _kept.get(cid)
    if hit and time.time() - hit[0] < STILL_TTL:
        return hit[1]
    jpg = small(fetch.get(url, STILL_TTL, timeout=20))
    with _kept_lock:
        _kept[cid] = (time.time(), jpg)
    return jpg


@router.get("")
def every():
    cams = [*OWN, *road_cams()]
    out = [{k: v for k, v in c.items() if k != "still"} | {"still": bool(c["still"])} for c in cams]
    with _pics_lock:
        for c in out:
            if c["kind"] == "road":
                net, rid = _road["ids"].get(c["id"], (None, None))
                t = _pics.get(net, (0, {}))[1].get(rid)
                c["taken"] = t[1] if t else None
    return JSONResponse({"cams": out, "credit": {"road": roads.CREDIT}, "updated": time.time()}, headers={"Cache-Control": "max-age=120"})


@router.get("/{cid}.jpg")
def still(cid: str, size: str = Query("small", pattern="^(small|large)$")):
    large = size == "large"
    try:
        if cid in STILLS:
            jpg, age = own_picture(cid, large), 60 if large else STILL_TTL
        else:
            got = road_picture(cid)
            if got is None:
                return Response(status_code=503, headers={"Retry-After": "15", "Cache-Control": "no-store"}, content=b"loading")
            jpg, age = (small(got[2], LARGE) if large else got[0]), 300
    except KeyError:
        raise HTTPException(404, "No such camera")
    except Exception as e:
        log.info("cam %s: %s", cid, e)
        raise HTTPException(404, "This camera has no picture right now")
    return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": f"max-age={age}"})
