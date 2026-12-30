"""Gridded snow data for the region, each layer kept as a small GeoTIFF in GEO_DIR/snow (500 m, EPSG:3857).

  snodas_depth, snodas_swe             NOAA SNODAS model analysis, daily 06Z, ~1 km          cm, mm of water
  obs_24h/48h/72h, obs_season          NOHRSC National Snowfall Analysis, 00/12Z, ~4 km      cm
  obs_day_YYYYMMDD                     the same analysis for one day (12Z to 12Z)            cm
  fc_24h/48h/72h                       NWS National Blend of Models (NBM), ~2.5 km           cm
  hrrr_24h/48h                         HRRR, a second opinion, 3 km                          cm
  obs6_/fc6_/hrrr6_YYYYMMDDHH          6 h slices ending then (analysis, NBM, HRRR) for the running total on the time slider   cm
  wind_sfc_HH, wind_ridge_HH           wind HH hours ahead: NBM 10 m, HRRR 850 hPa           m/s (bands u, v, gust)
  temp_HH                              2 m temperature HH hours ahead (HRRR), moved to our ground height   C

Every file carries valid_from, valid_to, issued and source as tags, so nothing is shown without its time.
"""
from __future__ import annotations

import gzip
import io
import logging
import math
import os
import re
import tarfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.io import MemoryFile
from rasterio.transform import Affine, array_bounds, from_origin
from rasterio.warp import reproject, transform as warp_points

from ..area import REGION
from ..fetch import HEADERS

log = logging.getLogger("track-map")
DIR = Path(os.getenv("SNOW_DIR") or Path(os.getenv("GEO_DIR") or Path(os.getenv("CACHE_DIR", "./cache")) / "geo") / "snow")
RES = 500
_R = 6378137.0


def merc(lon, lat):
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    return _R * np.radians(lon), _R * np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def _grid():
    x0, y0 = merc(REGION[0], REGION[1])
    x1, y1 = merc(REGION[2], REGION[3])
    left, top = math.floor(x0 / RES) * RES, math.ceil(y1 / RES) * RES
    return from_origin(left, top, RES, RES), (math.ceil((top - y0) / RES), math.ceil((x1 - left) / RES))


TRANSFORM, SHAPE = _grid()
_cache: dict[str, tuple] = {}
_lock = threading.Lock()


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def parse(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)


# ------------------------------------------------------------ store
def write(name: str, a: np.ndarray, **tags):
    a = np.atleast_3d(a.astype("float32")) if a.ndim == 2 else a.astype("float32").transpose(1, 2, 0)
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = DIR / f".{name}.{os.getpid()}-{threading.get_ident()}.tif"
    with rasterio.open(tmp, "w", driver="GTiff", width=SHAPE[1], height=SHAPE[0], count=a.shape[2], dtype="float32",
                       crs="EPSG:3857", transform=TRANSFORM, nodata=float("nan"), compress="deflate", predictor=3) as d:
        d.write(a.transpose(2, 0, 1))
        d.update_tags(**{k: str(v) for k, v in tags.items()})
    tmp.replace(DIR / f"{name}.tif")


def read(name: str):
    """(array [bands, rows, cols], tags), or None when that layer was never downloaded."""
    p = DIR / f"{name}.tif"
    try:
        m = p.stat().st_mtime_ns
    except OSError:
        with _lock:
            _cache.pop(name, None)
        return None
    with _lock:
        hit = _cache.get(name)
    if hit and hit[0] == m:
        return hit[1], hit[2]
    with rasterio.open(p) as d:
        a, tags = d.read(), d.tags()
    with _lock:
        _cache[name] = (m, a, tags)
    return a, tags


def tags(name: str) -> dict | None:
    r = read(name)
    return r[1] if r else None


def sample(name: str, lats, lons, band: int = 0) -> np.ndarray:
    """Values at points (NaN outside the region or where there is no data). Bilinear, except SNODAS: its own 1 km cell."""
    lats, lons = np.atleast_1d(np.asarray(lats, float)), np.atleast_1d(np.asarray(lons, float))
    r = read(name)
    if r is None:
        return np.full(lats.shape, np.nan)
    x, y = merc(lons, lats)
    return _pick(r[0][band], (x - TRANSFORM.c) / RES - .5, (TRANSFORM.f - y) / RES - .5, nearest=name.startswith("snodas"))


def _pick(a, c, r, nearest=False):
    h, w = a.shape
    ok = (c > -.5) & (c < w - .5) & (r > -.5) & (r < h - .5)
    c, r = np.clip(np.where(ok, c, 0), 0, w - 1), np.clip(np.where(ok, r, 0), 0, h - 1)
    if nearest:
        v = a[np.rint(r).astype(int), np.rint(c).astype(int)]
    else:
        c0, r0 = np.minimum(c.astype(int), w - 2), np.minimum(r.astype(int), h - 2)
        fc, fr = c - c0, r - r0
        v = (a[r0, c0] * (1 - fc) + a[r0, c0 + 1] * fc) * (1 - fr) + (a[r0 + 1, c0] * (1 - fc) + a[r0 + 1, c0 + 1] * fc) * fr
    return np.where(ok, v, np.nan)


def on_grid(name: str, transform: Affine, shape: tuple[int, int], band: int = 0) -> np.ndarray | None:
    """The layer resampled to any EPSG:3857 window (e.g. a block of GEO_DIR/grid)."""
    r = read(name)
    if r is None:
        return None
    out = np.full(shape, np.nan, "float32")
    reproject(r[0][band], out, src_transform=TRANSFORM, src_crs="EPSG:3857", dst_transform=transform, dst_crs="EPSG:3857",
              src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.nearest if name.startswith("snodas") else Resampling.bilinear)
    return out


def _to_grid(a, transform, crs, resampling=Resampling.bilinear):
    out = np.full(SHAPE, np.nan, "float32")
    reproject(a.astype("float32"), out, src_transform=transform, src_crs=crs, dst_transform=TRANSFORM, dst_crs="EPSG:3857",
              src_nodata=np.nan, dst_nodata=np.nan, resampling=resampling)
    return out


def _get(url, **kw):
    r = requests.get(url, headers={**HEADERS, **kw.pop("headers", {})}, timeout=kw.pop("timeout", 90), **kw)
    r.raise_for_status()
    return r


# ------------------------------------------------------------ SNODAS (NSIDC G02158)
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
SNODAS_URL = "https://noaadata.apps.nsidc.org/NOAA/G02158/masked/{0:%Y}/{0:%m}_{1}/SNODAS_{0:%Y%m%d}.tar"


def snodas_raw(day) -> dict:
    """{'depth': (mm, transform, valid), 'swe': ...} cut to the region, from one daily file."""
    t = tarfile.open(fileobj=io.BytesIO(_get(SNODAS_URL.format(day, MONTHS[day.month - 1]), timeout=180).content))
    members, out = {m.name: m for m in t}, {}
    for code, name in (("1036tS", "depth"), ("1034tS", "swe")):
        stem = next(n for n in members if code in n and n.endswith(".dat.gz"))[:-7]
        head = {}
        for line in gzip.decompress(t.extractfile(members[stem + ".txt.gz"]).read()).decode().splitlines():
            k, _, v = line.partition(":")
            head[k.strip()] = v.strip()
        if "1000" not in head["Data units"]:
            raise ValueError(f"SNODAS {name}: unexpected units {head['Data units']}")
        w, h = int(head["Number of columns"]), int(head["Number of rows"])
        a = np.frombuffer(gzip.decompress(t.extractfile(members[stem + ".dat.gz"]).read()), ">i2").reshape(h, w)
        res = (float(head["Maximum x-axis coordinate"]) - float(head["Minimum x-axis coordinate"])) / w
        left, top = float(head["Minimum x-axis coordinate"]), float(head["Maximum y-axis coordinate"])
        c0, c1 = int((REGION[0] - left) / res) - 3, int((REGION[2] - left) / res) + 4
        r0, r1 = int((top - REGION[3]) / res) - 3, int((top - REGION[1]) / res) + 4
        a = a[r0:r1, c0:c1].astype("float32")
        a[a < 0] = np.nan
        valid = datetime(*(int(head[f"Stop {k}"]) for k in ("year", "month", "day", "hour")), tzinfo=timezone.utc)
        out[name] = (a, from_origin(left + c0 * res, top - r0 * res, res, res), valid)
    return out


def update_snodas():
    now = datetime.now(timezone.utc)
    have = tags("snodas_depth")
    for back in range(6):
        day = now - timedelta(days=back)
        if have and have["valid_to"][:10] >= day.strftime("%Y-%m-%d"):
            return
        try:
            raw = snodas_raw(day)
        except requests.HTTPError as e:
            if e.response.status_code == 404:
                continue
            raise
        for name, scale in (("depth", .1), ("swe", 1)):
            a, tr, valid = raw[name]
            write(f"snodas_{name}", _to_grid(a * scale, tr, "EPSG:4326", Resampling.nearest), valid_from=iso(valid), valid_to=iso(valid),
                  issued=iso(valid), source="NOAA NOHRSC SNODAS via NSIDC (G02158)")
        return
    raise RuntimeError("no SNODAS file in the last 6 days")


# ------------------------------------------------------------ observed snowfall (NOHRSC National Snowfall Analysis v2)
NOHRSC = "https://www.nohrsc.noaa.gov/snowfall_v2/data/"
_T = "%Y%m%d%H"


def _nohrsc_file(fname: str, month: str) -> tuple[np.ndarray, str]:
    """Snowfall in cm on our grid, and when the file was made. NetCDF because it states its unit; the .tif (inches) doesn't."""
    r = _get(f"{NOHRSC}{month}/{fname}")
    DIR.mkdir(parents=True, exist_ok=True)
    p = DIR / f".{os.getpid()}-{threading.get_ident()}.nc"
    try:
        p.write_bytes(r.content)
        with rasterio.open(p) as d:
            if d.units[0] != "m":
                raise ValueError(f"NOHRSC: unexpected unit {d.units[0]}")
            a = d.read(1).astype("float32")
            a[a < 0] = np.nan
            return _to_grid(a * 100, d.transform, "EPSG:4326"), r.headers.get("Last-Modified", "")
    finally:
        p.unlink(missing_ok=True)


def update_snowfall():
    now = datetime.now(timezone.utc)
    files: dict[str, str] = {}
    for m in {now.strftime("%Y%m"), (now - timedelta(days=11)).strftime("%Y%m")}:
        try:
            for f in re.findall(r"sfav2_CONUS_[0-9a-z_]+\.nc", _get(f"{NOHRSC}{m}/").text):
                files[f] = m
        except requests.HTTPError as e:
            if e.response.status_code != 404:   # the first hours of a month have no folder yet
                raise
    src = "NWS NOHRSC National Gridded Snowfall Analysis v2"
    for h in (24, 48, 72):
        ends = sorted(f for f in files if re.fullmatch(rf"sfav2_CONUS_{h}h_\d{{10}}\.nc", f))
        if ends:
            _save_snowfall(f"obs_{h}h", ends[-1], files, h, src)
        if h == 72 and len(ends) > 1 and not (DIR / f"obs72prev_{ends[-2][16:26]}.tif").exists():
            # the one before too: the newest 72 h analysis often comes out before its last 6 h slice, and the slices are scaled to one
            _save_snowfall(f"obs72prev_{ends[-2][16:26]}", ends[-2], files, 72, src)
            prune("obs72prev_", {f"obs72prev_{ends[-2][16:26]}.tif"})
    season = sorted(f for f in files if re.fullmatch(r"sfav2_CONUS_\d{4}093012_to_\d{10}\.nc", f))
    if season:
        _save_snowfall("obs_season", season[-1], files, None, src)
    six = {re.findall(r"\d{10}", f)[0]: f for f in files if re.fullmatch(r"sfav2_CONUS_6h_\d{10}\.nc", f)}
    since = (now - timedelta(hours=SLICE_HOURS + 18)).strftime(_T)   # also covers the newest 72 h analysis, which the slices are scaled to
    want = {f"obs6_{t}.tif" for t in six if t >= since}
    for t in sorted(six):
        # later analyses revise the newest slices: fetch again for 12 h
        if t >= since and (not (DIR / f"obs6_{t}.tif").exists() or t >= (now - timedelta(hours=12)).strftime(_T)):
            _save_snowfall(f"obs6_{t}", six[t], files, 6, src)
    prune("obs6_", want)
    keep = set()
    for f in sorted(f for f in files if re.fullmatch(r"sfav2_CONUS_24h_\d{8}12\.nc", f))[-10:]:
        day = f[16:24]
        name = f"obs_day_{day}"
        keep.add(f"{name}.tif")
        # later observations revise the last couple of days
        if not (DIR / f"{name}.tif").exists() or (now.date() - datetime.strptime(day, "%Y%m%d").date()).days <= 2:
            _save_snowfall(name, f, files, 24, src)
    for p in DIR.glob("obs_day_*.tif"):
        if p.name not in keep:
            p.unlink()


SLICE_HOURS = 72   # how far back the running total on the time slider starts


def prune(prefix: str, keep: set[str]):
    """Delete the slices of one kind that are no longer wanted."""
    for p in DIR.glob(f"{prefix}*.tif"):
        if p.name not in keep:
            p.unlink(missing_ok=True)


def _save_snowfall(name, fname, files, hours, src):
    end = datetime.strptime(re.findall(r"\d{10}", fname)[-1], _T).replace(tzinfo=timezone.utc)
    start = end - timedelta(hours=hours) if hours else datetime.strptime(re.findall(r"\d{10}", fname)[0], _T).replace(tzinfo=timezone.utc)
    a, made = _nohrsc_file(fname, files[fname])
    write(name, a, valid_from=iso(start), valid_to=iso(end), issued=made, source=src)


# ------------------------------------------------------------ forecasts: single GRIB messages from NOAA's open data buckets
NBM = "https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.{0:%Y%m%d}/{0:%H}/core/blend.t{0:%H}z.core.f{1:03d}.co.grib2"
HRRR = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.{0:%Y%m%d}/conus/hrrr.t{0:%H}z.wrfsfcf{1:02d}.grib2"
WIND_HOURS = {"sfc": (0, 6, 12, 24, 36, 48), "ridge": (0, 6, 12, 24, 36)}   # HRRR ends at 48 h, up to 12 h after the run started
TEMP_HOURS = (0, 3, 6, 9, 12, 18, 24, 36, 48)   # temperature and the freezing line, from HRRR
LAPSE = 6.5e-3   # C per m


def messages(url: str, wanted: dict[str, str]) -> dict[str, tuple]:
    """Download only the named GRIB messages, using the .idx file. wanted: {key: regex on the index line}."""
    lines = _get(url + ".idx").text.strip().splitlines()
    out = {}
    for key, pat in wanted.items():
        i = next((i for i, l in enumerate(lines) if re.search(pat, l)), None)
        if i is None:
            raise ValueError(f"{pat} not in {url}.idx")
        a, b = int(lines[i].split(":")[1]), (int(lines[i + 1].split(":")[1]) - 1 if i + 1 < len(lines) else "")
        with MemoryFile(_get(url, headers={"Range": f"bytes={a}-{b}"}).content) as mf, mf.open() as d:
            v = d.read(1).astype("float32")
            v[v >= 9000] = np.nan
            out[key] = (v, d.transform, d.crs, d.tags(1).get("GRIB_UNIT", ""))
    return out


def latest_cycle(template: str, last_hour: int) -> datetime:
    t = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % 6)
    for _ in range(6):
        if requests.head(template.format(t, last_hour) + ".idx", headers=HEADERS, timeout=30).ok:
            return t
        t -= timedelta(hours=6)
    raise RuntimeError("no forecast run in the last 36 h")


def _start(cycle):
    """Forecast windows start at the last 6 h boundary, not at the model run (which can be hours old)."""
    now = datetime.now(timezone.utc)
    return max(0, int((now - cycle).total_seconds() // 21600) * 6)


def _uv(speed, direction):
    r = np.radians(direction)
    return -speed * np.sin(r), -speed * np.cos(r)


def update_nbm():
    c = latest_cycle(NBM, 84)
    s = _start(c)
    have = tags("fc_72h")
    if have and have["issued"] == iso(c) and have["valid_from"] == iso(c + timedelta(hours=s)) and any(DIR.glob("fc6_*.tif")):
        return
    src, total = "NWS National Blend of Models (NBM)", 0
    steps = range(s + 6 if s < 6 else s, s + 73, 6)   # plus the 6 h before the window, for when the analysis is late
    with ThreadPoolExecutor(4) as pool:
        parts = list(pool.map(lambda f: messages(NBM.format(c, f), {"s": rf":ASNOW:surface:{f - 6}-{f} hour acc fcst:$"})["s"], steps))
    made = set()
    for f, (v, tr, crs, unit) in zip(steps, parts):
        if unit != "[m]":
            raise ValueError(f"NBM snowfall unit {unit}")
        part = np.maximum(_to_grid(v * 100, tr, crs), 0)
        end = c + timedelta(hours=f)
        write(f"fc6_{end:%Y%m%d%H}", part, valid_from=iso(end - timedelta(hours=6)), valid_to=iso(end), issued=iso(c), source=src)
        made.add(f"fc6_{end:%Y%m%d%H}.tif")
        if f <= s:
            continue
        total = total + part
        if f - s in (24, 48, 72):
            write(f"fc_{f - s}h", total, valid_from=iso(c + timedelta(hours=s)), valid_to=iso(c + timedelta(hours=f)), issued=iso(c), source=src)
    prune("fc6_", made)
    for h in WIND_HOURS["sfc"]:
        f = s + h or 1   # there is no hour 0 in NBM
        m = messages(NBM.format(c, f), {"w": r":WIND:10 m above ground:\d+ hour fcst:$", "d": r":WDIR:10 m above ground:\d+ hour fcst:$",
                                        "g": r":GUST:10 m above ground:\d+ hour fcst:$"})
        u, v = _uv(m["w"][0], m["d"][0])
        tr, crs = m["w"][1:3]
        t = iso(c + timedelta(hours=f))
        write(f"wind_sfc_{h:02d}", np.stack([_to_grid(x, tr, crs) for x in (u, v, m["g"][0])]), valid_from=t, valid_to=t, issued=iso(c), source=src)


def hrrr_to_earth(u, v, lon):
    """HRRR winds follow its Lambert grid (lon0 -97.5, lat1 = lat2 = 38.5): turn them to true north."""
    a = np.radians((lon + 97.5) * math.sin(math.radians(38.5)))
    return u * np.cos(a) + v * np.sin(a), -u * np.sin(a) + v * np.cos(a)


def update_hrrr():
    c = latest_cycle(HRRR, 48)
    s = _start(c)
    have = tags("hrrr_48h")
    if have and have["issued"] == iso(c) and have["valid_from"] == iso(c + timedelta(hours=s)) and any(DIR.glob("hrrr6_*.tif")) and tags("temp_00") and tags("temp_00")["issued"] == iso(c):
        return
    src = "NOAA HRRR"

    def total(f):
        if f == 0:
            return 0
        v, tr, crs, unit = messages(HRRR.format(c, f), {"s": r":ASNOW:surface:0-\d+ (hour|day) acc fcst:"})["s"]
        if unit != "[m]":
            raise ValueError(f"HRRR snowfall unit {unit}")
        return _to_grid(v * 100, tr, crs)
    first = s - 6 if s >= 6 else s
    fs = list(range(first, 49, 6))
    with ThreadPoolExecutor(4) as pool:
        acc = dict(zip(fs, pool.map(total, fs)))   # running totals from the run's start, every 6 h
    made = set()
    for f in range(first + 6, 49, 6):
        end = c + timedelta(hours=f)
        write(f"hrrr6_{end:%Y%m%d%H}", np.maximum(acc[f] - acc[f - 6], 0), valid_from=iso(end - timedelta(hours=6)), valid_to=iso(end), issued=iso(c), source=src)
        made.add(f"hrrr6_{end:%Y%m%d%H}.tif")
    prune("hrrr6_", made)
    before = acc[s]
    for h in (24, 48):
        f = min(s + h, 48)   # the run ends at 48 h, so the second window can be shorter: valid_to says so
        write(f"hrrr_{h}h", np.maximum((acc[f] if f in acc else total(f)) - before, 0), valid_from=iso(c + timedelta(hours=s)), valid_to=iso(c + timedelta(hours=f)),
              issued=iso(c), source=src)
    lon = np.degrees((TRANSFORM.c + (np.arange(SHAPE[1]) + .5) * RES) / _R)[None, :]
    for h in WIND_HOURS["ridge"]:
        f = min(s + h, 48)
        m = messages(HRRR.format(c, f), {"u": ":UGRD:850 mb:", "v": ":VGRD:850 mb:"})
        u, v = hrrr_to_earth(_to_grid(*m["u"][:3]), _to_grid(*m["v"][:3]), lon)
        t = iso(c + timedelta(hours=f))
        write(f"wind_ridge_{h:02d}", np.stack([u, v, np.hypot(u, v)]), valid_from=t, valid_to=t, issued=iso(c), source=src + ", 850 hPa")
    # temperature near the ground, moved from HRRR's smooth terrain to ours (6.5 C per km): on a slope that decides rain or snow
    g = read("ground")
    model_h = _to_grid(*messages(HRRR.format(c, max(s, 1)), {"h": ":HGT:surface:"})["h"][:3])
    for h in TEMP_HOURS:
        f = min(s + h, 48)
        m = messages(HRRR.format(c, f), {"t": ":TMP:2 m above ground:"})["t"]
        temp = _to_grid(m[0] - (273.15 if "K" in m[3] else 0), m[1], m[2])   # GDAL normally hands GRIB temperatures over in C already
        if g is not None:
            temp = temp + LAPSE * (model_h - g[0][0])
        t = iso(c + timedelta(hours=f))
        write(f"temp_{h:02d}", temp, valid_from=t, valid_to=t, issued=iso(c), source=src + ", 2 m, moved to the real ground height")


# ------------------------------------------------------------ radar (NOAA MRMS: rate + surface precipitation type)
MRMS = "https://mrms.ncep.noaa.gov/2D/"
RADAR_DIR = Path(os.getenv("CACHE_DIR", "./cache")) / "snow-radar"
RAIN_FLAGS = (1, 6, 7, 10, 91, 96)
_radar_lock = threading.Lock()


MRMS_ARCHIVE = "https://mtarchive.geol.iastate.edu/{0:%Y/%m/%d}/mrms/ncep/{1}/{1}_00.00_{2}.grib2.gz"   # Iowa State keeps every MRMS file; NCEP ~27 h
RADAR_STEPS = ((6, 10), (24, 30), (72, 60))   # (hours back, minutes between frames): the loops offered on the page


def radar_wanted(t: datetime, last: datetime) -> bool:
    back = (last - t).total_seconds() / 3600
    return t == last or any(back <= h and t.minute % m == 0 and t.second == 0 for h, m in RADAR_STEPS)


def radar_frames(minutes=72 * 60, step=10) -> list[str]:
    """Download missing frames: every 10 min for 6 h, 30 min for 24 h, hourly for 72 h; their times (YYYYmmdd-HHMMSS), oldest first.
    What NCEP no longer lists comes from the Iowa State archive."""
    with _radar_lock:
        names = [set(re.findall(r"_(\d{8}-\d{6})\.grib2\.gz", _get(f"{MRMS}{p}/").text)) for p in ("PrecipFlag", "PrecipRate")]
        times = sorted(names[0] & names[1])
        if not times:
            raise RuntimeError("no radar frames listed")
        last = radar_time(times[-1])
        want = [t for t in times if radar_wanted(radar_time(t), last) and (last - radar_time(t)).total_seconds() <= minutes * 60]
        h = (last - timedelta(minutes=minutes)).replace(minute=0, second=0)   # older than NCEP's list: whole hours from the archive
        while h < radar_time(times[0]):
            if h >= last - timedelta(minutes=minutes):
                want.insert(0, h.strftime("%Y%m%d-%H%M%S"))
            h += timedelta(hours=1)
        want.sort()
        RADAR_DIR.mkdir(parents=True, exist_ok=True)

        def have(t):
            p = RADAR_DIR / f"{t}.npz"
            try:
                if not p.exists():
                    _radar_frame(t, p)
                return True
            except Exception as e:
                log.warning("radar frame %s: %s", t, e)
                return False
        with ThreadPoolExecutor(4) as pool:
            out = [t for t, ok in zip(want, pool.map(have, want)) if ok]
        for p in RADAR_DIR.glob("*.npz"):
            if p.stem not in out and (last - radar_time(p.stem)).total_seconds() > minutes * 60 + 2 * 3600:
                p.unlink()
        return out


def radar_on_disk(minutes=72 * 60 + 10) -> list[str]:
    """The frames already here that are still recent, oldest first."""
    now = datetime.now(timezone.utc)
    return sorted(p.stem for p in RADAR_DIR.glob("*.npz") if re.fullmatch(r"\d{8}-\d{6}", p.stem) and (now - radar_time(p.stem)).total_seconds() < minutes * 60)


def radar_time(t: str) -> datetime:
    return datetime.strptime(t, "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)


def _radar_frame(t: str, p: Path):
    a = {}
    for prod in ("PrecipFlag", "PrecipRate"):
        try:
            raw = gzip.decompress(_get(f"{MRMS}{prod}/MRMS_{prod}_00.00_{t}.grib2.gz").content)
        except requests.HTTPError:
            raw = gzip.decompress(_get(MRMS_ARCHIVE.format(radar_time(t), prod, t)).content)
        with MemoryFile(raw) as mf, mf.open() as d:
            w = rasterio.windows.from_bounds(REGION[0] - .05, REGION[1] - .05, REGION[2] + .05, REGION[3] + .05, d.transform).round_offsets().round_lengths()
            v = d.read(1, window=w)
            # the file declares an odd ellipsoid; its grid is plain lat/lon degrees
            a[prod] = _to_grid(v, d.window_transform(w), "EPSG:4326", Resampling.nearest)
    tmp = p.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, flag=np.nan_to_num(a["PrecipFlag"], nan=-3).astype("int16"), rate=np.nan_to_num(a["PrecipRate"], nan=-3).astype("float32"))
    tmp.replace(p)


def radar_read(t: str):
    with np.load(RADAR_FC / f"{t[3:]}.npz" if t.startswith("fc-") else RADAR_DIR / f"{t}.npz") as z:   # fc-: a forecast frame
        return z["flag"], z["rate"]


# ------------------------------------------------------------ forecast radar: what the models expect radar to show, next 72 h
# HRRR every hour to +48 h (3 km), then GFS every 3 h to +72 h (~25 km, blurry). Rain or snow rate in mm of water per hour and a snow
# flag, stored like the radar frames (flag 3 snow, 1 rain, 0 none) so they colour the same. Frames fc-YYYYmmdd-HHMMSS.
GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{0:%Y%m%d}/{0:%H}/atmos/gfs.t{0:%H}z.pgrb2.0p25.f{1:03d}"
RADAR_FC = RADAR_DIR / "forecast"
FC_HOURS = 72


def _fc_name(valid: datetime, run: datetime) -> str:
    return f"{valid:%Y%m%d-%H%M%S}-r{run:%d%H}"   # the run in the name: a newer run's frame for the same hour is a new picture


def _fc_save(name: str, rate_mm_h: np.ndarray, snow: np.ndarray):
    rate = np.nan_to_num(np.maximum(rate_mm_h, 0), nan=-3).astype("float32")
    flag = np.where(rate < 0, -3, np.where(rate >= .05, np.where(snow > .5, 3, 1), 0)).astype("int16")   # below .05 mm/h is model noise
    RADAR_FC.mkdir(parents=True, exist_ok=True)
    p = RADAR_FC / f"{name}.npz"
    tmp = p.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, flag=flag, rate=rate)
    tmp.replace(p)
    return p.stem


def update_radar_forecast() -> dict:
    """Download the newest runs' frames when they change; returns the frame list (also kept in RADAR_FC/frames.json)."""
    import json
    meta_p = RADAR_FC / "frames.json"
    try:
        meta = json.loads(meta_p.read_text())
    except (OSError, ValueError):
        meta = {}
    now = datetime.now(timezone.utc)
    c, g = latest_cycle(HRRR, 48), latest_cycle(GFS, FC_HOURS + 12)
    first = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    end = first + timedelta(hours=FC_HOURS - 1)
    if meta.get("hrrr") == iso(c) and meta.get("gfs") == iso(g) and meta.get("first") == iso(first):
        return meta
    frames = []

    def hrrr(f):
        name = _fc_name(c + timedelta(hours=f), c)
        if (RADAR_FC / f"{name}.npz").exists():
            return name   # same run, already here: the hourly move of the window costs nothing
        m = messages(HRRR.format(c, f), {"r": rf":PRATE:surface:{f} hour fcst:", "s": rf":CSNOW:surface:{f} hour fcst:"})
        r, s = m["r"], m["s"]
        return _fc_save(name, _to_grid(r[0] * 3600, r[1], r[2]), _to_grid(s[0], s[1], s[2], Resampling.nearest))
    hf = [f for f in range(1, 49) if first <= c + timedelta(hours=f) <= end]
    with ThreadPoolExecutor(4) as pool:
        frames += [{"id": f"fc-{t}", "time": iso(c + timedelta(hours=f)), "model": "HRRR", "run": iso(c)} for f, t in zip(hf, pool.map(hrrr, hf))]
    last = c + timedelta(hours=hf[-1]) if hf else first - timedelta(hours=1)

    def gfs(f):
        # GFS rates are averages since the last 6 h mark: the 3 h after it come out of the 6 h average and the 3 h one
        name = _fc_name(g + timedelta(hours=f), g)
        if (RADAR_FC / f"{name}.npz").exists():
            return name
        a6 = f - (6 if f % 6 == 0 else 3)
        m = messages(GFS.format(g, f), {"r": rf":PRATE:surface:{a6}-{f} hour ave fcst:", "s": rf":CSNOW:surface:{a6}-{f} hour ave fcst:"})
        r, sn = m["r"], m["s"]
        rate = r[0]
        if f % 6 == 0:
            r3 = messages(GFS.format(g, f - 3), {"r": rf":PRATE:surface:{f - 6}-{f - 3} hour ave fcst:"})["r"]
            rate = np.maximum(2 * r[0] - r3[0], 0)
        # GDAL already serves the GFS grid as -180..180 degrees
        return _fc_save(name, _to_grid(rate * 3600, r[1], "EPSG:4326"), _to_grid(sn[0], sn[1], "EPSG:4326", Resampling.nearest))
    gf = [f for f in range(3, FC_HOURS + 13, 3) if last < g + timedelta(hours=f) <= end + timedelta(hours=2)]
    with ThreadPoolExecutor(4) as pool:
        frames += [{"id": f"fc-{t}", "time": iso(g + timedelta(hours=f)), "model": "GFS", "run": iso(g)} for f, t in zip(gf, pool.map(gfs, gf))]
    keep = {f["id"][3:] + ".npz" for f in frames}
    for p in RADAR_FC.glob("*.npz"):
        if p.name not in keep:
            p.unlink(missing_ok=True)
    meta = {"hrrr": iso(c), "gfs": iso(g), "first": iso(first), "frames": frames}
    meta_p.write_text(json.dumps(meta))
    return meta
