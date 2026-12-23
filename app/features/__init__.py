"""Optional map features. Each module here may define:

  router                  a fastapi.APIRouter, mounted under /api
  async def background()  a loop started with the app (catch your own errors)

A feature that fails to import is logged and left out, so it can't take the map down.
"""
import importlib
import logging
import pkgutil

from ..mode import PUBLIC, SERVER

log = logging.getLogger("track-map")


def load() -> list:
    out = []
    for m in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if PUBLIC and m.name not in SERVER:
            continue
        try:
            out.append(importlib.import_module(f"{__name__}.{m.name}"))
        except Exception:
            log.exception("feature %s left out", m.name)
    return out
