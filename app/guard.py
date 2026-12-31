"""For the public map: how much one visitor may ask for, and headers that tell browsers what the page may do.

Each visitor (an address; for IPv6 its /64) has a bucket per kind of request. It holds `burst` requests and refills at `rate` a second, so
quick panning is fine and a script that never stops is not. Counts are in memory, per process.
CLIENT_IP_HEADER names the header a proxy in front puts the visitor's address in. Leave it empty without a proxy: anybody can send a header.
"""
from __future__ import annotations

import ipaddress
import os
import re
import time

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

HEADER = os.getenv("CLIENT_IP_HEADER", "").strip()
# (pattern, kind, burst, rate): the first that matches counts
RULES = [
    (re.compile(r"/api/(gaps/|terrain/view/|terrain/sun/[^/]+/\d)"), "slow tiles", 400, 8),       # drawn from big files, some from far away
    (re.compile(r"/api/(here|spots|places|(land|snow|terrain|trees)/point|snow/days|land/trail|snow/ski|terrain/(horizon|viewpoints|sun/))"), "questions", 80, 2),
    (re.compile(r"/api/routes/(plan|import|export)"), "routing", 60, 1),   # BRouter work: a route being drawn asks often, a script must not
    (re.compile(r"/api/"), "the rest", 2500, 60),
]
SAFE = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin", "X-Frame-Options": "DENY",
        "Permissions-Policy": "geolocation=(self), camera=(), microphone=()",
        "Content-Security-Policy": "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'"}
MOST = 50_000       # buckets kept


def visitor(scope) -> str:
    ip = (HEADER and Headers(scope=scope).get(HEADER, "").split(",")[0].strip()) or (scope.get("client") or ("unknown",))[0]
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return "unknown"
    return str(a) if a.version == 4 else str(ipaddress.ip_network((a, 64), strict=False))


class Guard:
    def __init__(self, app, clock=time.monotonic):
        self.app, self.clock = app, clock
        self.left: dict[tuple, tuple[float, float]] = {}      # (visitor, kind) -> (requests left, when that was)

    def wait(self, who: str, path: str) -> float:
        """Seconds until this visitor may ask for this again; 0 means now, and counts it."""
        rule = next((r for r in RULES if r[0].match(path)), None)
        if not rule:
            return 0
        _, kind, burst, rate = rule
        now, key = self.clock(), (who, kind)
        left, at = self.left.get(key, (burst, now))
        left = min(burst, left + (now - at) * rate)
        ok = left >= 1
        if key not in self.left and len(self.left) >= MOST:
            self.tidy(now)
        self.left[key] = (left - ok, now)
        return 0 if ok else (1 - left) / rate

    def tidy(self, now: float):
        full = {kind: burst / rate for _, kind, burst, rate in RULES}
        self.left = {k: v for k, v in self.left.items() if now - v[1] < full[k[1]]}     # a refilled bucket says nothing
        for k in sorted(self.left, key=lambda k: self.left[k][1])[:max(0, len(self.left) - MOST * 9 // 10)]:
            del self.left[k]

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def headed(message):
            if message["type"] == "http.response.start":
                head = MutableHeaders(scope=message)
                for k, v in SAFE.items():
                    head.setdefault(k, v)
            await send(message)

        s = self.wait(visitor(scope), scope["path"])
        if s:
            r = JSONResponse({"detail": "Too many requests; try again in a moment"}, 429, {"Retry-After": str(int(s) + 1), "Cache-Control": "no-store"})
            return await r(scope, receive, headed)
        await self.app(scope, receive, headed)
