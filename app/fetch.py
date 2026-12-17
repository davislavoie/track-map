"""Cached downloads from public data services.

get(url, ttl) returns bytes, from disk when fresh. If the service is down it returns the last good copy
(however old) and raises only when there is none. One request at a time per URL.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

import requests

CACHE = Path(os.getenv("CACHE_DIR", "./cache")) / "http"
HEADERS = {"User-Agent": "track-map/1.0 (self-hosted map)"}   # generic on purpose: no names or contact details
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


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
    with _guard:
        lock = _locks.setdefault(url, threading.Lock())
    with lock:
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
