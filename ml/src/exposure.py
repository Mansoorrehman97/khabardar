"""Overlay each Swat flood scenario with what is exposed: villages, buildings, roads, bridges, farmland, people.
Writes web/data/model/swat/ : scenario overlays (PNG, Web-Mercator, with lat/lon bounds) and impacts.json.
   ml/.venv/Scripts/python -I ml/src/exposure.py
"""
import json, math, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RAW, CACHE, OUT_WEB
import rasterio
from rasterio.warp import reproject, Resampling, calculate_default_transform
from rasterio.transform import Affine
from pyproj import Transformer
from shapely.geometry import shape

OUT = os.path.join(OUT_WEB, "swat"); os.makedirs(OUT, exist_ok=True)
CRS = "EPSG:32643"
WET = 0.15


def colourise(arr, stops, alpha=200):
    """arr (float, NaN = transparent) -> RGBA using colour stops [(value, (r,g,b)), ...]."""
    h, w = arr.shape
    rgba = np.zeros((h, w, 4), np.uint8)
    v = np.nan_to_num(arr, nan=-1)
    for k in range(len(stops)):
        lo = stops[k][0]; hi = stops[k + 1][0] if k + 1 < len(stops) else 1e9
        m = (v >= lo) & (v < hi)
        rgba[m, :3] = stops[k][1]; rgba[m, 3] = alpha
    rgba[~np.isfinite(arr)] = 0
    return rgba


def to_mercator_png(arr, tr, path, stops):
    from PIL import Image
    src_tr = Affine(*tr)
    h, w = arr.shape
    dst_tr, dw, dh = calculate_default_transform(CRS, "EPSG:3857", w, h, *rasterio.transform.array_bounds(h, w, src_tr))
    out = np.full((dh, dw), np.nan, np.float32)
    reproject(arr.astype(np.float32), out, src_transform=src_tr, src_crs=CRS, dst_transform=dst_tr, dst_crs="EPSG:3857",
              resampling=Resampling.nearest, src_nodata=np.nan, dst_nodata=np.nan)
    Image.fromarray(colourise(out, stops), "RGBA").save(path, optimize=True)
    west, north = dst_tr * (0, 0); east, south = dst_tr * (dw, dh)
    inv = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True).transform
    (lo1, la1), (lo2, la2) = inv(west, south), inv(east, north)
    return [[round(la1, 5), round(lo1, 5)], [round(la2, 5), round(lo2, 5)]]


DEPTH_STOPS = [(WET, (190, 225, 255)), (0.5, (110, 175, 245)), (1.0, (45, 120, 220)), (2.0, (20, 70, 175)), (4.0, (60, 20, 130))]
ARRIVAL_STOPS = [(-99, (200, 30, 30)), (1, (240, 110, 40)), (3, (250, 180, 60)), (6, (250, 230, 120)), (12, (210, 235, 170))]


def main():
    g = np.load(os.path.join(CACHE, "swat_grid.npz"))
    r = np.load(os.path.join(CACHE, "swat_runs.npz"))
    tr = tuple(g["transform"]); dx = float(g["dx"]); pop = g["pop"]; lc = g["lc"]
    river = r["river"]; names = list(r["names"]); peaks = list(r["peaks"])
    ny, nx = pop.shape
    to_utm = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform
    inv = ~Affine(*tr)

    def cell(lon, lat):
        x, y = to_utm(lon, lat); c, rr = inv * (x, y)
        i, j = int(rr), int(c)
        return (i, j) if 0 <= i < ny and 0 <= j < nx else None

    osm = json.load(open(os.path.join(RAW, "swat", "osm.json")))
    places = [e for e in osm["elements"] if e["type"] == "node" and "place" in e.get("tags", {})]
    roads = [e for e in osm["elements"] if e["type"] == "way" and "highway" in e.get("tags", {})]
    vill = []
    for p in places:
        c = cell(p["lon"], p["lat"])
        if c:
            t = p["tags"]
            vill.append({"name": t.get("name:en") or t.get("name") or "unnamed", "name_local": t.get("name", ""),
                         "kind": t["place"], "lat": p["lat"], "lon": p["lon"], "cell": c})
    # buildings: centroid cells, and the nearest village for each
    bcells = []
    bpath = os.path.join(RAW, "swat", "buildings.geojsonl")
    if os.path.exists(bpath):
        for line in open(bpath):
            c = shape(json.loads(line)).centroid
            cc = cell(c.x, c.y)
            if cc: bcells.append(cc)
    bcells = np.array(bcells, int).reshape(-1, 2)
    vxy = np.array([v["cell"] for v in vill], float).reshape(-1, 2)
    if len(bcells) and len(vxy):
        from scipy.spatial import cKDTree
        dist, bnear = cKDTree(vxy).query(bcells.astype(float))          # nearest village for every building
        bfar = dist * dx > 2000                                           # more than 2 km from any named place
    else:
        bnear = np.zeros(0, int); bfar = np.zeros(0, bool)
    # road samples every ~30 m
    rs = []
    for w in roads:
        pts = w.get("geometry", [])
        bridge = w["tags"].get("bridge") in ("yes", "viaduct")
        for a, b in zip(pts[:-1], pts[1:]):
            L = math.hypot((b["lon"] - a["lon"]) * 91500, (b["lat"] - a["lat"]) * 111000)
            k = max(1, int(L // 30))
            for s in range(k):
                f = (s + 0.5) / k
                c = cell(a["lon"] + f * (b["lon"] - a["lon"]), a["lat"] + f * (b["lat"] - a["lat"]))
                if c: rs.append((c[0], c[1], L / k, w["id"], bridge, w["tags"].get("name", ""), w["tags"]["highway"]))
    from scipy import ndimage
    dist_m = ndimage.distance_transform_edt(~river) * dx          # metres from the river channel
    ppb = float(pop.sum()) / max(1, len(bcells))
    print(f"villages {len(vill)}, buildings {len(bcells)}, road samples {len(rs)}, people per building {ppb:.1f}", flush=True)

    scen_out = []
    for name, qp in zip(names, peaks):
        maxd = r[f"{name}__maxd"]; arr = r[f"{name}__arrival"]; dur = r[f"{name}__duration"]
        wet = (maxd > WET) & ~river
        depth_vis = np.where(wet, maxd, np.nan)
        arr_vis = np.where(wet, arr, np.nan)
        b_depth = maxd[bcells[:, 0], bcells[:, 1]] if len(bcells) else np.zeros(0)
        bw = b_depth > WET
        road_wet = [(s[2], s[3], s[4], s[5], s[6]) for s in rs if wet[s[0], s[1]]]
        bridges = {}
        for L, wid, br, nm, hw in road_wet:
            if br: bridges[wid] = nm or f"{hw} bridge"
        # a village is affected when any of its buildings (nearest named place within 2 km) is flooded
        b_arr = arr[bcells[:, 0], bcells[:, 1]] if len(bcells) else np.zeros(0)
        b_dur = dur[bcells[:, 0], bcells[:, 1]] if len(bcells) else np.zeros(0)
        villages = []
        for k, v in enumerate(vill):
            mine = (bnear == k) & ~bfar
            fl = mine & bw
            if not fl.any():
                continue
            a = b_arr[fl][np.isfinite(b_arr[fl])]
            villages.append({"name": v["name"], "kind": v["kind"], "lat": round(v["lat"], 5), "lon": round(v["lon"], 5),
                             "depth_m": round(float(b_depth[fl].max()), 1), "arrival_h": None if not len(a) else round(float(a.min()), 1),
                             "duration_h": round(float(b_dur[fl].max()), 1),
                             "buildings_flooded": int(fl.sum()), "buildings_total": int(mine.sum())})
        villages.sort(key=lambda x: (-x["buildings_flooded"], -x["depth_m"]))
        stats = {"scenario": name, "peak_m3s": int(qp),
                 "flooded_km2": round(float(wet.sum() * dx * dx / 1e6), 1),
                 "max_spread_m": int(round(float(np.nanmax(np.where(wet, r["hand"], np.nan)) if wet.any() else 0))),
                 "max_distance_m": int(round(float(dist_m[wet].max()) if wet.any() else 0)),
                 "typical_distance_m": int(round(float(np.percentile(dist_m[wet], 90)) if wet.any() else 0)),
                 # people = flooded buildings x average people per building in the area (WorldPop total / building count);
                 # WorldPop's 100 m cells spread riverbank populations into the river corridor, so their sum is an upper bound
                 "people": int(round(bw.sum() * ppb)), "people_upper_worldpop": int(pop[wet].sum()),
                 "buildings": {"total": int(bw.sum()), "0.15-0.5m": int(((b_depth > WET) & (b_depth <= 0.5)).sum()),
                               "0.5-1.5m": int(((b_depth > 0.5) & (b_depth <= 1.5)).sum()), "over 1.5m": int((b_depth > 1.5).sum())},
                 "roads_km": round(sum(x[0] for x in road_wet) / 1000, 1), "bridges": sorted(set(bridges.values()))[:40],
                 "bridge_count": len(bridges),
                 "cropland_ha": round(float((wet & (lc == 40)).sum() * dx * dx / 1e4)),
                 "villages": villages}
        slug = name.replace(" ", "_").replace("-", "_")
        stats["depth_png"] = f"depth_{slug}.png"; stats["arrival_png"] = f"arrival_{slug}.png"
        stats["bounds"] = to_mercator_png(depth_vis, tr, os.path.join(OUT, stats["depth_png"]), DEPTH_STOPS)
        to_mercator_png(arr_vis, tr, os.path.join(OUT, stats["arrival_png"]), ARRIVAL_STOPS)
        scen_out.append(stats)
        print(f"{name}: {stats['flooded_km2']} km2, {stats['buildings']['total']} buildings, {stats['people']} people, "
              f"{stats['roads_km']} km roads, {stats['bridge_count']} bridges, {len(villages)} villages", flush=True)
    rating = r[f"{names[-1]}__rating"]
    json.dump({"area": "Swat valley pilot: Khwazakhela - Mingora - Barikot - Chakdara",
               "model": "2D local-inertial flood model (open stand-in for HEC-RAS 2D), 60 m cells, Copernicus DEM, ESA WorldCover roughness",
               "arrival_clock": "hours after the river at the top of the reach passes about 550 m3/s (the 2-year flood)",
               "scenario_source": "Return periods from a Log-Pearson III fit to observed annual peaks of the Swat at Munda Headworks 1999-2018 (KP Irrigation Department, in Ahmed et al. 2021), scaled by 0.6 to this reach",
               "wet_depth_m": WET, "people_per_building": round(ppb, 1),
               "people_note": "people = flooded buildings x average people per building in the area (WorldPop 2020 / Microsoft buildings); people_upper_worldpop = everyone WorldPop places in flooded cells (an upper bound)",
               "scenarios": scen_out,
               "rating_curve": {"note": "water level at the top of the reach from the model (m above sea level) vs inflow",
                                "q_m3s": [round(float(x), 0) for x in rating[:, 1]], "level_m": [round(float(x), 2) for x in rating[:, 2]]}},
              open(os.path.join(OUT, "impacts.json"), "w"), indent=1)
    print("written", OUT)


if __name__ == "__main__":
    main()
