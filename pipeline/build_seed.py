"""Start a new map data folder from an older one whose area ended further north: copy the downloads and finished blocks that still hold.

  GEO_DIR=NEW python pipeline/build_seed.py OLD        (pipeline/build_area.sh does this)

The grid keeps its top left corner when the area grows south, so blocks counted from there stay right. What touched the old southern
edge was cut off there and is left out, to be made again. OLD is only read.
"""
import json
import shutil
import sys
from pathlib import Path

import rasterio
from rasterio.warp import transform_bounds

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import terrain_grid  # noqa: E402
from app.features import winter as w  # noqa: E402
from land_common import GEO  # noqa: E402

WHOLE = ("src", "routes", "traces/raw", "terrain/src", "land/osm", "land/lidar_tiles", "land/corridor_blocks", "land/winter", "winter/3", "winter/4", "winter/gaps1")


def main(old: Path):
    assert old.resolve() != GEO.resolve(), "old and new are the same folder"
    a, b = json.loads((old / "grid/grid.json").read_text()), terrain_grid.spec()
    assert a["transform"] == b["transform"] and a["width"] == b["width"] and a["height"] <= b["height"], "only an area that grew south can reuse blocks"
    south = w.lonlat_box(a["bounds"])[1]
    for d in WHOLE:
        shutil.copytree(old / d, GEO / d, dirs_exist_ok=True)
    (GEO / "land/s2").mkdir(parents=True, exist_ok=True)
    for f in (old / "land/s2").glob("*.tif"):                      # not scenes.json: the list of scenes depends on the area
        shutil.copy2(f, GEO / "land/s2")
    for f in (old / "powder/wx").glob("*/asos_*.csv"):
        (GEO / "powder/wx" / f.parent.name).mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, GEO / "powder/wx" / f.parent.name)
    if (old / "snow/validate.json").exists():
        (GEO / "snow").mkdir(exist_ok=True)
        shutil.copy2(old / "snow/validate.json", GEO / "snow")

    n = 0
    for name, unit, size in (("land/lidar_tiles/*.npz", 1, 1024), ("land/corridor_blocks/*.npy", 100, 100)):    # named by grid row / by block row
        for f in GEO.glob(name):
            if int(f.stem.split("_")[0]) * unit + size > a["height"]:
                f.unlink()
                n += 1
    print(n, "blocks at the old edge dropped")
    n = 0
    for p in (GEO / "winter").glob("*/*/*/*.*"):
        if w.lonlat_box(w.tile_box(int(p.parts[-3]), int(p.parts[-2]), int(p.stem)))[1] < south + .05:
            p.unlink()
            n += 1
    print(n, "winter tiles at the old edge dropped")
    keep = []
    (GEO / "powder/persist").mkdir(parents=True, exist_ok=True)
    for p in (old / "powder/persist").glob("melt_*.tif"):          # spring melt per satellite tile: which ground is high was only known north of the old edge
        high = p.with_name(p.name.replace("melt_", "high_"))
        with rasterio.open(p) as d:
            if transform_bounds(d.crs, 4326, *d.bounds)[1] > south + .02:
                shutil.copy2(p, GEO / "powder/persist")
                shutil.copy2(high, GEO / "powder/persist")
                keep.append(p.stem[5:])
    print("spring melt kept for tiles", sorted(keep))
    (GEO / "grid").mkdir(exist_ok=True)
    (GEO / "grid/grid.json").write_text(json.dumps(b))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
