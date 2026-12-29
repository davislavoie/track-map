"""Roads to the mountains: cameras, road weather and closures from New England 511.

Source: the Maine, New Hampshire and Vermont DOTs' open data ("Developer Portal", nec-por.ne-compass.com), free to use and
redistribute with credit. Camera pictures come as one file per state (about 11 MB for Vermont), so it is only downloaded
when somebody opens a road camera, and at most every 20 minutes.
"""
from __future__ import annotations

import base64
import binascii
import math
import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from .. import fetch

URL = "https://nec-por.ne-compass.com/NEC.XmlDataPortal/api/c2c?networks={}&dataTypes={}"
CREDIT = "Maine, New Hampshire and Vermont DOTs (New England 511)"
NETS = ("Vermont", "NewHampshire")
PICTURES, SENSORS = 20 * 60, 15 * 60   # seconds between downloads


def parse(data: bytes) -> ET.Element:
    """XML without its namespaces."""
    return ET.fromstring(re.sub(rb' xmlns="[^"]+"', b"", data))


def spot(e, path="") -> tuple[float, float] | None:
    try:
        return int(e.findtext(path + "lat")) / 1e6, int(e.findtext(path + "lon")) / 1e6
    except (TypeError, ValueError):
        return None


def km(a, b) -> float:
    return math.hypot((a[0] - b[0]) * 111.2, (a[1] - b[1]) * 111.2 * math.cos(math.radians(a[0])))


def when(s: str | None, now: float) -> float | None:
    """The feed writes UTC times with Vermont's offset behind them (seen December 2026), which puts them hours in the future."""
    try:
        t = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", s or ""))
    except ValueError:
        return None
    if t.tzinfo is None:
        return None
    return t.replace(tzinfo=timezone.utc).timestamp() if t.timestamp() > now + 1800 else t.timestamp()


def sensors(root, now) -> list[dict]:
    """Road weather stations. Temperatures come in tenths of a degree C."""
    out = []
    for e in root.iter("ess"):
        at, t = spot(e), when(e.findtext("timestamp"), now)
        temp = lambda k: int(e.findtext(k)) / 10 if re.fullmatch(r"-?\d+", e.findtext(k) or "") else None
        air, road = temp("airTemp"), temp("pavementTemp")
        if not at or not t or now - t > 3 * 3600 or (air is None and road is None) or any(v is not None and not -50 < v < 65 for v in (air, road)):
            continue
        cond = e.findtext("roadSurfaceCond")
        out.append({"name": e.findtext("name"), "at": at, "air_c": air, "road_c": road, "surface": cond if cond not in (None, "Unknown", "N/A", "") else None, "time": t})
    return out


def closures(root, kind) -> list[dict]:
    out = []
    for e in root.iter(kind):
        at, desc = spot(e, "startLocation/"), re.sub(r"\s+", " ", e.findtext("desc") or "").strip()
        if at and desc:
            out.append({"road": e.findtext("startLocation/roadway"), "at": at, "end": spot(e, "endLocation/"), "text": desc[:400],
                        "closed": bool(re.search(r"\bclosed\b|\bclosure\b|impassable", desc, re.I))})
    return out


def pictures_one(e) -> bytes | None:
    """One camera's JPEG from the snapshot file, or None."""
    try:
        jpg = base64.b64decode(e.findtext("snippet") or "", validate=True)
    except (binascii.Error, ValueError):
        return None
    return jpg if jpg[:2] == b"\xff\xd8" and len(jpg) < 2_000_000 else None


def pictures(root) -> dict[str, bytes]:
    return {e.get("id"): jpg for e in root.iter("cctvSnapshot") if (jpg := pictures_one(e))}


def near(at, radius=25) -> dict:
    """Road weather, closures and incidents around a mountain. Says which states couldn't be read."""
    now, found, errors = time.time(), {"sensors": [], "closures": []}, []
    for net in NETS:
        for kind, take in (("essData", lambda r: ("sensors", sensors(r, now))), ("laneClosureData", lambda r: ("closures", closures(r, "laneClosure"))),
                           ("incidentData", lambda r: ("closures", closures(r, "incident")))):
            url = URL.format(net, kind)
            try:
                root = parse(fetch.get(url, SENSORS, timeout=40))
                if (fetch.age(url) or 0) > 6 * 3600:
                    raise RuntimeError("only an old copy")
                k, rows = take(root)
                found[k] += rows
            except Exception as e:
                errors.append(f"{net} {kind}: {type(e).__name__}")
    for rows in found.values():
        for r in rows:
            r["km"] = round(min(km(at, p) for p in (r.pop("at"), r.pop("end", None)) if p), 1)
        rows.sort(key=lambda r: r["km"])
    mountain = lambda r: not re.match(r"I-\d", r["road"] or "")
    return {"sensors": [r for r in found["sensors"] if r["km"] <= radius][:3],
            "closures": [r for r in found["closures"] if r["closed"] and mountain(r) and r["km"] <= radius][:4], "errors": errors, "credit": CREDIT}


_lock = threading.Lock()
_kept: dict[str, tuple[float, dict]] = {}   # network: (file time, {camera: jpg})


def picture(net: str, cam: str, wanted: set[str]) -> tuple[bytes, float] | None:
    """One still and when it was downloaded. Keeps only the cameras we list, not the whole file."""
    url = URL.format(net, "cctvSnapshotData")
    with _lock:
        data = None
        if (fetch.age(url) or 1e9) >= PICTURES or net not in _kept:
            data = fetch.get(url, PICTURES, timeout=120)
        got = time.time() - (fetch.age(url) or 0)
        if data is not None:
            _kept[net] = (got, {k: v for k, v in pictures(parse(data)).items() if k in wanted})
        got, jpgs = _kept[net]
    return (jpgs[cam], got) if cam in jpgs else None
