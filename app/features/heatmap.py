"""Personal heatmap: how many different outings passed each spot, drawn as map tiles.

  GET /api/heatmap                                        {rev, ids}: the activity order the tile URLs refer to
  GET /api/heatmap/{rev}/{bits}                           {outings, max}: what the top of the colour scale means
  GET /api/heatmap/{rev}/{bits}/{theme}/{z}/{x}/{y}.png   one tile, 512 px drawn at 256 (sharp on phone screens)

`bits` says which activities to include: base64url of a bitmask over `ids`, least significant bit first. The map's
filters therefore live in the URL, nothing is stored here, and tiles can be cached for good.

An activity is drawn into a tile as one mask, so it adds 1 however slowly it went or however often it lapped.
Two things come out of the masks: a smoothed count within ~12 m, which picks the colour (GPS error spreads repeat
trips over a band), and the thin lines themselves, which keep the picture crisp.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import threading
from collections import OrderedDict
from typing import Literal

import numpy as np
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from PIL import Image, ImageDraw, ImageFilter
from scipy.ndimage import uniform_filter

from .. import pictures

router = APIRouter()

STYLE_VERSION = "1"     # part of rev: bump when tiles should look different, browsers cache them for a long time
TILE = 512
PAD = 24                # drawn around the tile so blurs and wide lines continue across its edges
SIDE = TILE + 2 * PAD
MAX_ZOOM = 17           # the map enlarges these beyond that
GAP_M = 200             # don't draw a straight line across a longer hole in the recording
CELL = 2.0 ** -20       # ~27 m at 44° N: the grid used to find the busiest spot
EARTH_M = 40_075_016.7

# Colour stops for count 1 .. max (log scale). Light maps need dark for "many", dark maps need bright.
RAMPS = {
    "light": [(0, (247, 148, 72)), (.35, (226, 74, 60)), (.7, (160, 20, 90)), (1, (74, 0, 82))],
    "dark": [(0, (196, 62, 20)), (.35, (245, 120, 20)), (.7, (255, 205, 60)), (1, (255, 255, 235))],
}
LUT = {name: np.stack([np.interp(np.linspace(0, 1, 256), [s[0] for s in stops], [s[1][k] for s in stops])
                       for k in range(3)], -1).astype(np.float32) for name, stops in RAMPS.items()}
HALO = {"light": np.float32(255), "dark": np.float32(0)}


def world(lon, lat) -> np.ndarray:
    """lon/lat -> web-mercator world coordinates, 0..1 from the north-west corner."""
    lat = np.radians(np.clip(np.asarray(lat, float), -85, 85))
    return np.column_stack([np.asarray(lon, float) / 360 + .5, .5 - np.arcsinh(np.tan(lat)) / (2 * np.pi)])


def prepare(act: dict) -> list[np.ndarray]:
    """The activity's lines in world coordinates, split where the recording has a hole."""
    d = act["detail"]
    xy = world(d["lon"], d["lat"])
    if act.get("points", 0) > len(xy):      # simplified: long straight legs (a chairlift) are real
        return [xy]
    ground = np.hypot(*np.diff(xy, axis=0).T) * EARTH_M * np.cos(np.radians(np.mean(d["lat"])))
    return [p for p in np.split(xy, np.flatnonzero(ground > GAP_M) + 1) if len(p) > 1]


def cells(parts: list[np.ndarray]) -> np.ndarray:
    """Grid cells the activity passes, each once."""
    out = []
    for p in parts:
        steps = np.maximum(1, np.ceil(np.abs(np.diff(p, axis=0)).max(axis=1) / CELL)).astype(int)
        i = np.repeat(np.arange(len(steps)), steps)
        f = (np.arange(len(i)) - np.repeat(np.cumsum(steps) - steps, steps)) / np.repeat(steps, steps)
        q = p[i] + (p[i + 1] - p[i]) * f[:, None]
        out.append(np.floor(np.vstack([q, p[-1:]]) / CELL).astype(np.int64))
    if not out:
        return np.empty(0, np.int64)
    c = np.vstack(out)
    return np.unique(c[:, 0] << 21 | c[:, 1])


class Tracks:
    """Everything drawable for one version of the activity list."""

    def __init__(self, rev: str, ids: list[str], acts: list[dict]):
        self.rev, self.ids = rev, ids
        self.parts = [prepare(a) for a in acts]
        self.cells = [cells(p) for p in self.parts]
        self.box = np.array([[*np.min([q.min(0) for q in p], 0), *np.max([q.max(0) for q in p], 0)] if p else [9, 9, -9, -9]
                             for p in self.parts]).reshape(-1, 4)
        self.pixels: OrderedDict = OrderedDict()    # (activity, zoom) -> pixel lines

    def at_zoom(self, i: int, z: int) -> list[np.ndarray]:
        """Lines in world pixels at zoom z, without the points that fall on the same pixel as the one before."""
        key = (i, z)
        got = self.pixels.get(key)
        if got is None:
            got = []
            for p in self.parts[i]:
                q = p * (TILE * 2 ** z)
                r = np.round(q)
                keep = np.r_[True, np.any(r[1:] != r[:-1], axis=1)]
                q = q[keep]
                got.append(q if len(q) > 1 else np.vstack([q, q + .5]))
            self.pixels[key] = got
            while len(self.pixels) > 3000:
                try:
                    self.pixels.popitem(last=False)
                except KeyError:
                    break
        return got

    def busiest(self, chosen: np.ndarray) -> int:
        """Outings at the busiest spot (99.9th percentile of visited cells, so one shared driveway doesn't set it)."""
        c = [self.cells[i] for i in chosen if len(self.cells[i])]
        if not c:
            return 0
        _, n = np.unique(np.concatenate(c), return_counts=True)
        return int(np.percentile(n, 99.9, method="higher"))


_lock = threading.Lock()
_tracks: OrderedDict[str, Tracks] = OrderedDict()   # rev -> Tracks; the previous one stays for pages still open
_tiles: OrderedDict[tuple, bytes] = OrderedDict()
_tops: OrderedDict[tuple, int] = OrderedDict()
_seen: tuple = (None, None, "")                     # (store, its updated time, rev)


def current(store) -> Tracks | None:
    global _seen
    with _lock:
        if _seen[0] is store and _seen[1] == store.updated and _seen[2] in _tracks:
            return _tracks[_seen[2]]
        with store.lock:
            updated = store.updated
            ids = [e["id"] for e in reversed(store.index)]      # oldest first
            acts = [store.acts[i] for i in ids]
        if not updated:
            return None
        rev = hashlib.sha256("\n".join([STYLE_VERSION, *ids]).encode()).hexdigest()[:12]
        if rev not in _tracks:
            _tracks[rev] = Tracks(rev, ids, acts)
            while len(_tracks) > 2:
                _tracks.popitem(last=False)
        _seen = (store, updated, rev)
        return _tracks[rev]


def chosen(bits: str, n: int) -> np.ndarray:
    try:
        raw = base64.b64decode(bits + "=" * (-len(bits) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "Bad activity selection")
    on = np.unpackbits(np.frombuffer(raw, np.uint8), bitorder="little")
    if len(on) > n + 7:
        raise HTTPException(422, "Bad activity selection")
    return np.flatnonzero(on[:n])


def encode(on: list[int]) -> str:
    """The inverse of chosen(); the front end has the same in heatmap.js."""
    raw = bytearray(max(on, default=0) // 8 + 1)
    for i in on:
        raw[i // 8] |= 1 << i % 8
    return base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")


def counts(tr: Tracks, pick, z: int, x: int, y: int, metres: float = 12) -> tuple[np.ndarray, np.ndarray] | None:
    """(outings near each pixel, at half resolution; thin line coverage 0-255), both with PAD around the tile."""
    size = 2.0 ** -z
    pad = size * PAD / TILE
    lo, hi = np.array([x * size - pad, y * size - pad]), np.array([(x + 1) * size + pad, (y + 1) * size + pad])
    b = tr.box[pick]
    near = pick[(b[:, 0] <= hi[0]) & (b[:, 2] >= lo[0]) & (b[:, 1] <= hi[1]) & (b[:, 3] >= lo[1])] if len(pick) else pick
    if not len(near):
        return None
    lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (y + .5) * size))))
    px_per_m = TILE * 2 ** z / (EARTH_M * np.cos(np.radians(lat)))
    wide = int(min(PAD, max(3, round(2 * metres * px_per_m / 2))))   # in half-resolution pixels
    origin = np.array([x * TILE - PAD, y * TILE - PAD], float)
    n = np.zeros((SIDE // 2, SIDE // 2), np.uint16)
    thin = Image.new("L", (SIDE, SIDE))
    pen = ImageDraw.Draw(thin)
    drawn = False
    for i in near:
        mask = None
        for line in tr.at_zoom(i, z):
            q = line - origin
            # Segments whose bounding box touches the tile, as runs of neighbours
            a, c = np.minimum(q[:-1], q[1:]), np.maximum(q[:-1], q[1:])
            hit = np.flatnonzero((a <= SIDE).all(1) & (c >= 0).all(1))
            for run in np.split(hit, np.flatnonzero(np.diff(hit) > 1) + 1) if len(hit) else ():
                pts = q[run[0]:run[-1] + 2]
                if mask is None:
                    mask = Image.new("1", (SIDE // 2, SIDE // 2))
                    brush = ImageDraw.Draw(mask)
                brush.line((pts / 2).ravel().tolist(), fill=1, width=wide, joint="curve" if wide > 4 else None)
                pen.line(pts.ravel().tolist(), fill=255, width=3)
        if mask is not None:
            n += np.asarray(mask)
            drawn = True
    return (n, np.asarray(thin)) if drawn else None


def render(n: np.ndarray, thin: np.ndarray, top: int, theme: str) -> bytes:
    """Count -> colour on a log scale; opacity from the lines plus a soft glow that grows with the count."""
    f = n.astype(np.float32)        # smooth the count's steps, averaging only over pixels somebody passed
    f = uniform_filter(f, 5) / np.maximum(uniform_filter((n > 0).astype(np.float32), 5), .04)
    soft = Image.fromarray(f).resize((SIDE, SIDE), Image.BILINEAR)
    scale = 255 / np.log(max(top, 2))
    level = np.minimum(np.log(np.maximum(np.asarray(soft), 1)) * scale, 255).astype(np.uint8)[PAD:-PAD, PAD:-PAD]
    line = Image.fromarray(thin)
    core, glow = (np.asarray(line.filter(ImageFilter.GaussianBlur(r)), np.float32)[PAD:-PAD, PAD:-PAD] / 255 for r in (.8, 5))
    core = np.minimum(core * 1.35, 1)
    halo = np.minimum(glow * 1.6, .55)                              # separates the line from a busy base map
    warm = np.minimum(glow * (.5 + level * np.float32(1.6 / 255)), .75)     # the glow itself, in the line's colour
    rgb = LUT[theme][level]
    # Stack line over glow over halo. Colour is weighted by opacity, then divided out again (PNG wants it that way).
    w_warm, w_halo = warm * (1 - core), halo * (1 - warm) * (1 - core)
    alpha = core + w_warm + w_halo
    own = (core + w_warm) / np.maximum(alpha, 1e-3)
    img = np.empty((TILE, TILE, 4), np.uint8)
    img[..., :3] = rgb * own[..., None] + HALO[theme] * (1 - own)[..., None]
    img[..., 3] = alpha * 255
    img[img[..., 3] == 0] = 0
    return pictures.quantised(img)


BLANK = pictures.indexed(np.zeros((TILE, TILE), np.uint8), np.zeros((1, 4)))


def _get(request: Request, rev: str, bits: str) -> tuple[Tracks, np.ndarray]:
    tr = _tracks.get(rev)
    if tr is None:
        tr = current(request.app.state.store)
        if tr is None:
            raise HTTPException(503, "Still loading activities")
        if tr.rev != rev:
            raise HTTPException(404, "The activity list has changed; reload /api/heatmap")
    return tr, chosen(bits, len(tr.ids))


def _top(tr: Tracks, bits: str, pick) -> int:
    key = (tr.rev, bits)
    if key not in _tops:
        _tops[key] = tr.busiest(pick)
        while len(_tops) > 200:
            _tops.popitem(last=False)
    return _tops.get(key) or 0


def warm_up(store):
    """The lines of all activities, and the busiest spot of all of them together."""
    tr = current(store)
    if tr:
        _top(tr, encode(range(len(tr.ids))), np.arange(len(tr.ids)))


@router.get("/heatmap")
def info(request: Request):
    tr = current(request.app.state.store)
    if tr is None:
        raise HTTPException(503, "Still loading activities")
    return JSONResponse({"rev": tr.rev, "ids": tr.ids}, headers={"Cache-Control": "no-cache"})


@router.get("/heatmap/{rev}/{bits}")
def scale(request: Request, rev: str, bits: str):
    tr, pick = _get(request, rev, bits)
    return {"outings": len(pick), "max": _top(tr, bits, pick)}


@router.get("/heatmap/{rev}/{bits}/{theme}/{z}/{x}/{y}.png")
def tile(request: Request, rev: str, bits: str, theme: Literal["light", "dark"], z: int, x: int, y: int):
    if not (0 <= z <= MAX_ZOOM and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404, "No such tile")
    key = (rev, bits, theme, z, x, y)
    png = _tiles.get(key)
    if png is None:
        tr, pick = _get(request, rev, bits)
        got = counts(tr, pick, z, x, y)
        png = render(*got, _top(tr, bits, pick), theme) if got else BLANK
        with _lock:
            _tiles[key] = png
            while len(_tiles) > 1500:
                _tiles.popitem(last=False)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=2592000, immutable"})
