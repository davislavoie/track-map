# track-map

Every GPS activity in one map: Garmin watch activities plus Strava/AllTrails GPX imports, read straight from
the `garmin_data` InfluxDB database. Tap a track for its stats, elevation/heart-rate/speed profile and heart
rate zones; switch to 3D to see it draped over the terrain, or fly along it.

Works on phone (bottom sheet) and desktop (side panel). Private over Tailscale: port 8090.

## Features
The layout: the panel on the left (F hides it, W makes it wide, or use the tab on its edge), round map buttons beside it, filter pills
along the top, **Create route** and **My routes** top right, and one **Map settings** card (the layers button) with picture tiles for
the map type, heatmap, snow, terrain and land layers.

- All tracks at once, colored by activity type: Ride, Run, Hike & walk, Ski, Water, Other
- Filters: type chips (click for only that type, Ctrl-click to add or remove, Shift-click for a range; taps toggle on a phone), year, search by name or place
- Tap a track: distance, moving and elapsed time, elevation, pace or speed, heart rate, calories, training effect
- Profile chart: drag along it and a dot follows on the map
- Where tracks overlap, a tap shows a list to pick from
- Base maps: **Winter** (bare trees on snow, see below), Satellite (Esri), and a quiet Topo with contours that follows light/dark mode
- **Tree gaps** layer: room to turn between evergreens and brush, from Vermont's 35 cm lidar
- Right-click, or press and hold on a phone: everything about that spot (slope, trees, snow, land, parking, and on a river or stream how high it runs now)
- Click a trail, ski run, river or stream: all of it lights up, with its length and climb (trails) or drop and live flow from the USGS gauge (water);
  with a mouse the line under the pointer glows first, so you can see what can be clicked
- Search finds places too: peaks, trails, ski lines, parking, ponds, coordinates
- **3D terrain** (AWS Terrain Tiles): right-drag or ctrl-drag on desktop, two fingers on a phone, to tilt and rotate
- **Fly through in 3D**: the camera follows the track
- **Photos** (optional, from [Immich](https://immich.app)): the ones taken during an activity show at the top of its panel, on the map and on its profile
- **Create route**: Start/End search, stops you can drag, follows trails and roads (BRouter) or goes straight; undo, reverse, out-and-back, a bottom bar with climb, time and steepness; My routes with outlines, undo for deletes; GPX in and out. Older notes: draw routes that follow trails and roads (BRouter) or go straight off-trail; climb, steepness, GPX in and out
- **Segments, Stats, Personal heatmap**: times over the same stretch, totals and goals, how often you passed each spot
- **Ski**: find new spots, snow depth, snowfall, forecasts, radar, wind, a snow report for any point, resorts with live reports and cams
- **Terrain and land layers**: slope angle, aspect, sun and shade by day and hour, tree openness, forest type, public land, trails,
  mapped ski lines, winter parking, wildlife areas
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

## Photos
```
python3 setup_photos.py       # asks for your Immich login, makes a key that can only view photos
```
A photo shows on an activity if it was taken while recording (± 2 minutes), within 750 m of where the track was at
that moment. It needs a location and a time zone, so screenshots and the like stay out. Matches update every 30 minutes.

**The map has no login, so anyone who can open it can see these photos.** Only matched photos are served, never the
rest of the library, but keep the map on a private network. To turn photos off, delete `secrets/immich-key`.

Photos and videos without a location still go on the activity they were taken during if they come from your own cameras
(`PHOTO_OWN_CAMERAS`, default `iPhone 14 Pro,X70`); their place is then worked out from the track.

To also show photos taken away from your tracks, put `PHOTO_SCOPE=all` in `.env`. That can include photos taken at home.

## Ski spot finder
The top of the Ski tab. `pipeline/spots.py` walks downhill from every point of northern Vermont and New Hampshire and keeps the lines
(120 m of drop or more) with skiable slopes and open enough trees. It never enters ski areas, land recorded as closed, deer
wintering areas, mapped cliffs or water. `app/features/spots.py` then scores them every half hour:

| Part | From |
|---|---|
| Terrain | vertical, tree openness, how much good ground lies around the line |
| Cover | snow depth (SNODAS corrected with stations, plus what fell since); trees need more than fields |
| New snow, wind shelter | hourly weather at that height; terrain shelter against the wind that moved the snow |
| Shade, short walk | winter sun on the slope; straight-line distance to likely winter parking |

*Today* uses the snow now, *After the storm* adds the next 48 hours, *Best terrain* ignores snow. Places near your own ski tracks,
private land and avalanche terrain are left out until you switch them on. "Near your tracks" is worked out on this machine.

How good is it? Lines it picks lie on mapped backcountry ski lines 1.3 times as often as on similar ground nearby. That narrows a
search; it doesn't prove a place. Tree openness is lidar in Vermont and a rough satellite estimate elsewhere. Deadfall, brush, small
cliffs, creeks, plowing and posted signs are not in the data. **It is not a safety check**: the avalanche notes are slope angles only.

## Powder stashes
`pipeline/powder_weather.py` reconstructs last winter (storms, snow by height, the wind that moved it) from HRRR, NOHRSC, SNODAS and
stations; `pipeline/powder_load.py` turns the drifting into a deposition grid; `pipeline/persist_*.py` look for snow that lasts longer
in spring than its height and sun explain, in Sentinel-2 springs since 2018. `pipeline/powder_stash.py` combines them with the terrain
(lee of the winds that really blew, skiable pitch, open trees, just below the upwind ridge, little sun, a windward slope feeding it)
into one 0-1 index: the **Powder stashes** layer and the **Powder** mode of the ski finder. The same slopes build wind slabs.

## Official backcountry zones
`app/features/zones.json`: 39 sanctioned zones and historic ski trails in Vermont and New Hampshire (Catamount Trail Association
chapters, Granite Backcountry Alliance, the National Forests, the state), facts from their official pages with the date checked,
lines from OpenStreetMap. They also serve as a yardstick for the finder: 26 of 34 have one of its lines, 18 in its top 1,000.

## The Winter map
Far out: one clear March day from Sentinel-2 (`pipeline/winter.py`). From zoom 13: leaf-off aerial photos, read live from the public files
of Vermont (2011-2015, 50 cm, flown with snow on the mountains) and New Hampshire (2015, 30 cm), and toned so bare woods read as snow
and evergreens stay dark. White means "no evergreens in the way", not "snow was measured here", and trees have grown or been cut since.
Tiles are cached in `GEO_DIR/winter` (up to `WINTER_CACHE_GB`, 12); `pipeline/winter_tiles.py` fills the hills ahead of time.

The look of the whole app is described in [docs/design.md](docs/design.md).

## Building the map data
The ski, terrain and land features need about 30 GB of public data in `GEO_DIR`, made once (hours, mostly downloads):
```
python pipeline/terrain.py                                          # heights, slope, wind shelter, horizon, sun
# then pipeline/land_*.py in the order given in pipeline/land_common.py
python pipeline/winter.py                                           # snow picture, 10 min
python pipeline/spots.py                                            # ski lines, ~8 min, needs a C compiler
python pipeline/routes_segments.py                                  # trail network for the planner
```
Snow and weather download themselves. Without `GEO_DIR` the rest of the map still works.

## Speed
Measured, not guessed: the server spends about 95% of its time in compiled libraries (GDAL, numpy, zlib, libjpeg), so a rewrite in
Rust or C++ would not be noticeable. What helps is caching (versioned files cached for good, ETags, compressed answers kept, a warm-up
after start, tiles made ahead), smaller tiles (colour-table PNGs) and fewer round trips. Plain http over Tailscale keeps browsers from
HTTP/2, brotli, service workers and your location dot; `tailscale serve` would turn those on (not done: it changes how the NUC is reached).

## Run
```
docker compose up -d --build          # joins the influx network to reach InfluxDB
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
| `IMMICH_URL` | `http://localhost:2283` | `http://host.docker.internal:2283` in Docker |
| `IMMICH_KEY_FILE` | `./secrets/immich-key` | `/secrets/immich-key` in Docker |
| `PHOTO_REFRESH_SECONDS` | `1800` | how often to re-read the photo list |
| `GEO_DIR` | `~/.cache/track-map-data` | public map data, rebuildable |
| `MAP_DATA` (in `.env`) | `~/.cache/track-map-data` | where that folder is on the host, for Docker; the maps refuse to start if it is missing |
| `DATA_DIR` | `./userdata` | your saved routes, segments and goals: back this up |
| `BROUTER_URL` | `http://localhost:17777` | `http://brouter:17777` in Docker |
| `PHOTO_CACHE_GB` | `2` | thumbnails kept on disk (private, only for allowed photos) |
| `WINTER_CACHE_GB` | `25` | Winter map tiles kept |
| `CACHE_DIR` | `./cache` | `/data/cache` in Docker |

After changing how activities are processed, bump `CACHE_VERSION` in `app/data.py` so the cache rebuilds.

## Map data
© OpenStreetMap contributors · OpenFreeMap · Esri World Imagery · AWS Terrain Tiles (Mapzen). In `static/vendor`: MapLibre GL JS and
maplibre-contour (BSD-3), Titillium Web (OFL).

Ski, terrain and land: USGS 3DEP and NRCan elevation · Vermont Center for Geographic Information and UVM Spatial Analysis Lab (lidar, land
cover, leaf-off photos) · Meta/WRI canopy height · Hansen/UMD forest loss · USGS NLCD and PAD-US · Copernicus Sentinel-2 · Vermont ANR · NH GRANIT (land, 2015 photos) ·
USDA Forest Service · NOAA SNODAS (NSIDC), NOHRSC, NBM, HRRR, MRMS · National Weather Service · ACIS and CoCoRaHS ·
[Open-Meteo](https://open-meteo.com/) (CC BY 4.0, free for non-commercial use) · Mount Washington Avalanche Center. Trails, parking and
routing data © OpenStreetMap contributors (ODbL), routed by [BRouter](https://github.com/abrensch/brouter) (MIT).

## Two maps from one app
`track-map` (port 8090) is the whole thing. `track-map-public` (port 8092) runs the same image with `PUBLIC=1`: the base map and ski
finder alone, with no activities, photos, routes, segments or stats, and no way to reach them. What it may show is an allow-list in
`app/mode.py`; `tests/test_public.py` fails if anything personal gets through. `docker compose up -d --build` updates both. It is not
ready for the internet yet: no rate limits, and some data licences still need checking.

What people see it called is one setting: `APP_NAME` in `.env`, then `docker compose up -d --build`. `CONTACT_URL` (mailto: or https:) is the
address on the public map's About page. Lines come off the public map with `spots/removed.json` in the map data folder:
`{"ids": ["..."], "areas": [[west, south, east, north]]}`. Visitor limits are in `app/guard.py`; behind a proxy set `CLIENT_IP_HEADER`, or
all visitors count as one.
