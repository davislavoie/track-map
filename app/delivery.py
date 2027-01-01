"""Getting answers to the browser quickly: compression, "you already have this" (304), versioned static files, a photo cache.

  Deliver     ASGI middleware: gzip for text and JSON, an ETag on every GET that was answered in one piece, and 304 when the browser still
              has the same bytes. A body that is sent again (the activity list) is compressed only once.
  Static      the files in static/. The page asks for scripts as app.js?v=<hash of the content>, which browsers may keep for good.
              Anything asked for without the right version is checked again every time, so a new version of the app shows up at once.
  Static.page index.html with those versions filled in, and every script and first API answer the page will need announced in its head,
              so they all load at the same time instead of each one waiting for the one before.
  PhotoCache  photos from Immich on disk. Only main.py uses it, after checking that the photo may be shown.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import html
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

import anyio.to_thread
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles

from .mode import CONTACT, NAME, OWN_PICTURES

log = logging.getLogger("track-map")
TEXT = ("text/", "application/json", "application/geo+json", "application/manifest+json", "application/vnd.mapbox-vector-tile", "image/svg+xml", "application/javascript", "application/gpx+xml")
MIN_SIZE = 1000                 # smaller answers fit in one packet anyway
LEVEL = 6                       # level 9 takes 4 times as long for 1% less
FOREVER = "public, max-age=31536000, immutable"


def etag(body: bytes) -> str:
    return hashlib.blake2b(body, digest_size=12).hexdigest()


def matches(header: str | None, tag: str) -> bool:
    """If-None-Match. The same content is the same to us whether it was compressed or not."""
    return bool(header) and any(t.strip() == "*" or t.strip().removeprefix("W/").strip('"') == tag for t in header.split(","))


class Zipped:
    """The gzip version of bodies sent lately, by ETag."""

    def __init__(self, limit: int = 32_000_000):
        self.limit, self.size, self.lock = limit, 0, threading.Lock()
        self.kept: OrderedDict[str, bytes] = OrderedDict()

    def look(self, tag: str) -> bytes | None:
        with self.lock:
            z = self.kept.get(tag)
            if z is not None:
                self.kept.move_to_end(tag)
            return z

    def make(self, tag: str | None, body: bytes) -> bytes:
        z = gzip.compress(body, LEVEL, mtime=0)
        if tag and len(z) < self.limit // 4:
            with self.lock:
                if tag not in self.kept:
                    self.kept[tag] = z
                    self.size += len(z)
                while self.size > self.limit:
                    self.size -= len(self.kept.popitem(last=False)[1])
        return z

    async def get(self, tag: str | None, body: bytes) -> bytes:
        z = self.look(tag) if tag else None
        if z is None:           # off the event loop when it takes more than a moment
            z = self.make(tag, body) if len(body) < 20_000 else await anyio.to_thread.run_sync(self.make, tag, body)
        return z


class Deliver:
    def __init__(self, app):
        self.app, self.zipped = app, Zipped()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        ask, start, passing = Headers(scope=scope), None, False

        async def deliver(message):
            nonlocal start, passing
            if message["type"] == "http.response.start" and not passing:
                start = message
                return
            if message["type"] != "http.response.body" or passing:
                return await send(message)
            if message.get("more_body") or "content-range" in MutableHeaders(raw=start["headers"]):      # a stream or part of a file: leave it alone
                passing = True
                await send(start)
                return await send(message)
            passing = True
            body, head = message.get("body", b""), MutableHeaders(raw=start["headers"])
            get, tag = scope["method"] == "GET" and start["status"] == 200, None
            if get and body:
                own = head.get("etag")
                tag = own.strip('"') if own else etag(body)
                head["etag"] = f'"{tag}"'
                head.setdefault("cache-control", "no-cache")
            text = head.get("content-type", "").startswith(TEXT) and "content-encoding" not in head and len(body) >= MIN_SIZE
            if text:
                head.add_vary_header("Accept-Encoding")
            if tag and matches(ask.get("if-none-match"), tag):
                for k in ("content-length", "content-type", "content-encoding"):
                    if k in head:
                        del head[k]
                await send({**start, "status": 304})
                return await send({"type": "http.response.body", "body": b""})
            if text and "gzip" in ask.get("accept-encoding", ""):
                body = await self.zipped.get(tag, body)
                head["content-encoding"], head["content-length"] = "gzip", str(len(body))
            await send(start)
            await send({**message, "body": body})

        await self.app(scope, receive, deliver)


# ---------------------------------------------------------------- static files
CODE = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html", ".json": "application/json", ".webmanifest": "application/manifest+json"}
IMPORT = re.compile(r"""(?:^|[;\s}])(?:import|export)(?:[^'"()]*?\sfrom)?\s*['"](\.{1,2}/[^'"]+)['"]""", re.M)     # static imports only
SHARED = {"_routes_logic", "_share", "_sky_math", "_snow_text", "_spots_text", "_water_text", "_wx_time"}       # helpers of public features
RELEASE = re.compile(r"\d+\.\d+\.\d+")


class Static(StaticFiles):
    def __init__(self, directory: Path, data: tuple[str, ...] = (), page: set | None = None):
        super().__init__(directory=directory)
        self.root, self.data = Path(directory), data       # data: API answers the page fetches at start, asked for at once
        self.seen: dict[Path, tuple] = {}       # path -> ((mtime, size), body, hash, files it imports)
        self.made: tuple = (None, b"")
        self.scripts = "'self'"
        self.only = page       # the public map: only these features are on the page

    def load(self, p: Path) -> tuple[bytes, str, list[str]]:
        st = p.stat()
        sig, old = (st.st_mtime_ns, st.st_size), self.seen.get(p)
        if not old or old[0] != sig:
            body = p.read_bytes()
            if p.name in ("index.html", "manifest.webmanifest"):
                body = self.named(p, body.decode()).encode()
            uses = []
            if p.suffix in (".js", ".mjs") and "vendor" not in p.parts:
                for m in IMPORT.findall(body.decode("utf-8", "replace")):
                    q = Path(os.path.normpath(p.parent / m))
                    if q.is_relative_to(self.root) and q.is_file():
                        uses.append(q.relative_to(self.root).as_posix())
            old = self.seen[p] = (sig, body, etag(body), uses)
        return old[1], old[2], old[3]

    def named(self, p: Path, text: str) -> str:
        """The app's name (mode.py) where the files say Track Map, and on the public map no words about activities."""
        text = text.replace("Track Map", html.escape(NAME) if p.suffix == ".html" else json.dumps(NAME)[1:-1])
        if self.only is not None and p.suffix == ".html":
            for a, b in (('<html lang="en">', f'<html lang="en" data-public data-name="{html.escape(NAME)}" data-contact="{html.escape(CONTACT)}">'),
                         ("Map of all activities", "Map"), ("Back to all activities", "Back"), ("All activities", "Back"), ("Loading activities…", ""), ("Search activities and places", "Search places"), ('aria-label="Activities"', 'aria-label="Details"')):
                text = text.replace(a, b)
        return text

    def own(self, p: Path) -> bool:
        """A file only the own map needs: the public map answers as if it were not there."""
        if self.only is None or not p.is_relative_to(self.root):
            return False
        folder, stem = p.relative_to(self.root).parts[:1], p.stem
        return folder == ("features",) and stem not in self.only and stem not in SHARED or folder == ("tiles",) and stem in OWN_PICTURES

    async def get_response(self, path: str, scope) -> Response:
        p = Path(os.path.normpath(self.root / path))
        if self.own(p):
            raise HTTPException(404)
        if p.suffix not in CODE or not p.is_relative_to(self.root) or not p.is_file():
            r = await super().get_response(path, scope)
            if r.status_code in (200, 304):
                r.headers["Cache-Control"] = "public, max-age=604800"      # pictures and fonts
            return r
        if scope["method"] not in ("GET", "HEAD"):
            raise HTTPException(405)
        body, tag, _ = self.load(p)
        v = dict(a.partition("=")[::2] for a in scope["query_string"].decode("latin-1").split("&")).get("v", "")
        keep = v == tag[:10] or "vendor" in p.parts and RELEASE.fullmatch(v)     # maplibre asks for its worker with its own version
        head = {"ETag": f'"{tag}"', "Cache-Control": FOREVER if keep else "no-cache"}
        if matches(Headers(scope=scope).get("if-none-match"), tag):
            return Response(status_code=304, headers=head)
        return Response(body, media_type=CODE[p.suffix], headers=head)

    def url(self, rel: str) -> str:
        return f"{rel}?v={self.load(self.root / rel)[1][:10]}"

    def needs(self, rel: str, done: dict) -> dict:
        """rel and everything it imports, in the order they are found."""
        if rel not in done:
            done[rel] = True
            for q in self.load(self.root / rel)[2]:
                self.needs(q, done)
        return done

    def page(self) -> bytes:
        home = self.root / "index.html"
        code = sorted(p for p in self.root.rglob("*") if p.suffix in (".js", ".mjs", ".css"))
        sig = tuple((p, (s := p.stat()).st_mtime_ns, s.st_size) for p in [home, *code])
        if self.made[0] != sig:
            self.made = (sig, self.build(self.load(home)[0].decode(), [p.relative_to(self.root).as_posix() for p in code]))
        return self.made[1]

    def build(self, text: str, code: list[str]) -> bytes:
        if self.only is not None:
            code = [c for c in code if not self.own(self.root / c)]
        scripts = [c for c in code if not c.endswith(".css")]
        main = [m for m in re.findall(r'<script type="module" src="([^"?]+)"', text) if m in scripts]
        text = re.sub(r'(<link rel="stylesheet" href="|<script type="module" src=")([^"?:]+)"', lambda m: f'{m[1]}{self.url(m[2])}"' if m[2] in code else m[0], text)
        first: dict = {}
        for m in main:
            self.needs(m, first)
        later = dict(first)
        features = [c for c in scripts if c.startswith("features/") and not c.startswith("features/_")]
        for f in features:
            self.needs(f, later)
        styles = [c for c in code if c.endswith(".css") and c.startswith("features/")]
        imports = json.dumps({"imports": {f"./{c}": f"./{self.url(c)}" for c in scripts}}, separators=(",", ":"))
        self.scripts = f"'self' blob: 'sha256-{base64.b64encode(hashlib.sha256(imports.encode()).digest()).decode()}'"      # for a Content-Security-Policy: no other script may run
        head = [f'<script type="importmap">{imports}</script>',
                *(f'<link rel="modulepreload" href="{self.url(c)}">' for c in first),
                *(f'<link rel="modulepreload" href="{self.url(c)}" fetchpriority="low">' for c in later if c not in first),
                *(f'<link rel="preload" as="fetch" href="{d}" crossorigin>' for d in self.data),
                *(f'<link rel="preload" as="style" href="{c}">' for c in styles)]
        at = text.find("<link")
        if at < 0 or "importmap" in text:
            return text.encode()
        return (text[:at] + "\n  ".join(head) + "\n  " + text[at:]).encode()


# ---------------------------------------------------------------- photos
class PhotoCache:
    """Copies of Immich's small pictures, so a page full of them doesn't ask Immich again. Nothing here decides who may see what:
    ask Photos.allowed first, every time. keep() throws away what may no longer be shown."""

    TYPES = {"image/webp": "webp", "image/jpeg": "jpg", "image/png": "png"}

    def __init__(self, folder: Path, limit: float = 2e9, days: float = 14):
        self.folder, self.limit, self.age = folder, limit, days * 86400

    def get(self, photo_id: str, size: str) -> tuple[bytes, str] | None:
        for kind, ext in self.TYPES.items():
            p = self.folder / f"{photo_id}.{size}.{ext}"
            try:
                if time.time() - p.stat().st_mtime < self.age:      # photos can be edited in Immich
                    return p.read_bytes(), kind
            except OSError:
                continue
        return None

    def put(self, photo_id: str, size: str, body: bytes, kind: str):
        ext = self.TYPES.get(kind.partition(";")[0].strip())
        if not ext:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self.folder / f"{photo_id}.{size}.{threading.get_ident()}.tmp"
            tmp.write_bytes(body)
            tmp.replace(self.folder / f"{photo_id}.{size}.{ext}")
        except OSError as e:        # a full disk must not cost the picture
            log.warning("photo cache: %s", e)

    def keep(self, allowed: set[str]):
        """Delete what is no longer allowed or too old, then the oldest until the rest fits."""
        files = []
        for p in self.folder.glob("*"):
            try:
                st = p.stat()
            except OSError:
                continue
            files.append((st.st_mtime, st.st_size, p, p.name.partition(".")[0] in allowed and time.time() - st.st_mtime < self.age and p.suffix != ".tmp"))
        total = sum(f[1] for f in files if f[3])
        for _, size, p, ok in sorted(files, key=lambda f: f[0]):
            if ok and total <= self.limit:
                continue
            p.unlink(missing_ok=True)
            total -= size if ok else 0
