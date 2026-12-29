#!/bin/bash
# Build the map data for the area in app/area.py into a new folder, reusing what still holds from an older one (build_seed.py).
#   PY=~/Documents/track-map-project/build/venv/bin/python pipeline/build_area.sh OLD_DATA NEW_DATA
# Stop and start it whenever you like: finished steps leave a mark in NEW/build/, and the slow steps resume inside. OLD is only read.
set -u
OLD=$(readlink -f "$1"); NEW=$(readlink -m "$2"); PY=${PY:-python3}
cd "$(dirname "$0")/.." || exit 1
[ "$OLD" != "$NEW" ] || { echo "old and new are the same folder"; exit 1; }
[ -f "$OLD/grid/grid.json" ] || { echo "no map data in $OLD"; exit 1; }
B=$NEW/build; mkdir -p "$B"
exec 9>"$B/lock"; flock -n 9 || { echo "already running"; exit 1; }
export GEO_DIR=$NEW GDAL_CACHEMAX=200 PYTHONUNBUFFERED=1
say() { echo "$(date '+%a %H:%M') $*" | tee -a "$B/progress.log"; }

step() {   # step NAME TRIES command...   does nothing if it is already done
  local n=$1 tries=$2 t=$SECONDS i; shift 2
  [ -f "$B/$n.done" ] && return 0
  for i in $(seq "$tries"); do
    say "start $n (try $i)"
    if "$@" >>"$B/$n.log" 2>&1; then
      touch "$B/$n.done"; say "done  $n, $(( (SECONDS - t) / 60 )) min"; return 0
    fi
    say "FAILED $n: $(tail -1 "$B/$n.log" | cut -c1-200)"; [ "$i" = "$tries" ] || sleep $((i * 120))
  done
  return 1
}
must() { step "$@" || { say "STOPPED at $1"; exit 1; }; }
winters() { "$PY" -m "pipeline.$2" "$1" 2526 2425 2324 2223; }
spring() { "$PY" pipeline/persist_s2.py && "$PY" pipeline/persist_s2.py; }     # the second time only asks for what failed

must seed 1 "$PY" pipeline/build_seed.py "$OLD"
must terrain 2 "$PY" pipeline/terrain.py --workers 10
must vectors 5 "$PY" pipeline/land_vectors.py
must osm 3 "$PY" pipeline/land_osm.py
must lidar 4 "$PY" pipeline/land_lidar.py
must chm 4 "$PY" pipeline/land_chm.py
must s2 4 "$PY" pipeline/land_s2.py
must store 2 "$PY" pipeline/land_store.py
must openness 2 "$PY" pipeline/land_openness.py
must corridors 4 "$PY" pipeline/corridors.py
must winter 3 "$PY" pipeline/winter.py
# mostly waiting for other people's servers: side by side
step traces 3 "$PY" pipeline/winter_traces.py &
{ step weather 2 winters fetch powder_weather && step snodas 2 winters snodas powder_weather; } &
step spring 3 spring &
wait
for s in weather snodas spring; do [ -f "$B/$s.done" ] || { say "STOPPED at $s"; exit 1; }; done
must persist 2 "$PY" pipeline/persist_model.py
must weather-check 2 winters check powder_weather
must tables 2 winters tables powder_load
must storms 2 "$PY" -m pipeline.powder_load storms 2526
must load 2 "$PY" -m pipeline.powder_load grid
step load-stats 1 "$PY" -m pipeline.powder_load stats
must stash 2 "$PY" pipeline/powder_stash.py
must trees 2 "$PY" -m pipeline.tree_species build
must spots 2 "$PY" pipeline/spots.py
must spots-tops 2 "$PY" pipeline/spots.py tops
must spots-trees 2 "$PY" -m pipeline.tree_species spots
must spots-names 1 "$PY" pipeline/spot_names.py
say "LINES READY: everything but the winter photos"
must photos 3 "$PY" pipeline/winter_tiles.py
[ -f "$B/traces.done" ] || say "note: the ski traces layer is missing, run this again"
say "ALL DONE"
