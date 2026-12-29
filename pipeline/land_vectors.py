"""Download the public vector layers (ArcGIS services) that cover REGION -> GEO_DIR/land/src/<name>.json.gz

Each file: {"source", "url", "fetched", "edited" (the service's own last edit date, if it gives one), "features"}.
"""
import datetime as dt
import gzip
import json
import sys
import time

import requests

from land_common import HEADERS, LAND, REGION

ANR = "https://anrmaps.vermont.gov/arcgis/rest/services/Open_Data/OPENDATA_ANR_"
EDW = "https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_"
USGS = "https://services.arcgis.com/v01gqwM5QqNysAAi/arcgis/rest/services/"
SOURCES = {   # name: (layer URL, credit, where)
    "vt_protected": ("https://services1.arcgis.com/BkFxaEFNwHqX3tAw/arcgis/rest/services/FS_VCGI_OPENDATA_Cadastral_PROTECTEDLND_poly_SP_v2/FeatureServer/0",
                     "Vermont Protected Lands Database, VCGI", "1=1"),
    "vt_anr_lands": (ANR + "CADASTRAL_SP_NOCACHE_v2/MapServer/39", "Vermont Agency of Natural Resources", "1=1"),
    "nh_conserved": ("https://nhgeodata.unh.edu/hosting/rest/services/Hosted/EC_Conservation/FeatureServer/6",
                     "NH Conservation and Public Lands, NH GRANIT", "1=1"),
    "padus_fee": (USGS + "Fee_Managers_PADUS/FeatureServer/0", "USGS PAD-US 4.1", "1=1"),
    "padus_all": (USGS + "Manager_Name_PADUS/FeatureServer/0", "USGS PAD-US 4.1", "1=1"),
    # the Bicknell's thrush layer (ECOLOGIC .../176) is listed but returns no features (checked 2026-12)
    "vt_deer": (ANR + "ECOLOGIC_SP_NOCACHE_v1/MapServer/171", "Vermont Fish & Wildlife", "1=1"),
    "vt_natural_areas": (ANR + "ECOLOGIC_SP_NOCACHE_v1/MapServer/187", "Vermont Forests, Parks & Recreation", "1=1"),
    "vt_natcom": (ANR + "ECOLOGIC_SP_NOCACHE_v1/MapServer/164", "Vermont ANR natural communities", "1=1"),
    "vt_parking": (ANR + "TOURISM_SP_NOCACHE_v2/MapServer/23", "Vermont ANR", "1=1"),
    "vt_recsites": (ANR + "TOURISM_SP_NOCACHE_v2/MapServer/162", "Vermont ANR", "1=1"),
    "vt_trails": (ANR + "TOURISM_SP_NOCACHE_v2/MapServer/160", "Vermont Forests, Parks & Recreation", "1=1"),
    "vt_ski_lease": (ANR + "TOURISM_SP_NOCACHE_v2/MapServer/173", "Vermont Forests, Parks & Recreation", "1=1"),
    "vt_ski_developed": (ANR + "TOURISM_SP_NOCACHE_v2/MapServer/172", "Vermont Forests, Parks & Recreation", "1=1"),
    "usfs_trails": (EDW + "TrailNFSPublish_01/MapServer/0", "USDA Forest Service", "1=1"),
    "usfs_wilderness": (EDW + "Wilderness_01/MapServer/0", "USDA Forest Service", "1=1"),
    "usfs_recsites": (EDW + "InfraRecreationSites_01/MapServer/0", "USDA Forest Service", "1=1"),
    "usfs_recopp": (EDW + "RecreationOpportunities_01/MapServer/0", "USDA Forest Service", "1=1"),
    "usfs_harvest": (EDW + "TimberHarvest_01/MapServer/0", "USDA Forest Service", "1=1"),
    "vt_roads": ("https://services1.arcgis.com/BkFxaEFNwHqX3tAw/arcgis/rest/services/FS_VCGI_OPENDATA_Emergency_RoadCenterLine_line_SP_v1_VIEW/FeatureServer/0",
                 "VT E911 road centerlines, VCGI", "1=1", "PRIMARYNAME,AOTCLASS,RTNUMBER"),
    "nh_roads": ("https://nhgeodata.unh.edu/hosting/rest/services/Hosted/TN_RoadsForDOTViewer/FeatureServer/0", "NHDOT public roads, NH GRANIT", "1=1",
                 "street,legis_class,winter_maint,plow_level,summer_maintenance,jurisdiction_descr,surf_type"),
}


def ask(url, **params):
    for wait in (2, 8, 30, 0):
        try:
            r = requests.post(url, data={"f": "json", **params}, headers=HEADERS, timeout=180)
            r.raise_for_status()
            j = r.json()
            if "error" not in j:
                return j
            err = j["error"]
        except (requests.RequestException, ValueError) as e:
            err = e
        if wait:
            time.sleep(wait)
    raise RuntimeError(f"{url}: {err}")


def download(name):
    url, credit, where, *only = SOURCES[name]
    out = LAND / "src" / f"{name}.json.gz"
    if out.exists():
        return print(name, "already here")
    meta = ask(url)
    edited = (meta.get("editingInfo") or {}).get("dataLastEditDate")
    q = dict(where=where, geometry=",".join(map(str, REGION)), geometryType="esriGeometryEnvelope", inSR=4326,
             spatialRel="esriSpatialRelIntersects")
    ids = sorted(ask(url + "/query", returnIdsOnly="true", **q).get("objectIds") or [])
    feats, step = [], 1000 if only else 200
    i = 0
    while i < len(ids):
        try:
            j = ask(url + "/query", objectIds=",".join(map(str, ids[i:i + step])), outFields=only[0] if only else "*", outSR=4326,
                    geometryPrecision=6, **{"f": "geojson"})
        except RuntimeError:
            if step <= 10:
                raise
            step //= 4   # answer too big: ask for less
            continue
        feats += j["features"]
        i += step
        time.sleep(.2)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = {"source": credit, "url": url, "fetched": dt.date.today().isoformat(),
           "edited": dt.datetime.fromtimestamp(edited / 1000, dt.UTC).date().isoformat() if edited else None, "features": feats}
    tmp = out.with_suffix(".part")
    tmp.write_bytes(gzip.compress(json.dumps(doc).encode(), 5))
    tmp.replace(out)
    print(f"{name}: {len(feats)} of {len(ids)} features, edited {doc['edited']}, {out.stat().st_size / 1e6:.1f} MB", flush=True)


if __name__ == "__main__":
    bad = []
    for n in sys.argv[1:] or SOURCES:
        try:
            download(n)
        except Exception as e:
            bad.append(n)
            print(n, "FAILED", e, flush=True)
    if bad:
        sys.exit(f"{len(bad)} layers failed, run again: {', '.join(bad)}")
