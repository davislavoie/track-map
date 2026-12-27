"""Public land, parking, trails, pistes, roads, hazards -> GEO_DIR/land/land.sqlite, and these rasters on the grid:

  grid/access.tif            1 public, open  2 private or conserved with public access  3 restricted, closed or no public access
                             on record  4 private or unknown (0 outside VT/NH/NY/ME)
  grid/land_type.tif         1 national forest/federal  2 state forest or park  3 wildlife area/refuge  4 town  5 conservation group  6 private with easement
  grid/road_distance.tif     metres (on the ground, straight line) to the nearest public road that is ploughed as far as the records say
  grid/parking_distance.tif  metres to the nearest plausible winter parking
  grid/land_flags.tif        bits: 1 ski resort area  2 on a mapped piste or lift  4 on mapped backcountry/glade skiing  8 deer wintering area
                             16 water  32 cliff within 15 m  64 marked trail within 15 m  128 designated natural area

Table feat(id, layer, kind, name, attrs JSON, wkb) with geometries in EPSG:3857 and an R*Tree `box`; table meta(key, value JSON).
"""
import datetime as dt
import gzip
import json
import math
import pickle
import sqlite3
import sys

import numpy as np
import rasterio
import shapely
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.windows import Window
from scipy.ndimage import distance_transform_edt
from shapely.geometry import shape

from land_common import GRID, LAND, REGION, create, finish, grid

TF = Transformer.from_crs(4326, 3857, always_xy=True)
K = math.cos(math.radians(44.4))   # ground metres per EPSG:3857 metre, near enough for buffers
MET = {}


def merc(g):
    return shapely.transform(g, lambda a: np.column_stack(TF.transform(a[:, 0], a[:, 1])))


def src(name, keep=lambda p: True):
    d = json.loads(gzip.decompress((LAND / "src" / f"{name}.json.gz").read_bytes()))
    MET[name] = {"source": d["source"], "url": d["url"], "fetched": d["fetched"], "vintage": d["edited"] or f"as served {d['fetched']}", "features": len(d["features"])}
    for f in d["features"]:
        if keep(f["properties"]) and f.get("geometry") and f["geometry"].get("coordinates"):
            g = shape(f["geometry"])
            if not g.is_valid:
                g = shapely.make_valid(g, method="structure", keep_collapsed=False)
            if not g.is_empty:
                yield f["properties"], merc(g)


def txt(v):
    v = str(v or "").strip().lstrip("\b")
    return "" if v in ("None", "<Null>", "N/A") else v


def title(s):
    """The services shout; keep short acronyms."""
    s = txt(s)
    s = " ".join(w if w in ("WMA", "VAST", "USFS", "NHDOT", "II", "III", "IV") or (not w.isupper()) else w.capitalize() for w in s.split())
    return s.replace(" And ", " and ").replace(" Of ", " of ")


# ------------------------------------------------------------ whose land
PUBLIC_OPEN, PUBLIC_ACCESS, RESTRICTED, UNKNOWN = 1, 2, 3, 4
OVERLAY = {"RNA", "SDNA", "NWA", "RCE"}   # designations on top of an owner: a note, not a different owner


def vermont():
    codes = json.loads((LAND / "src" / "vt_protected.domains.json").read_text())
    for p, g in src("vt_protected"):
        agency, fee, code = txt(p["PAGENCY1"]), p["PTYPE1"] == "FEE_OWN", txt(p["PUBACCESS"])
        public = agency[:1] in "235" and bool(agency)
        des, name = txt(p["DESIGNAT"]), title(p["NAME"])
        if agency.startswith("200003305") or agency.startswith("30000490"):
            cls, des, name = RESTRICTED, "MIL", name.replace("Ng Ts ", "") + " (National Guard, closed)"
        elif agency == "2000032000" and fee:
            cls = PUBLIC_OPEN   # national forest, wilderness included: open to people on foot and skis
        elif code == "1":
            cls = PUBLIC_OPEN if public and fee else PUBLIC_ACCESS
        else:
            cls = {"2": PUBLIC_ACCESS, "3": RESTRICTED, "4": RESTRICTED}.get(code, UNKNOWN)
        typ = (6 if not fee else 3 if des in ("WMA", "NWR") else 1 if agency[:1] == "2" else 2 if agency[:1] == "3" else 4 if agency[:1] == "5" else 5)
        yield dict(kind=des or ("FEE" if fee else "EASEMENT"), name=name or "Conserved land", geom=g, cls=cls, typ=typ, fee=fee, overlay=des in OVERLAY,
                   attrs={"holder": title(codes["PAGENCY1"].get(agency, "")), "interest": codes["PTYPE1"].get(p["PTYPE1"], ""),
                          "designation": codes["DESIGNAT"].get(des, "Military" if des == "MIL" else ""), "access_note": codes["PUBACCESS"].get(code, "Access not recorded"),
                          "src": "vt_protected"})


def new_hampshire():
    notes = {1: "Public access allowed (minor restrictions may apply)", 2: "Access restricted to certain areas, times or members", 3: "Public access not allowed",
             4: "Access unknown", 5: "Owner did not answer the access survey"}
    kinds = {"FO": "Fee ownership", "CE": "Conservation easement", "DR": "Deed restriction", "SA": "Set-aside", "AR": "Agricultural restriction", "SE": "Scenic easement",
             "RW": "Right of way", "FE": "Flowage easement", "PE": "Protective easement"}
    who = {1: "Town or county", 2: "Federal", 3: "State of New Hampshire", 4: "Other public body", 5: "Private or conservation group"}
    for p, g in src("nh_conserved"):
        fee = p["pptype"] == "FO"
        name = title(p["name"]) or title(p["p_name"]) or "Conserved land"
        nf = "NATIONAL FOREST" in f"{p['name']} {p['p_name']} {p['namealt']}".upper()
        own, code = p["ownertype"], p["access"]
        public = own in (1, 2, 3, 4)
        cls = PUBLIC_OPEN if fee and (nf or (code == 1 and public)) else {1: PUBLIC_ACCESS, 2: RESTRICTED, 3: RESTRICTED}.get(code, UNKNOWN)
        up = name.upper()
        typ = 6 if not fee else 3 if "WMA" in up or "WILDLIFE" in up else {1: 4, 2: 1, 3: 2, 4: 4}.get(own, 5)
        yield dict(kind="NF" if nf else p["pptype"], name="White Mountain National Forest" if nf and "WHITE" in f"{p['name']} {p['p_name']}".upper() else name, geom=g, cls=cls, typ=typ, fee=fee, overlay=False,
                   attrs={"holder": who.get(p["ppagentype"], ""), "interest": kinds.get(p["pptype"], p["pptype"]), "designation": "National Forest" if nf else "",
                          "access_note": "National forest: open to people on foot and skis" if nf and fee else notes.get(code, "Access not recorded"), "src": "nh_conserved"})


def padus():
    """New York and Maine; VT and NH have better state data."""
    notes = {"OA": "Open access", "RA": "Restricted access (permit, season or hours)", "XA": "Closed to the public", "UK": "Access unknown"}
    for p, g in src("padus_all", lambda p: p["State_Nm"] in ("NY", "ME") and p["FeatClass"] in ("Fee", "Easement")):
        fee, own = p["FeatClass"] == "Fee", p["Mang_Type"]
        own = p["Own_Type"] if own == "UNK" else own
        public = own in ("FED", "STAT", "LOC", "DIST")
        cls = {"OA": PUBLIC_OPEN if fee and public else PUBLIC_ACCESS, "RA": RESTRICTED, "XA": RESTRICTED}.get(p["Pub_Access"], UNKNOWN)
        typ = 6 if not fee else {"FED": 1, "STAT": 2, "LOC": 4, "DIST": 4}.get(own, 5)
        yield dict(kind=p["Des_Tp"], name=title(p["Unit_Nm"]) or "Protected land", geom=g, cls=cls, typ=typ, fee=fee, overlay=False,
                   attrs={"holder": title(p["Loc_Mang"] if txt(p["Loc_Mang"]) else p["Mang_Name"]), "interest": p["FeatClass"], "designation": title(p["Loc_Ds"]),
                          "access_note": notes.get(p["Pub_Access"], ""), "src": "padus_all"})


# ------------------------------------------------------------ OpenStreetMap
ROADS = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street"}
NO = {"no", "private", "customers", "permit", "residents", "employees", "staff", "members"}


def winter_closed(t):
    cond = (t.get("motor_vehicle:conditional", "") + t.get("access:conditional", "")).lower()
    return (t.get("winter_service") == "no" or t.get("snowplowing") == "no" or ("no @" in cond and any(m in cond for m in ("nov", "dec", "winter", "snow")))
            or t.get("seasonal", "") in ("summer", "spring;summer;autumn", "summer/autumn"))


def osm(add):
    d = pickle.load(open(LAND / "osm.pkl", "rb"))
    MET["osm"] = {"source": "© OpenStreetMap contributors (ODbL), Geofabrik extracts", "url": "https://download.geofabrik.de", "fetched": min(d["dates"].values()),
                  "vintage": min(d["dates"].values()), "features": len(d["features"])}
    ref = lambda k, i: {"osm": f"{ {'n': 'node', 'w': 'way', 'r': 'relation'}[k]}/{i}", "src": "osm"}
    for k, i, t, g in d["features"]:
        g, name, hw, pt = merc(g), t.get("name") or t.get("piste:name") or "", t.get("highway"), t.get("piste:type", "")
        a = ref(k, i)
        if t.get("type") == "route":
            kind = {"ski": "ski", "piste": "ski", "snowmobile": "snowmobile"}.get(t.get("route"), "hiking")
            add("route", "catamount" if "catamount trail" in name.lower() else kind, name, g, {**a, "ref": t.get("ref"), "operator": t.get("operator"), "network": t.get("network")})
            continue
        area = "Polygon" in g.geom_type
        if t.get("landuse") == "winter_sports" and area:
            add("resort", "resort", name, g, a)
        if "aerialway" in t and not area and t["aerialway"] not in ("zip_line", "goods", "pylon", "station"):
            add("piste", "lift", name, g, {**a, "type": t["aerialway"]})
        if pt or t.get("gladed") == "yes":
            back = t.get("piste:grooming") == "backcountry"
            kind = ("glade" if t.get("gladed") == "yes" else "skitour" if "skitour" in pt or (back and "downhill" in pt) else "downhill" if "downhill" in pt
                    else "nordic" if "nordic" in pt else "backcountry" if back else None)
            if kind and (not area or kind in ("downhill", "glade", "skitour")):
                add("piste", kind, name, g, {**a, "difficulty": t.get("piste:difficulty"), "grooming": t.get("piste:grooming"), "access": t.get("access")})
        if hw and not area and k == "w":
            if hw in ROADS:
                add("road", "closed_winter" if winter_closed(t) else "road", name or t.get("ref", ""), g, {**a, "class": hw, "access": t.get("access")})
            elif hw in ("path", "track", "bridleway", "steps") or (hw == "footway" and t.get("footway") not in ("sidewalk", "crossing", "traffic_island", "link")):
                add("trail", hw, name, g, {**a, "access": t.get("access") or t.get("foot"), "operator": t.get("operator"), "ski": t.get("ski"), "snowmobile": t.get("snowmobile")})
        if t.get("amenity") == "parking" and t.get("parking") not in ("street_side", "lane", "underground", "multi-storey", "rooftop", "carports"):
            add("parking", "lot", name, g.centroid, {**a, "access": t.get("access"), "fee": t.get("fee"), "operator": t.get("operator"), "capacity": t.get("capacity"), "winter": "no" if winter_closed(t) else None})
        if hw == "trailhead" or t.get("information") == "trailhead":
            add("trailhead", "trailhead", name, g.centroid, a)
        nat = t.get("natural")
        if nat == "cliff":
            add("cliff", "cliff", name, g, a)
        elif nat in ("scree", "bare_rock", "glade", "grassland") and area:
            add("open", nat, name, g, a)
        elif nat == "water" and area:
            add("water", t.get("water", "water"), name, g, a)
        elif nat in ("peak", "saddle") and k == "n":
            add("peak", nat, name, g, {**a, "ele": t.get("ele")})
        if t.get("waterway") in ("river", "stream") and not area:
            add("stream", t["waterway"], name, g, {**a, "intermittent": t.get("intermittent")})
        if t.get("amenity") == "shelter" or t.get("tourism") in ("alpine_hut", "wilderness_hut"):
            add("hut", t.get("tourism") or "shelter", name, g.centroid, a)


def roads(add):
    """State road data knows which roads the town or state looks after in winter; OSM mostly does not."""
    for p, g in src("vt_roads"):
        c = p["AOTCLASS"] or 0
        kind = "road" if c in (1, 2, 3) or 30 <= c < 50 else "interstate" if 50 <= c < 60 else "unmaintained" if c in (4, 5, 6, 7) else "private"
        add("road_vt", kind, title(p["PRIMARYNAME"]), g, {"class": f"class {c}", "src": "vt_roads"})
    for p, g in src("nh_roads"):
        w, c = txt(p["winter_maint"]), txt(p["legis_class"])
        kind = "private" if w == "PRIVATE" else "unmaintained" if w in ("NM", "", "FEDERAL") or c == "VI" else "road"
        add("road_nh", kind, title(p["street"]), g, {"class": f"class {c}", "winter": w, "src": "nh_roads"})


def parking_extra(add):
    for p, g in src("vt_parking"):
        a = txt(p["Access"])
        add("parking", "state", title(p["Name"]) or "State land parking", g.centroid, {"winter": {"Year-round": "yes", "Winter": "yes", "Seasonal": "no"}.get(a), "season": a or None, "capacity": txt(p["ParkingSpaces"]) or None, "src": "vt_parking"})
    for p, g in src("vt_recsites"):
        s = txt(p["SType"])
        if s == "Trailhead":
            add("trailhead", "trailhead", title(p["Name"]), g.centroid, {"src": "vt_recsites"})
        elif s.startswith("Parking"):
            add("parking", "state", title(p["Name"]) or "State land parking", g.centroid, {"winter": "no" if "summer" in s else "yes", "season": s, "src": "vt_recsites"})
    for p, g in src("usfs_recsites"):
        if p["site_subtype"] in ("TRAILHEAD", "SNOWPARK"):
            add("parking", "usfs", title(p["public_site_name"] or p["site_name"]), g.centroid, {"season": txt(p["operational_hours"])[:80] or None, "fee": "yes" if p["fee_charged"] == "Y" else None, "fee_note": txt(p["fee_description"])[:200] or None, "src": "usfs_recsites"})


def advisories(add):
    for p, g in src("vt_deer"):
        add("notice", "deer", "Deer wintering area", g, {"note": "Mapped deer wintering area (Vermont Fish & Wildlife). Not a legal closure, but deer are stressed in deep snow: go around, keep dogs home.", "src": "vt_deer"})
    for p, g in src("vt_natural_areas"):
        add("notice", "natural_area", title(p["NaturalAreas"]), g, {"note": "State designated natural area: no cutting of any kind; check for area rules.", "src": "vt_natural_areas"})
    for p, g in src("usfs_wilderness"):
        add("notice", "wilderness", title(p["wildernessname"]), g, {"note": "Federal wilderness: no motors, no cutting, small groups.", "src": "usfs_wilderness"})
    for p, g in src("vt_ski_lease"):
        add("notice", "ski_lease", f"Ski area lease: {title(p['Lessee'])}", g, {"note": "State land leased to a ski area: check the resort's uphill travel policy before skinning.", "src": "vt_ski_lease"})
    for p, g in src("usfs_harvest"):
        done = p["date_completed"]
        add("harvest", "harvest", title(p["activity_name"]), g, {"year": dt.datetime.fromtimestamp(done / 1000, dt.UTC).year if done else None, "unit": title(p["sale_name"]), "src": "usfs_harvest"})


def shut_roads(rows):
    """Cut out the parts of state roads that OSM says are closed in winter (the notch roads)."""
    closed = shapely.union_all([r[3].buffer(30) for r in rows if r[0] == "road" and r[1] == "closed_winter"])
    shapely.prepare(closed)
    out = []
    for r in rows:
        if r[0] in ("road_vt", "road_nh") and r[1] == "road" and closed.intersects(r[3]):
            part, left = r[3].intersection(closed), r[3].difference(closed)
            if part.length > 60:   # not just a crossing
                out.append((r[0], "closed_winter", r[2], part, r[4]))
                if left.is_empty:
                    continue
                r = (*r[:3], left, r[4])
        out.append(r)
    return out


# ------------------------------------------------------------ parking that makes sense for a ski tour
def rate_parking(rows):
    """quality 1: trailhead or agency lot  2: lot beside a trail or on public land  3: other public lot. None: not usable.
    A lot counts as reachable in winter when a ploughed road passes within 120 m, unless its own record says summer only."""
    by = lambda *ls: [r for r in rows if r[0] in ls]
    plough = shapely.STRtree([r[3] for r in by("road_vt", "road_nh", "road") if r[1] == "road" and not (r[0] == "road" and state(r[3]) != "NY")])
    trails = shapely.STRtree([r[3] for r in by("trail") if r[1] != "steps" and r[4].get("access") not in NO])
    heads = shapely.STRtree([r[3] for r in by("trailhead")])
    public = shapely.STRtree([r[3] for r in by("land") if r[4]["cls"] == PUBLIC_OPEN])
    shut = shapely.STRtree([r[3] for r in by("road") if r[1] == "closed_winter"])
    near = lambda tree, g, m: len(tree.query(g, predicate="dwithin", distance=m / K)) > 0
    for r in by("parking"):
        kind, g, a = r[1], r[3], r[4]
        if a.get("access") in NO:
            a["quality"] = None
            continue
        a["quality"] = 1 if kind in ("state", "usfs") or near(heads, g, 120) or "trail" in r[2].lower() else 2 if near(trails, g, 60) or len(public.query(g, predicate="intersects")) else 3
        a["plowed_road"] = bool(near(plough, g, 120)) and not near(shut, g, 25)
        if a.get("winter") is None:
            a["winter"] = "likely" if a["plowed_road"] else "unlikely"


def state(g):
    """VT/NH state data does not reach into New York (lake and Poultney River border) or Maine."""
    x = g.centroid.x if g.geom_type != "Point" else g.x
    y = g.centroid.y if g.geom_type != "Point" else g.y
    # the lake down to the Poultney River (43.58 N), then a land border near -73.265. shortcut: coarse, the strip is small
    return "NY" if x < (-8168500 if y > 5400700 else -8155800) else "IN"


# ------------------------------------------------------------ build
def main():
    g = grid()
    for n, fn in (("vt_protected.domains.json", "https://services1.arcgis.com/BkFxaEFNwHqX3tAw/arcgis/rest/services/FS_VCGI_OPENDATA_Cadastral_PROTECTEDLND_poly_SP_v2/FeatureServer/0"),):
        if not (LAND / "src" / n).exists():
            from land_vectors import ask
            (LAND / "src" / n).write_text(json.dumps({f["name"]: {str(c["code"]): c["name"] for c in f["domain"]["codedValues"]}
                                                      for f in ask(fn)["fields"] if (f.get("domain") or {}).get("codedValues")}))
    rows = []
    add = lambda layer, kind, name, geom, attrs: rows.append((layer, kind, name, geom, {k: v for k, v in attrs.items() if v is not None}))
    for part in (vermont, new_hampshire, padus):
        for d in part():
            add("land", d["kind"], d["name"], d["geom"], {**d["attrs"], "cls": d["cls"], "typ": d["typ"], "fee": d["fee"], "overlay": d["overlay"]})
    osm(add); roads(add); parking_extra(add); advisories(add)
    rows = shut_roads(rows)
    print(len(rows), "features", flush=True)
    rate_parking(rows)
    write(rows)
    rasters(rows, g)


def write(rows):
    p = LAND / "land.part.sqlite"
    p.unlink(missing_ok=True)
    db = sqlite3.connect(p)
    db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; CREATE TABLE feat(id INTEGER PRIMARY KEY, layer TEXT, kind TEXT, name TEXT, attrs TEXT, wkb BLOB);"
                     "CREATE VIRTUAL TABLE box USING rtree(id, x0, x1, y0, y1, +layer TEXT); CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);")
    n = 0
    for layer, kind, name, geom, a in rows:
        # big polygons are cut into squares so that point queries stay fast (the raster tiles draw the land, so seams never show)
        for piece in (pieces(geom) if "Polygon" in geom.geom_type or geom.geom_type == "GeometryCollection" else [geom]):
            if piece.is_empty:
                continue
            n += 1
            b = piece.bounds
            db.execute("INSERT INTO feat VALUES(?,?,?,?,?,?)", (n, layer, kind, name, json.dumps(a, ensure_ascii=False), shapely.to_wkb(piece)))
            db.execute("INSERT INTO box VALUES(?,?,?,?,?,?)", (n, b[0], b[2], b[1], b[3], layer))
    db.execute("CREATE INDEX feat_layer ON feat(layer, kind)")
    db.executemany("INSERT INTO meta VALUES(?,?)", [(k, json.dumps(v)) for k, v in MET.items()] + [("built", json.dumps(dt.date.today().isoformat()))])
    db.commit(); db.close()
    p.replace(LAND / "land.sqlite")
    print(n, "rows ->", LAND / "land.sqlite", flush=True)


def pieces(geom, size=8000):
    polys = [x for x in shapely.get_parts(geom) if x.geom_type in ("Polygon", "MultiPolygon")] if geom.geom_type != "Polygon" else [geom]
    for q in polys:
        if shapely.get_num_coordinates(q) < 1500:
            yield q
            continue
        x0, y0, x1, y1 = q.bounds
        for x in np.arange(x0, x1, size):
            for y in np.arange(y0, y1, size):
                yield from (z for z in shapely.get_parts(shapely.make_valid(shapely.clip_by_rect(q, x, y, x + size, y + size))) if z.geom_type == "Polygon")


def burn(shapes, g, dtype="uint8", fill=0, touched=False):
    shapes = [(s, v) for s, v in shapes if not s.is_empty]
    return rasterize(shapes, out_shape=(g["height"], g["width"]), transform=g["transform"], fill=fill, dtype=dtype, all_touched=touched) if shapes else np.full((g["height"], g["width"]), fill, dtype)


def save(name, a, nodata, resampling, **tags):
    dst = create(name, a.dtype, nodata)
    dst.write(a, 1)
    finish(dst, resampling, **tags)
    print("grid/" + name, "done", flush=True)


def rasters(rows, g):
    land = [r for r in rows if r[0] == "land" and not (r[4]["overlay"] and r[4]["cls"] != PUBLIC_OPEN)]
    # later shapes win: easements under owned land, open over restricted, military last
    def rank(r):
        a = r[4]
        return (r[1] == "MIL", a["fee"], a["fee"] and a["cls"] in (1, 2), -a["cls"])
    land.sort(key=rank)
    vint = ", ".join(f"{MET[k]['source']} ({MET[k]['vintage']})" for k in ("vt_protected", "nh_conserved", "padus_all"))
    a = burn([(r[3], r[4]["cls"]) for r in land], g, fill=UNKNOWN)
    # Quebec: everything north of the 45th parallel border line
    row45 = int((g["transform"].f - TF.transform(0, 45.0167)[1]) / 10)
    a[:row45] = np.where(a[:row45] == UNKNOWN, 0, a[:row45])
    save("access", a, 0, "mode", source=vint, classes="1 public open; 2 private/conserved with public access; 3 restricted, closed or no public access on record; 4 private or unknown")
    print("  share of cells per class:", {int(k): round(float(v) / a.size, 4) for k, v in zip(*np.unique(a, return_counts=True))})
    save("land_type", burn([(r[3], r[4]["typ"]) for r in land], g), 0, "mode", source=vint,
         classes="1 federal; 2 state forest/park; 3 wildlife area or refuge; 4 town; 5 conservation group; 6 private with easement")
    del a

    sel = lambda layer, *kinds: [r[3] for r in rows if r[0] == layer and (not kinds or r[1] in kinds)]
    # A "winter sports" area only counts as a ski area if a lift or downhill trail is in it: OSM also uses the tag for Nordic centres,
    # state forests with ski trails (Willoughby) and Tuckerman Ravine, which must stay open to the finder.
    lifts = shapely.STRtree(sel("piste", "downhill", "lift"))
    resorts = [r for r in sel("resort") if len(lifts.query(r, predicate="intersects"))]
    print(f"  {len(resorts)} of {len(sel('resort'))} winter sports areas have a lift or downhill trail: those are ski areas")
    f = burn([(s, 1) for s in resorts], g)
    for bit, shapes in ((2, [s.buffer(20 / K) for s in sel("piste", "downhill", "lift")]),
                        (4, [s.buffer(25 / K) for s in sel("piste", "glade", "skitour")]),
                        (8, sel("notice", "deer")), (16, sel("water") + [s.buffer(5 / K) for s in sel("stream")]), (32, [s.buffer(15 / K) for s in sel("cliff")]),
                        (64, [s.buffer(15 / K) for s in [r[3] for r in rows if r[0] == "trail" and r[1] == "path"]] + [s.buffer(15 / K) for s in sel("route", "hiking", "ski", "catamount")]),
                        (128, sel("notice", "natural_area"))):
        f |= burn([(s, bit) for s in shapes], g)
    save("land_flags", f, None, "nearest", source=f"OSM {MET['osm']['vintage']}, Vermont ANR", bits=__doc__.split("land_flags.tif")[1].split("\n\n")[0].replace("\n", " "))
    del f

    winter = [r[3] for r in rows if r[0] in ("road_vt", "road_nh") and r[1] == "road"] + [r[3] for r in rows if r[0] == "road" and r[1] == "road" and r[4].get("access") not in NO and state(r[3]) == "NY"]
    park = [r[3] for r in rows if r[0] == "parking" and good_parking(r[4])]
    print(len(winter), "ploughed road segments,", len(park), "plausible winter parking spots", flush=True)
    distance("road_distance", winter, g, "VT E911 road classes 1-3 and state routes; NHDOT roads with winter maintenance; OSM in NY")
    distance("parking_distance", [p.buffer(8) for p in park], g, "OSM, Vermont ANR and USFS parking beside a ploughed road, not private")


def good_parking(a):
    return a.get("quality") in (1, 2) and a.get("winter") in ("yes", "likely")


def distance(name, shapes, g, source):
    """Straight-line metres at 30 m, written on the 10 m grid."""
    s = 3
    h, w = -(-g["height"] // s), -(-g["width"] // s)
    tf = g["transform"] * rasterio.Affine.scale(s)
    hit = rasterize([(x, 1) for x in shapes if not x.is_empty], out_shape=(h, w), transform=tf, dtype="uint8", all_touched=True)
    d = distance_transform_edt(hit == 0).astype("f4") * 10 * s
    del hit
    y = g["transform"].f - (np.arange(h) + .5) * 10 * s
    d *= np.cos(2 * np.arctan(np.exp(y / 6378137)) - np.pi / 2)[:, None].astype("f4")   # EPSG:3857 -> ground metres
    dst = create(name, "uint16", 65535)
    for r in range(0, g["height"], 1536):   # multiple of 3 and of the 512 block
        n = min(1536, g["height"] - r)
        a = np.repeat(np.repeat(d[r // s:(r + n + s - 1) // s], s, 0), s, 1)[:n, :g["width"]]
        dst.write(np.minimum(a, 65000).round().astype("u2"), 1, window=Window(0, r, g["width"], n))
    finish(dst, "average", source=source, vintage=dt.date.today().isoformat())
    print("grid/" + name, "done", flush=True)


if __name__ == "__main__":
    main()
