"""Prepare the Swat pilot area (Khwazakhela -> Mingora -> Barikot -> Chakdara) for the 2D flood model:
   terrain (Copernicus DEM GLO-30), land cover (ESA WorldCover 2021), river line, roads, bridges and villages
   (OpenStreetMap), buildings (Microsoft Global ML Building Footprints), population (WorldPop 2020 constrained).
   Downloads go to ml/data/raw/swat/ only (untrusted data); the processed grid goes to ml/data/cache/swat_grid.npz.
   ml/.venv/Scripts/python -I ml/src/swat_prep.py
"""
import gzip, io, json, math, os, sys, time, urllib.parse, urllib.request
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RAW, CACHE

import rasterio
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.transform import from_origin
from rasterio.features import rasterize
from shapely.geometry import shape, LineString, Point, mapping
from pyproj import Transformer

BBOX = (72.00, 34.62, 72.52, 34.98)       # lon_min, lat_min, lon_max, lat_max
CRS = "EPSG:32643"                         # UTM 43N, metres
DX = 60.0                                  # model cell size (m)
D = os.path.join(RAW, "swat"); os.makedirs(D, exist_ok=True)
UA = {"User-Agent": "khabardar-research/1.0 (flood early warning prototype)"}
os.environ.setdefault("GDAL_HTTP_TIMEOUT", "120")
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif")


def http(url, data=None, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=UA)
            with urllib.request.urlopen(req, timeout=300) as r:
                return r.read()
        except Exception as e:
            print("  retry", e, flush=True); time.sleep(20 * (i + 1))
    raise RuntimeError(url)


def grid():
    xmin, ymin, xmax, ymax = transform_bounds("EPSG:4326", CRS, *BBOX)
    nx, ny = int((xmax - xmin) // DX), int((ymax - ymin) // DX)
    return from_origin(xmin, ymax, DX, DX), nx, ny


def warp_cog(urls, tr, nx, ny, resampling, dtype="float32", nodata=None):
    out = np.full((ny, nx), np.nan if dtype == "float32" else 0, dtype=dtype)
    for u in urls:
        with rasterio.open("/vsicurl/" + u) as src:
            tmp = np.full((ny, nx), np.nan if dtype == "float32" else 0, dtype=dtype)
            reproject(rasterio.band(src, 1), tmp, dst_transform=tr, dst_crs=CRS, resampling=resampling,
                      src_nodata=src.nodata if nodata is None else nodata, dst_nodata=np.nan if dtype == "float32" else 0)
            m = ~np.isnan(tmp) if dtype == "float32" else tmp > 0
            out[m] = tmp[m]
    return out


def dem(tr, nx, ny):
    tiles = []
    for lat in range(int(math.floor(BBOX[1])), int(math.floor(BBOX[3])) + 1):
        for lon in range(int(math.floor(BBOX[0])), int(math.floor(BBOX[2])) + 1):
            n = f"Copernicus_DSM_COG_10_N{lat:02d}_00_E{lon:03d}_00_DEM"
            tiles.append(f"https://copernicus-dem-30m.s3.amazonaws.com/{n}/{n}.tif")
    return warp_cog(tiles, tr, nx, ny, Resampling.average)


def worldcover(tr, nx, ny):
    tiles = set()
    for lat in (BBOX[1], BBOX[3]):
        for lon in (BBOX[0], BBOX[2]):
            la, lo = int(math.floor(lat / 3) * 3), int(math.floor(lon / 3) * 3)
            tiles.add(f"https://esa-worldcover.s3.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_N{la:02d}E{lo:03d}_Map.tif")
    return warp_cog(sorted(tiles), tr, nx, ny, Resampling.mode, dtype="uint8", nodata=0)


def overpass():
    out = os.path.join(D, "osm.json")
    if os.path.exists(out):
        return json.load(open(out))
    s, w, n, e = BBOX[1], BBOX[0], BBOX[3], BBOX[2]
    q = f"""[out:json][timeout:180];
(
  way["waterway"="river"]({s},{w},{n},{e});
  way["highway"~"^(motorway|trunk|primary|secondary|tertiary|unclassified|residential|track)$"]({s},{w},{n},{e});
  node["place"~"^(city|town|village|hamlet|suburb)$"]({s},{w},{n},{e});
);
out geom;"""
    js = json.loads(http("https://overpass-api.de/api/interpreter", data=urllib.parse.urlencode({"data": q}).encode()))
    json.dump(js, open(out, "w"))
    return js


def quadkey(lat, lon, z):
    x = int((lon + 180) / 360 * 2 ** z)
    y = int((1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * 2 ** z)
    qk = ""
    for i in range(z, 0, -1):
        d = 0; m = 1 << (i - 1)
        if x & m: d += 1
        if y & m: d += 2
        qk += str(d)
    return qk


def buildings():
    out = os.path.join(D, "buildings.geojsonl")
    if os.path.exists(out):
        return out
    links = http("https://minedbuildings.z5.web.core.windows.net/global-buildings/dataset-links.csv").decode()
    need = {quadkey(la, lo, 9) for la in np.linspace(BBOX[1], BBOX[3], 6) for lo in np.linspace(BBOX[0], BBOX[2], 6)}
    rows = [r.split(",") for r in links.splitlines()[1:]]
    urls = [r[2] for r in rows if len(r) > 2 and r[0] == "Pakistan" and r[1] in need]
    print("building tiles", len(urls), sorted(need), flush=True)
    with open(out, "w") as f:
        for u in urls:
            raw = gzip.decompress(http(u)).decode()
            for line in raw.splitlines():
                g = json.loads(line)["geometry"]
                c = shape(g).centroid
                if BBOX[0] <= c.x <= BBOX[2] and BBOX[1] <= c.y <= BBOX[3]:
                    f.write(json.dumps(g) + "\n")
    return out


def population(tr, nx, ny):
    u = "https://data.worldpop.org/GIS/Population/Global_2000_2020_Constrained/2020/BSGM/PAK/pak_ppp_2020_constrained.tif"
    local = os.path.join(D, "pak_ppp_2020_constrained.tif")       # about 34 MB; the server does not allow partial reads
    if not os.path.exists(local):
        open(local, "wb").write(http(u))
    # people per ~100 m cell -> sum into our 60 m cells: reproject the density then scale by area
    with rasterio.open(local) as src:
        tmp = np.zeros((ny, nx), "float32")
        reproject(rasterio.band(src, 1), tmp, dst_transform=tr, dst_crs=CRS, resampling=Resampling.average,
                  src_nodata=src.nodata, dst_nodata=0)
        px_area = abs(src.transform.a * src.transform.e) * (111320 ** 2) * math.cos(math.radians(34.8))
    return np.nan_to_num(tmp) * (DX * DX / px_area)


def main():
    tr, nx, ny = grid()
    print("grid", nx, ny, flush=True)
    z = dem(tr, nx, ny); print("dem ok", np.nanmin(z), np.nanmax(z), flush=True)
    lc = worldcover(tr, nx, ny); print("worldcover ok", np.unique(lc)[:12], flush=True)
    osm = overpass(); print("osm elements", len(osm["elements"]), flush=True)
    to_utm = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform
    def line_utm(el):
        return LineString([to_utm(p["lon"], p["lat"]) for p in el["geometry"]])
    ways = [e for e in osm["elements"] if e["type"] == "way" and e.get("tags", {}).get("waterway") == "river"]
    # The Swat main channel: start from the way(s) named Swat and follow connected ways downstream (OSM rivers are
    # drawn in flow direction; later pieces are often unnamed). Matching tolerance about 300 m.
    def ends(e):
        g = e["geometry"]; return (g[0]["lat"], g[0]["lon"]), (g[-1]["lat"], g[-1]["lon"])
    named = [e for e in ways if "swat" in (e["tags"].get("name", "") + e["tags"].get("name:en", "")).lower()]
    chain = list(named); used = {e["id"] for e in chain}
    tip = ends(max(named, key=lambda e: len(e["geometry"])))[1] if named else None
    while tip:
        nxt = [e for e in ways if e["id"] not in used and abs(ends(e)[0][0] - tip[0]) < 0.003 and abs(ends(e)[0][1] - tip[1]) < 0.003]
        if not nxt:
            break
        e = max(nxt, key=lambda e: len(e["geometry"])); chain.append(e); used.add(e["id"]); tip = ends(e)[1]
    print("river ways", len(ways), "Swat main channel pieces", len(chain), "ends at", tip, flush=True)
    river = rasterize([(mapping(line_utm(e)), 1) for e in (chain or ways)], out_shape=(ny, nx), transform=tr,
                      all_touched=True, dtype="uint8")
    try:
        pop = population(tr, nx, ny); print("population ok", int(pop.sum()), flush=True)
    except Exception as e:
        print("population failed", e, flush=True); pop = np.zeros((ny, nx), "float32")
    bfile = buildings(); print("buildings file", bfile, flush=True)
    np.savez_compressed(os.path.join(CACHE, "swat_grid.npz"), z=z, lc=lc, river=river, pop=pop,
                        transform=np.array(tr)[:6], nx=nx, ny=ny, dx=DX)
    print("saved grid")


if __name__ == "__main__":
    main()
