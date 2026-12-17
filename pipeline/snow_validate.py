"""How good are the snow sources? Compares SNODAS with every station that reported depth, and tests correcting it
with the stations around (leave one out). Prints a table; writes GEO_DIR/snow/validate.json so it can be re-tuned offline.

  GEO_DIR=... python -m pipeline.snow_validate 2026-01-10 2026-02-10 ...
"""
import json
import sys
from datetime import date, datetime

import numpy as np

from app.features import _snow_grids as g
from app.features import _snow_obs as obs


def collect(day: date) -> list:
    a, tr, _ = g.snodas_raw(datetime(day.year, day.month, day.day))["depth"]
    out = []
    for s in obs.stations(day, 1):
        if s["depth_cm"] is not None and s["elev"] is not None:
            c, r = ~tr * (s["lon"], s["lat"])
            out.append([s["lat"], s["lon"], s["elev"], s["depth_cm"], float(a[int(r), int(c)]) / 10, s["name"]])
    return [x for x in out if np.isfinite(x[4])]


if __name__ == "__main__":
    cache = g.DIR / "validate.json"
    db = json.loads(cache.read_text()) if cache.exists() else {}
    for d in sys.argv[1:]:
        db.setdefault(d, None)
        db[d] = db[d] or collect(date.fromisoformat(d))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(db))
    err = {"all": ([], []), "above 600 m": ([], []), "above 1100 m": ([], [])}
    for d, rows in sorted(db.items()):
        lat, lon, ele, dep, sno = (np.array([r[i] for r in rows], float) for i in range(5))
        est = np.empty(len(rows))
        for i in range(len(rows)):
            k = np.arange(len(rows)) != i
            est[i] = obs.correct(lat[i:i + 1], lon[i:i + 1], ele[i:i + 1], sno[i:i + 1], lat[k], lon[k], ele[k], dep[k], sno[k])[0]
        for name, z in (("all", -1), ("above 600 m", 600), ("above 1100 m", 1100)):
            m = ele > z
            err[name][0].extend(sno[m] - dep[m])
            err[name][1].extend(est[m] - dep[m])
        top = ", ".join(f"{r[5].title()} {r[3]:.0f} cm (SNODAS {r[4]:.0f}, corrected {e:.0f})" for r, e in zip(rows, est) if r[2] > 1100)
        print(f"{d}: {len(rows)} stations, mean depth {dep.mean():.1f} cm; {top}")
    for name, (a, b) in err.items():
        a, b = np.array(a), np.array(b)
        if len(a):
            print(f"{name}: n={len(a)}  SNODAS bias {a.mean():+.1f} MAE {np.abs(a).mean():.1f} cm | corrected bias {b.mean():+.1f} MAE {np.abs(b).mean():.1f} cm")
