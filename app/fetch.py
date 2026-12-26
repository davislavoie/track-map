"""Cached downloads from public data services.

get(url, ttl) returns bytes, from disk when fresh. If the service is down it returns the last good copy
(however old) and raises only when there is none. One request at a time per URL.
prune() deletes copies nobody has downloaded for a long time (main.py runs it daily).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import requests

from .mode import NAME

CACHE = Path(os.getenv("CACHE_DIR", "./cache")) / "http"
HEADERS = {"User-Agent": f"{re.sub('[^a-z0-9]+', '-', NAME.lower())}/1.0 (self-hosted map)"}   # generic on purpose: no names or contact details
_locks = [threading.Lock() for _ in range(64)]   # by hash of the URL: one download at a time per URL, without a lock per URL forever
KEEP_DAYS = 400                                   # longer than any ttl in use (365 days for snow-map tiles)


def _path(url: str) -> Path:
    return CACHE / hashlib.sha256(url.encode()).hexdigest()


def age(url: str) -> float | None:
    """Seconds since this URL was last downloaded, or None."""
    try:
        return time.time() - _path(url).stat().st_mtime
    except OSError:
        return None


def get(url: str, ttl: float, timeout: float = 30, headers: dict | None = None) -> bytes:
    p = _path(url)
    with _locks[int(p.name[:8], 16) % len(_locks)]:
        a = age(url)
        if a is not None and a < ttl:
            return p.read_bytes()
        try:
            r = requests.get(url, headers={**HEADERS, **(headers or {})}, timeout=timeout)
            r.raise_for_status()
        except requests.RequestException:
            if a is not None:
                return p.read_bytes()
            raise
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_bytes(r.content)
        tmp.replace(p)
        return r.content


def get_json(url: str, ttl: float, **kw):
    return json.loads(get(url, ttl, **kw))


def prune(keep_days: float = KEEP_DAYS) -> int:
    """Delete cached copies last downloaded more than keep_days ago. Returns how many."""
    old, gone = time.time() - keep_days * 86400, 0
    for f in CACHE.glob("*") if CACHE.exists() else ():
        try:
            if f.stat().st_mtime < old:
                f.unlink()
                gone += 1
        except OSError:
            pass
    return gone
