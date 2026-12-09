"""Flood maps for the big rivers (Kabul, Chenab, Jhelum) with HAND: Height Above Nearest Drainage.

The Swat valley has a full 2D flood model (flood2d.py). For long reaches of the big rivers that is too slow on a laptop,
so this uses the HAND method behind NOAA's national flood inundation maps (Nobre et al. 2011; Zheng et al. 2018):
  1. every 30 m cell's height above the river it would drain to (Copernicus DEM, river lines from OpenStreetMap);
  2. a synthetic rating curve for the reach: for each water level h, the flooded volume and bed area give the
     cross-section and hydraulic radius, and Manning's equation (roughness from ESA WorldCover) gives the flow;
  3. flood extent and depth for a flow = cells below that level and connected to the river;
  4. exposure: buildings (Microsoft), roads and bridges (OSM), villages, farmland (WorldCover), people (WorldPop).
Flows are on the GloFAS scale, like the app's forecast and its flood levels. The rating curve has one free factor
(effective roughness), calibrated against water seen in Sentinel-1 radar (VV below -15 dB) during a real flood at the
GloFAS flow of that day: the Kabul on 5-6 September 2022 (the first radar pass after the August peak; only one
Sentinel-1 satellite was flying in 2022) and the Chenab on 27-28 August 2025 (the flood peak). Each river's factor is also tested on
the other river (cross-check), and the Jhelum, with no usable radar image, uses their geometric mean.

   python -I ml/src/hand_fim.py prep <area>      terrain, land cover, OSM, buildings, population  (area: kabul, chenab, jhelum)
   python -I ml/src/hand_fim.py observe <area>   U-Net water map from Sentinel-1 on the flood date
   python -I ml/src/hand_fim.py run              HAND, rating curves, calibration, scenarios, exposure -> web/data/model/hand/
"""
import gzip, json, math, os, re, sys, time
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RAW, CACHE, ROOT, OUT_WEB, GAUGES

AREAS = {
    "kabul": {"title": "Kabul river: Peshawar valley (Warsak – Charsadda – Nowshera)", "bbox": (71.42, 33.93, 72.12, 34.25),
              "gauge": "kabul_nowshera", "main": r"kabul", "channels": r"kabul|shah ?alam|naguman|adezai|swat|jindi|کابل|سوات",
              "flood": ("2022-09-04/2022-09-07", "Sept 2022 flood"),
              "caveat": "Treat this map with care: the Kabul's only radar image (6 Sept 2022) came after the flood water had drained, "
              "so its roughness is borrowed from the Chenab; flood embankments around Nowshera and Charsadda are not in the 30 m terrain, "
              "so protected towns may show as flooded; and GloFAS reads low here (its whole 2022 peak was only about a 2-year flood on its own scale)."},
    "chenab": {"title": "Chenab river: Marala – Wazirabad – Khanki (Gujrat, Sialkot districts)", "bbox": (73.90, 32.33, 74.55, 32.75),
               "gauge": "chenab_marala", "main": r"chenab", "channels": r"chenab|چناب",
               "flood": ("2025-08-26/2025-09-02", "August 2025 flood"),
               "check": ("2025-08-27T00:00:00Z/2025-08-27T23:59:59Z", "27 Aug 2025, the day before")},
    "jhelum": {"title": "Jhelum and Neelum rivers at Muzaffarabad", "bbox": (73.40, 34.28, 73.58, 34.45),
               "gauge": "jhelum_kohala", "main": r"jhelum", "channels": r"jhelum|neelum|kishan ?ganga|جہلم|نیلم", "flood": None,
               "publish": False, "why_not": "Muzaffarabad sits in a narrow gorge that 30 m terrain cannot resolve, and Microsoft's "
               "building outlines cover only a few of its buildings, so the map would show almost nothing; it needs a 2D model "
               "on finer terrain"},
}
CRS = "EPSG:32643"
DX = 30.0
WET = 0.15                       # m: shallower water is not counted as flooded (as in the Swat model)
MAX_DIST = 8000.0                # m: farthest a cell can be from its river and still be mapped
H_STEP, H_MAX = 0.25, 30.0       # water levels for the rating curve (m above the river surface in the DEM)
MANNING = {10: 0.12, 20: 0.07, 30: 0.045, 40: 0.05, 50: 0.10, 60: 0.035, 70: 0.03, 80: 0.033, 90: 0.06, 95: 0.08, 100: 0.04}
OUT = os.path.join(OUT_WEB, "hand")


def raw_dir(a):
    d = os.path.join(RAW, f"hand_{a}"); os.makedirs(d, exist_ok=True); return d


# ------------------------------------------------------------------ data preparation
def prep(a):
    import rasterio
    from rasterio.warp import reproject, Resampling, transform_bounds
    from rasterio.transform import from_origin
    from swat_prep import http, warp_cog, quadkey
    bbox = AREAS[a]["bbox"]; D = raw_dir(a)
    xmin, ymin, xmax, ymax = transform_bounds("EPSG:4326", CRS, *bbox)
    nx, ny = int((xmax - xmin) // DX), int((ymax - ymin) // DX)
    tr = from_origin(xmin, ymax, DX, DX)
    print(a, "grid", nx, ny, flush=True)
    tiles = [f"https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N{la:02d}_00_E{lo:03d}_00_DEM/Copernicus_DSM_COG_10_N{la:02d}_00_E{lo:03d}_00_DEM.tif"
             for la in range(int(math.floor(bbox[1])), int(math.floor(bbox[3])) + 1) for lo in range(int(math.floor(bbox[0])), int(math.floor(bbox[2])) + 1)]
    z = warp_cog(tiles, tr, nx, ny, Resampling.bilinear); print("  dem", np.nanmin(z), np.nanmax(z), flush=True)
    wc = sorted({f"https://esa-worldcover.s3.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_N{int(math.floor(la / 3) * 3):02d}E{int(math.floor(lo / 3) * 3):03d}_Map.tif"
                 for la in (bbox[1], bbox[3]) for lo in (bbox[0], bbox[2])})
    lc = warp_cog(wc, tr, nx, ny, Resampling.mode, dtype="uint8", nodata=0); print("  worldcover", flush=True)
    osm_path = os.path.join(D, "osm.json")
    if not os.path.exists(osm_path):
        s, w, n, e = bbox[1], bbox[0], bbox[3], bbox[2]
        q = f"""[out:json][timeout:240];
(
  way["waterway"="river"]({s},{w},{n},{e});
  way["highway"~"^(motorway|trunk|primary|secondary|tertiary)$"]({s},{w},{n},{e});
  way["highway"]["bridge"]({s},{w},{n},{e});
  node["place"~"^(city|town|village|hamlet|suburb)$"]({s},{w},{n},{e});
);
out geom;"""
        import urllib.parse
        open(osm_path, "wb").write(http("https://overpass-api.de/api/interpreter", data=urllib.parse.urlencode({"data": q}).encode()))
    osm = json.load(open(osm_path, encoding="utf-8")); print("  osm elements", len(osm["elements"]), flush=True)
    bpath = os.path.join(D, "buildings.npy")              # building centroids (lon, lat), Microsoft Global ML Building Footprints
    if not os.path.exists(bpath):
        from shapely.geometry import shape
        links = http("https://minedbuildings.z5.web.core.windows.net/global-buildings/dataset-links.csv").decode()
        need = {quadkey(la, lo, 9) for la in np.linspace(bbox[1], bbox[3], 8) for lo in np.linspace(bbox[0], bbox[2], 8)}
        rows = [r.split(",") for r in links.splitlines()[1:]]
        urls = [r[2] for r in rows if len(r) > 2 and r[0] == "Pakistan" and r[1] in need]
        print("  building tiles", len(urls), flush=True)
        pts = []
        for u in urls:
            for line in gzip.decompress(http(u)).decode().splitlines():
                c = shape(json.loads(line)["geometry"]).centroid
                if bbox[0] <= c.x <= bbox[2] and bbox[1] <= c.y <= bbox[3]:
                    pts.append((c.x, c.y))
        np.save(bpath, np.array(pts, np.float64).reshape(-1, 2))
    print("  buildings", len(np.load(bpath)), flush=True)
    wp = os.path.join(RAW, "swat", "pak_ppp_2020_constrained.tif")
    if not os.path.exists(wp):
        open(wp, "wb").write(http("https://data.worldpop.org/GIS/Population/Global_2000_2020_Constrained/2020/BSGM/PAK/pak_ppp_2020_constrained.tif"))
    with rasterio.open(wp) as src:
        tmp = np.zeros((ny, nx), "float32")
        reproject(rasterio.band(src, 1), tmp, dst_transform=tr, dst_crs=CRS, resampling=Resampling.average, src_nodata=src.nodata, dst_nodata=0)
        px_area = abs(src.transform.a * src.transform.e) * (111320 ** 2) * math.cos(math.radians((bbox[1] + bbox[3]) / 2))
    pop = np.nan_to_num(tmp) * (DX * DX / px_area); print("  population", int(pop.sum()), flush=True)
    np.savez_compressed(os.path.join(CACHE, f"hand_{a}.npz"), z=z, lc=lc, pop=pop, transform=np.array(tr)[:6], nx=nx, ny=ny)
    print("  saved", flush=True)


def observe(a, which="flood"):
    """Water seen in Sentinel-1 radar over the area during its flood (classic threshold, plus the U-Net for comparison),
    put on the area's grid."""
    import rasterio
    from rasterio.warp import reproject, Resampling
    from rasterio.transform import from_bounds, Affine
    from unet import water_map
    g = np.load(os.path.join(CACHE, f"hand_{a}.npz")); tr = Affine(*g["transform"]); ny, nx = int(g["ny"]), int(g["nx"])
    dt, label = AREAS[a][which]
    got = water_map(AREAS[a]["bbox"], dt, return_db=True)
    if got is None:
        print(a, "no radar image"); return
    unet_water, b3857, dates, valid, db = got
    # Radar water for the calibration: the classic method (VV below -15 dB, cleaned with a 3x3 majority filter), the same
    # baseline the U-Net is compared with. Our U-Net does not transfer to these Planetary Computer RTC images of wide
    # floods: it marks the edges of large flooded areas and misses their interiors (see ml/README.md), so it is kept
    # for comparison only.
    from scipy import ndimage
    thr = ndimage.uniform_filter(((db[0] < -15) & valid).astype(np.float32), 3) > 0.5
    H, W = thr.shape
    src_tr = from_bounds(*b3857, W, H)
    out = {}
    for name, arr in (("water", thr), ("water_unet", unet_water)):
        # float with NaN as "no image" (a 0/1 uint8 reprojection here came out as all ones)
        o = np.full((ny, nx), np.nan, np.float32)
        reproject(np.where(valid, arr, np.nan).astype(np.float32), o, src_transform=src_tr, src_crs="EPSG:3857", dst_transform=tr,
                  dst_crs=CRS, resampling=Resampling.nearest, src_nodata=np.nan, dst_nodata=np.nan)
        out[name] = o > 0.5; out["valid"] = np.isfinite(o)
    np.savez_compressed(os.path.join(CACHE, f"hand_{a}_{'obs' if which == 'flood' else 'check'}.npz"), water=out["water"], water_unet=out["water_unet"],
                        valid=out["valid"], dates=np.array(dates))
    print(a, "U-Net water km2", round(out["water_unet"].sum() * DX * DX / 1e6, 1), flush=True)
    print(a, "radar dates", dates, "threshold water km2", round(out["water"].sum() * DX * DX / 1e6, 1), flush=True)


# ------------------------------------------------------------------ HAND and the rating curve
def channels(a, g, osm):
    from rasterio.features import rasterize
    from rasterio.transform import Affine
    from shapely.geometry import LineString, mapping
    from pyproj import Transformer
    to_utm = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform
    tr = Affine(*g["transform"]); shape_ = (int(g["ny"]), int(g["nx"]))
    rx, mx = re.compile(AREAS[a]["channels"], re.I), re.compile(AREAS[a]["main"], re.I)
    ways = [e for e in osm["elements"] if e["type"] == "way" and e.get("tags", {}).get("waterway") == "river"]
    name = lambda e: " ".join(e["tags"].get(k, "") for k in ("name", "name:en", "name:ur"))
    sel = [e for e in ways if rx.search(name(e))]
    main = [e for e in sel if mx.search(name(e))]
    line = lambda e: mapping(LineString([to_utm(p["lon"], p["lat"]) for p in e["geometry"]]))
    ch = rasterize([(line(e), 1) for e in sel], out_shape=shape_, transform=tr, all_touched=True, dtype="uint8").astype(bool)
    mn = rasterize([(line(e), 1) for e in main], out_shape=shape_, transform=tr, all_touched=True, dtype="uint8").astype(bool)
    return ch, mn, len(sel), len(main)


def hand(z, lc, ch, mn):
    """Height above the nearest river cell. River cells = OSM channels plus permanent water touching them; the river
    surface is smoothed (10th percentile of river-cell elevations in 600 m blocks, then a 3x3-block median)."""
    from scipy import ndimage
    water = (lc == 80) & (ndimage.distance_transform_edt(~ch) * DX < 1500)
    lab, _ = ndimage.label(water | ch)
    keep = np.unique(lab[ch]); keep = keep[keep > 0]
    drain = np.isin(lab, keep) & np.isfinite(z)
    B = 20
    ny, nx = z.shape
    by, bx = (ny + B - 1) // B, (nx + B - 1) // B
    blk = np.full((by, bx), np.nan)
    ii, jj = np.nonzero(drain)
    df = pd.DataFrame({"b": (ii // B) * bx + jj // B, "z": z[ii, jj]})
    q = df.groupby("b")["z"].quantile(0.1)
    blk.flat[q.index.values] = q.values
    sm = ndimage.generic_filter(blk, np.nanmedian, size=3, mode="nearest")
    sm = np.where(np.isfinite(sm), sm, blk)
    rz = np.full(z.shape, np.nan); rz[ii, jj] = sm[ii // B, jj // B]
    dist, (ni, nj) = ndimage.distance_transform_edt(~drain, return_indices=True)
    hnd = z - rz[ni, nj]
    hnd[(dist * DX > MAX_DIST) | ~np.isfinite(z)] = np.inf
    hnd[drain] = 0.0
    hnd = np.where(np.isfinite(hnd), np.maximum(hnd, 0.0), np.inf)
    # water-surface slope along the main river: elevation against position along the river's main axis
    mi, mj = np.nonzero(mn & drain) if (mn & drain).sum() > 50 else (ii, jj)
    xy = np.stack([mj * DX, -mi * DX], 1).astype(float); xy -= xy.mean(0)
    axis = np.linalg.svd(xy, full_matrices=False)[2][0]
    s = xy @ axis
    slope = abs(np.polyfit(s, rz[mi, mj], 1)[0])
    length = float(s.max() - s.min())
    return hnd, drain, rz, max(slope, 1e-4), length, dist * DX


def connect_levels(hnd, drain):
    """For every cell, the lowest water level (on the H_STEP grid) at which it is wet AND connected to the river."""
    from scipy import ndimage
    lev = np.full(hnd.shape, np.inf, np.float32)
    lev[drain] = 0.0
    for h in np.arange(H_STEP, H_MAX + 1e-9, H_STEP):
        m = hnd <= h
        lab, _ = ndimage.label(m)
        keep = np.unique(lab[drain]); keep = keep[keep > 0]
        newly = np.isin(lab, keep) & ~np.isfinite(lev)
        lev[newly] = h
    return lev


def rating(hnd, lev, nmap, slope, length):
    """Synthetic rating curve geometry: for each level h, Q(h) x roughness factor."""
    hs = np.arange(0, H_MAX + 1e-9, H_STEP)
    order = np.argsort(lev.ravel()); lv = lev.ravel()[order]
    geo = []
    for h in hs:
        k = np.searchsorted(lv, h, "right"); idx = order[:k]
        d = h - hnd.ravel()[idx]; d = d[d > 0]
        if len(d) == 0:
            geo.append(0.0); continue
        V = d.sum() * DX * DX
        Bd = len(d) * DX * DX
        n = float(np.mean(nmap.ravel()[idx][:len(d)])) if len(d) else 0.04
        A = V / length; R = V / Bd
        geo.append((1 / n) * A * R ** (2 / 3) * math.sqrt(slope))
    return hs, np.array(geo)


def level_for(q, hs, geo, k, q0):
    """Water level for a flow: invert Q(h) = geo(h) / k + q0 (flow below the DEM's river surface = q0)."""
    qq = geo / k + q0
    if q <= q0:
        return 0.0
    return float(np.interp(q, qq, hs))


def csi(pred, obs, mask):
    p, o = pred & mask, obs & mask
    hit = (p & o).sum(); miss = (~p & o).sum(); fa = (p & ~o).sum()
    return float(hit / max(1, hit + miss + fa)), int(hit), int(miss), int(fa)


# ------------------------------------------------------------------ everything
def run():
    from scipy.spatial import cKDTree
    from rasterio.transform import Affine
    from pyproj import Transformer
    from exposure import to_mercator_png, DEPTH_STOPS
    os.makedirs(OUT, exist_ok=True)
    daily = pd.read_csv(os.path.join(CACHE, "daily.csv.gz"), index_col=[0, 1], parse_dates=[1])
    metrics = json.load(open(os.path.join(ROOT, "reports", "metrics.json")))
    M = {}
    skipped = {}

    def load_obs(path, q, hnd, lc, drain):
        if not os.path.exists(path):
            return None
        o = np.load(path)
        dates = [str(d) for d in o["dates"]]
        mask = o["valid"] & np.isfinite(hnd) & (lc != 80) & ~drain       # land only: permanent water is in both
        return {"water": o["water"], "water_unet": o["water_unet"] if "water_unet" in o else None, "mask": mask, "dates": dates,
                "q": float(np.mean([q.get(pd.Timestamp(d[:10]), np.nan) for d in dates]))}

    for a, cfg in AREAS.items():
        if not cfg.get("publish", True):
            skipped[a] = {"title": cfg["title"], "why_not": cfg["why_not"]}; print(a, "not mapped:", cfg["why_not"]); continue
        p = os.path.join(CACHE, f"hand_{a}.npz")
        if not os.path.exists(p):
            print(a, "not prepared - skipped"); continue
        g = np.load(p); z, lc = g["z"], g["lc"]
        osm = json.load(open(os.path.join(raw_dir(a), "osm.json"), encoding="utf-8"))
        ch, mn, nsel, nmain = channels(a, g, osm)
        hnd, drain, rz, slope, length, dist = hand(z, lc, ch, mn)
        lev = connect_levels(hnd, drain)
        nmap = np.vectorize(lambda c: MANNING.get(int(c), 0.06))(lc).astype(np.float32)
        hs, geo = rating(hnd, lev, nmap, slope, length)
        q = daily.loc[cfg["gauge"], "Q"]
        q0 = float(q.median())
        obs = load_obs(os.path.join(CACHE, f"hand_{a}_obs.npz"), q, hnd, lc, drain)
        chk = load_obs(os.path.join(CACHE, f"hand_{a}_check.npz"), q, hnd, lc, drain) if cfg.get("check") else None
        M[a] = dict(g=g, z=z, lc=lc, hnd=hnd, drain=drain, lev=lev, hs=hs, geo=geo, q0=q0, slope=slope, length=length,
                    dist=dist, obs=obs, chk=chk, nsel=nsel, nmain=nmain)
        print(f"{a}: channels {nsel} ways (main {nmain}), slope {slope:.5f}, length {length / 1000:.1f} km, q0 {q0:.0f} m3/s, "
              f"river cells {drain.sum()}, obs {None if not obs else (obs['dates'], round(obs['q']))}, "
              f"check {None if not chk else (chk['dates'], round(chk['q']))}", flush=True)

    # Calibration: one roughness factor per river with a radar image of a flood. It only counts when the image has a
    # real flood on it (the best map matches at least INFORMATIVE of it): the Kabul's only image came 9 days after the
    # peak, when the water had drained. Rivers without an informative image use the geometric mean of the others.
    INFORMATIVE = 0.2
    ks = np.exp(np.linspace(np.log(0.05), np.log(20), 41))
    flats = np.arange(0.5, 10.01, 0.5)
    cal = {}
    for a, m in M.items():
        ob = m["obs"]
        if not ob:
            continue
        sc = [csi(m["lev"] <= level_for(ob["q"], m["hs"], m["geo"], k, m["q0"]), ob["water"], ob["mask"])[0] for k in ks]
        best = int(np.argmax(sc))
        fl = [csi(m["lev"] <= hh, ob["water"], ob["mask"])[0] for hh in flats]
        c = {"k": float(ks[best]), "csi": round(sc[best], 3), "used": bool(sc[best] >= INFORMATIVE), "dates": ob["dates"],
             "flow_m3s": round(ob["q"]), "radar_water_land_km2": round(float((ob["water"] & ob["mask"]).sum() * DX * DX / 1e6), 1),
             "best_fixed_height_csi": round(max(fl), 3), "best_fixed_height_m": float(flats[int(np.argmax(fl))])}
        if ob["water_unet"] is not None:      # the same map scored against the U-Net's water, for comparison
            h = level_for(ob["q"], m["hs"], m["geo"], ks[best], m["q0"])
            c["csi_vs_unet_water"] = round(csi(m["lev"] <= h, ob["water_unet"], ob["mask"])[0], 3)
        cal[a] = c
        print(f"  calibrated {a}: factor {ks[best]:.3f}, CSI {sc[best]:.3f}, used {c['used']}", flush=True)
    good = [c["k"] for c in cal.values() if c["used"]]
    kg = float(np.exp(np.mean(np.log(good)))) if good else 1.0
    for a, m in M.items():
        k = cal[a]["k"] if a in cal and cal[a]["used"] else kg
        if a in cal and not cal[a]["used"]:     # a weak check only: how the shared factor does on this image
            ob = m["obs"]
            cal[a]["csi_with_shared_factor"] = round(csi(m["lev"] <= level_for(ob["q"], m["hs"], m["geo"], kg, m["q0"]), ob["water"], ob["mask"])[0], 3)
        ck = m["chk"]
        if ck:   # independent check on another radar date: tuned factor vs the flat height tuned on the calibration image
            c = cal.setdefault(a, {})
            h = level_for(ck["q"], m["hs"], m["geo"], k, m["q0"])
            c["check"] = {"dates": ck["dates"], "flow_m3s": round(ck["q"]), "level_m": round(h, 2),
                          "radar_water_land_km2": round(float((ck["water"] & ck["mask"]).sum() * DX * DX / 1e6), 1),
                          "csi": round(csi(m["lev"] <= h, ck["water"], ck["mask"])[0], 3)}
            if "best_fixed_height_m" in c:
                c["check"]["csi_fixed_height_from_calibration"] = round(csi(m["lev"] <= c["best_fixed_height_m"], ck["water"], ck["mask"])[0], 3)
        M[a]["k"] = k
    print("calibration", json.dumps(cal), "shared factor", round(kg, 3), flush=True)

    out = {"method": "HAND (Height Above Nearest Drainage) + synthetic rating curve (Manning), 30 m Copernicus DEM, "
                     "flows on the GloFAS scale like the app's forecast",
           "radar_water": "Sentinel-1 RTC images (Microsoft Planetary Computer), water where VV is below −15 dB, cleaned with a 3×3 majority filter",
           "shared_factor": round(kg, 3), "areas": {}, "not_mapped": skipped}
    for a, m in M.items():
        cfg = AREAS[a]; g = m["g"]
        tr = tuple(g["transform"]); ny, nx = int(g["ny"]), int(g["nx"])
        k = m["k"]
        thr = metrics["gauges"][cfg["gauge"]]["thresholds"]
        scen = [(f"{T}-year", thr[f"T{T}"]) for T in (2, 5, 10, 25)]
        if m["obs"]:
            scen.append((cfg["flood"][1] + " (radar date)", m["obs"]["q"]))
        if m["chk"]:
            scen.append((cfg["check"][1] + " (check date)", m["chk"]["q"]))
        to_utm = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform
        inv = ~Affine(*tr)

        def cell(lon, lat):
            x, y = to_utm(lon, lat); c, r = inv * (x, y); i, j = int(r), int(c)
            return (i, j) if 0 <= i < ny and 0 <= j < nx else None
        osm = json.load(open(os.path.join(raw_dir(a), "osm.json"), encoding="utf-8"))
        places = []
        for e in osm["elements"]:
            if e["type"] == "node" and "place" in e.get("tags", {}):
                c = cell(e["lon"], e["lat"])
                if c:
                    t = e["tags"]; places.append({"name": t.get("name:en") or t.get("name") or "unnamed", "kind": t["place"], "lat": e["lat"], "lon": e["lon"], "cell": c})
        bl = np.load(os.path.join(raw_dir(a), "buildings.npy"))
        bc = np.array([c for c in (cell(x, y) for x, y in bl) if c], int).reshape(-1, 2)
        ppb = float(g["pop"].sum()) / max(1, len(bc))
        # people: flooded buildings x people per building where the building outlines are complete (WorldPop's 100 m
        # cells spill riverside towns into the flood); WorldPop in the flooded cells where outlines are missing
        by_buildings = ppb <= 30
        if len(bc) and places:
            dd, bnear = cKDTree(np.array([p["cell"] for p in places], float)).query(bc.astype(float))
            bfar = dd * DX > 2000
        else:
            bnear = np.zeros(len(bc), int); bfar = np.ones(len(bc), bool)
        rs = []
        for w in (e for e in osm["elements"] if e["type"] == "way" and "highway" in e.get("tags", {})):
            pts = w.get("geometry", []); br = w["tags"].get("bridge") in ("yes", "viaduct")
            major = w["tags"]["highway"] in ("motorway", "trunk", "primary", "secondary", "tertiary")
            for p1, p2 in zip(pts[:-1], pts[1:]):
                L = math.hypot((p2["lon"] - p1["lon"]) * 111320 * math.cos(math.radians(p1["lat"])), (p2["lat"] - p1["lat"]) * 111000)
                n = max(1, int(L // 30))
                for s_ in range(n):
                    f = (s_ + 0.5) / n
                    c = cell(p1["lon"] + f * (p2["lon"] - p1["lon"]), p1["lat"] + f * (p2["lat"] - p1["lat"]))
                    if c: rs.append((c[0], c[1], L / n, w["id"], br, major, w["tags"].get("name", ""), w["tags"]["highway"]))
        rs_i = np.array([r[0] for r in rs], int); rs_j = np.array([r[1] for r in rs], int)
        res = []
        for name, qv in scen:
            h = level_for(qv, m["hs"], m["geo"], k, m["q0"])
            depth = np.where(m["lev"] <= h, h - m["hnd"], 0.0)
            wet = (depth > WET) & ~m["drain"]
            bd = depth[bc[:, 0], bc[:, 1]] if len(bc) else np.zeros(0)
            bw = bd > WET
            rw = wet[rs_i, rs_j] if len(rs) else np.zeros(0, bool)
            roads_km = sum(rs[i][2] for i in np.nonzero(rw)[0] if rs[i][5]) / 1000
            bways = {rs[i][3]: rs[i][6] for i in np.nonzero(rw)[0] if rs[i][4]}     # OSM bridge way -> name
            bridges = sorted({n for n in bways.values() if n})
            vill = []
            for vi, v in enumerate(places):
                mine = (bnear == vi) & ~bfar; fl = mine & bw
                if fl.any():
                    vill.append({"name": v["name"], "kind": v["kind"], "lat": round(v["lat"], 5), "lon": round(v["lon"], 5),
                                 "depth_m": round(float(bd[fl].max()), 1), "buildings_flooded": int(fl.sum()), "buildings_total": int(mine.sum())})
            vill.sort(key=lambda x: (-x["buildings_flooded"], -x["depth_m"]))
            slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            png = f"{a}_{slug}.png"
            bounds = to_mercator_png(np.where(wet, depth, np.nan), tr, os.path.join(OUT, png), DEPTH_STOPS)
            st = {"scenario": name, "flow_m3s": int(round(qv)), "level_m": round(h, 2), "flooded_km2": round(float(wet.sum() * DX * DX / 1e6), 1),
                  "typical_distance_m": int(np.percentile(m["dist"][wet], 90)) if wet.any() else 0,
                  "buildings": int(bw.sum()), "buildings_over_1_5m": int((bd > 1.5).sum()), "people": int(round(bw.sum() * ppb)) if by_buildings else int(round(float(g["pop"][wet].sum()))),
                  "roads_km": round(roads_km, 1), "bridges": bridges[:30], "bridge_count": len(bways),
                  "bridges_unnamed": sum(1 for n in bways.values() if not n),
                  "cropland_ha": int(round(float((wet & (m["lc"] == 40)).sum() * DX * DX / 1e4))), "villages": vill[:60],
                  "village_count": len(vill), "png": png, "bounds": bounds}
            res.append(st)
            print(f"  {a} {name}: Q {qv:.0f} -> level {h:.2f} m, {st['flooded_km2']} km2, {st['buildings']} buildings, "
                  f"{st['people']} people, {st['roads_km']} km roads, {st['bridge_count']} bridges, {len(vill)} villages", flush=True)
        area = {"title": cfg["title"], "gauge": cfg["gauge"], "gauge_name": GAUGES[cfg["gauge"]]["name"], "caveat": cfg.get("caveat", ""),
                "factor": round(k, 3), "factor_source": "tuned on this river's radar image" if cal.get(a, {}).get("used") else
                "taken from " + " and ".join(AREAS[b]["title"].split(":")[0] for b in cal if cal[b].get("used")) + " (no informative radar image here)",
                "people_method": "flooded buildings x people per building" if by_buildings else "WorldPop 2020 in the flooded cells",
                "slope": round(m["slope"], 6), "reach_km": round(m["length"] / 1000, 1), "base_flow_m3s": round(m["q0"]),
                "people_per_building": round(ppb, 1), "buildings_in_area": int(len(bc)), "people_in_area": int(round(float(g["pop"].sum()))),
                "buildings_note": ("Microsoft's building outlines miss most of this area (%.0f people per outline), so building counts are far too low here" % ppb) if ppb > 30 else "",
                "rating": {"q_m3s": [round(float(x)) for x in (m["geo"] / k + m["q0"])[::4]], "level_m": [round(float(x), 2) for x in m["hs"][::4]]},
                "scenarios": res}
        if m["obs"]:
            ob = np.where(m["obs"]["water"] & np.isfinite(m["hnd"]), 1.0, np.nan)
            area["radar"] = {"dates": m["obs"]["dates"], "flow_m3s": round(m["obs"]["q"]), "png": f"{a}_radar.png",
                             "bounds": to_mercator_png(ob, tr, os.path.join(OUT, f"{a}_radar.png"), [(0.5, (255, 60, 200))]),
                             **cal[a]}
        out["areas"][a] = area
    json.dump(out, open(os.path.join(OUT, "impacts.json"), "w"), indent=1)
    json.dump({"calibration": cal, "shared_factor": kg}, open(os.path.join(ROOT, "reports", "hand_calibration.json"), "w"), indent=1)
    print("written", OUT)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "prep":
        for a in (sys.argv[2:] or AREAS): prep(a)
    elif cmd == "observe":
        for a in (sys.argv[2:] or [x for x in AREAS if AREAS[x]["flood"]]): observe(a)
    elif cmd == "observe-check":
        for a in (sys.argv[2:] or [x for x in AREAS if AREAS[x].get("check")]): observe(a, "check")
    elif cmd == "run":
        run()
