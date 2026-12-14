# track-map

Every GPS activity in one map: Garmin watch activities plus Strava/AllTrails GPX imports, read straight from
the `garmin_data` InfluxDB database. Tap a track for its stats, elevation/heart-rate/speed profile and heart
rate zones; switch to 3D to see it draped over the terrain, or fly along it.

Works on phone (bottom sheet) and desktop (side panel). Private over Tailscale: `http://nuc12:8090`.

## Features
- All tracks at once, colored by activity type: Ride, Run, Hike & walk, Ski, Water, Other
- Filters: type chips (click to toggle, double-click for only that type), year, search by name or place
- Tap a track: distance, moving and elapsed time, elevation, pace or speed, heart rate, calories, training effect
- Profile chart: drag along it and a dot follows on the map
- Where tracks overlap, a tap shows a list to pick from
- Base maps: Topo (OpenTopoMap), Satellite (Esri), Streets (OpenFreeMap; follows light/dark mode)
- **3D terrain** (AWS Terrain Tiles): right-drag or ctrl-drag on desktop, two fingers on a phone, to tilt and rotate
- **Fly through in 3D**: the camera follows the track
- Miles or km; links to an activity (`#/a/<id>`) work and the back button works on phones

## How it works
```
InfluxDB garmin_data ──> app/data.py ──> /api/activities          list + simplified tracks (~110 KB gzipped)
  ActivityGPS (points)                   /api/activities/{id}     one track at full detail (≤ 4000 points)
  ActivitySummary (stats)
```
- Each activity is read once and cached in `/data/cache` (a Docker volume). New activities are picked up every
  10 minutes, so whatever garmin-fetch-data or `GPX_ingest` writes shows up on its own.
- Garmin's own numbers win. GPX imports get stats calculated from their points: distance, moving time
  (moving above 0.4 m/s), elevation gain with a 4 m threshold to ignore GPS jitter, and 98th-percentile max speed.
- Duplicates (the same outing imported twice: starts within 2 minutes, distance within 3%) are shown once,
  preferring the Garmin copy.
- GPX imports' names come from the `ActivitySelector` tag. Their type comes from the summary, or is guessed
  from the name ("skin" means ski, "jog" means run) and then from speed.
- Front end: plain HTML/CSS/JS with MapLibre GL v6 kept in `static/vendor`. No build step.

## Run
```
docker compose up -d --build          # joins the sunset-code_default network to reach InfluxDB
```
Development:
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest httpx
INFLUX_URL=http://localhost:8086 .venv/bin/uvicorn app.main:app --reload --port 8091
.venv/bin/python -m pytest -q
```

| Env | Default | |
|---|---|---|
| `INFLUX_URL` | `http://localhost:8086` | `http://influxdb:8086` in Docker |
| `INFLUX_DB` | `garmin_data` | |
| `REFRESH_SECONDS` | `600` | how often to check for new activities |
| `CACHE_DIR` | `./cache` | `/data/cache` in Docker |

After changing how activities are processed, bump `CACHE_VERSION` in `app/data.py` so the cache rebuilds.

## Map data
© OpenStreetMap contributors · OpenTopoMap (CC-BY-SA) · Esri World Imagery · OpenFreeMap · AWS Terrain Tiles
(Mapzen). MapLibre GL JS is BSD-3 (`static/vendor/MAPLIBRE-LICENSE.txt`).
