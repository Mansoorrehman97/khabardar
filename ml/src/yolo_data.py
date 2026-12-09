"""Building dataset for YOLO26-Seg from free data:
  images: Maxar Open Data Program, Pakistan floods 2022 (WorldView-2/3 and GeoEye-1, about 0.3-0.5 m; CC BY-NC 4.0)
  labels: Microsoft Global ML Building Footprints (ODbL), outlines made by Microsoft's own model from Bing imagery,
          so they are good but not perfect labels (a few metres of offset between image sources is common).
Split by place, so the test score is on ground the model never saw: Nowshera (Kabul river, Sept 2022) is the test
set, one Swat acquisition is validation, the rest is training.

   python -I ml/src/yolo_data.py      -> ml/data/raw/yolo/{images,labels}/{train,val,test}/ + data.yaml
"""
import gzip, json, math, os, random, sys, urllib.request
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RAW

D = os.path.join(RAW, "yolo")
BASE = "https://maxar-opendata.s3.amazonaws.com/events/pakistan-flooding22/ard/"
UA = {"User-Agent": "khabardar-research/1.0 (flood early warning prototype)"}
ACQ = {   # acquisition id -> (place, split); WorldView-1 (black and white) is left out
    "104001007CADF600": ("Nowshera, Kabul river (WV-3, 23 Sep 2022)", "test"),
    "10300100DA086700": ("Swat valley (WV-2, 5 Oct 2022)", "val"),
    "10300100DAB84400": ("Swat valley, Madyan side (WV-2, 14 Sep 2022)", "train"),
    "104001007D711B00": ("Mardan district (WV-3, 18 Sep 2022)", "train"),
    "104001007B8FCA00": ("Charsadda district (WV-3, 7 Oct 2022)", "train"),
    "105001002F3E6400": ("Upper Swat (GeoEye-1, 8 Oct 2022)", "train"),
    "105001002F4D9B00": ("Upper Swat, Kalam side (GeoEye-1, 11 Oct 2022)", "train"),
    "105001002F4D9C00": ("Upper Swat (GeoEye-1, 11 Oct 2022)", "train"),
    "105001002F4D9A00": ("Upper Swat (GeoEye-1, 11 Oct 2022)", "train"),
}
CHIP = 640
PER_TILE = {"train": 18, "val": 25, "test": 30}
TILES_PER_ACQ = 4


def get(url, binary=False):
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
                b = r.read()
                return b if binary else json.loads(b)
        except Exception as e:
            print("  retry", url[-60:], e, flush=True)
    raise RuntimeError(url)


def tiles():
    out = []
    for acq, (place, split) in ACQ.items():
        col = get(BASE + f"acquisition_collections/{acq}_collection.json")
        for l in col["links"]:
            if l["rel"] != "item":
                continue
            it = get(BASE + l["href"].replace("../", ""))
            href = it["assets"]["visual"]["href"]
            href = BASE + l["href"].replace("../", "").rsplit("/", 1)[0] + "/" + href.lstrip("./")
            out.append({"acq": acq, "place": place, "split": split, "bbox": it["bbox"], "href": href,
                        "off_nadir": it["properties"].get("view:off_nadir"), "gsd": it["properties"].get("gsd"),
                        "epsg": it["properties"]["proj:epsg"]})
    return out


def quadkey(lat, lon, z):
    x = int((lon + 180) / 360 * 2 ** z)
    y = int((1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * 2 ** z)
    return "".join(str((1 if x & (1 << (i - 1)) else 0) + (2 if y & (1 << (i - 1)) else 0)) for i in range(z, 0, -1))


def footprints(tl):
    path = os.path.join(D, "buildings.geojsonl")
    if os.path.exists(path):
        return path
    from shapely.geometry import shape
    links = get("https://minedbuildings.z5.web.core.windows.net/global-buildings/dataset-links.csv", binary=True).decode()
    need = set()
    for t in tl:
        b = t["bbox"]
        for la in np.linspace(b[1], b[3], 3):
            for lo in np.linspace(b[0], b[2], 3):
                need.add(quadkey(la, lo, 9))
    rows = [r.split(",") for r in links.splitlines()[1:]]
    urls = [r[2] for r in rows if len(r) > 2 and r[0] == "Pakistan" and r[1] in need]
    print("footprint files", len(urls), flush=True)
    boxes = [t["bbox"] for t in tl]
    with open(path, "w") as f:
        for u in urls:
            for line in gzip.decompress(get(u, binary=True)).decode().splitlines():
                g = json.loads(line)["geometry"]
                c = shape(g).centroid
                if any(b[0] <= c.x <= b[2] and b[1] <= c.y <= b[3] for b in boxes):
                    f.write(json.dumps(g) + "\n")
    return path


def main():
    import rasterio
    from rasterio.windows import Window
    from pyproj import Transformer
    from shapely.geometry import shape, box
    from shapely.ops import transform as stransform
    from PIL import Image
    os.makedirs(D, exist_ok=True)
    tl_path = os.path.join(D, "tiles.json")
    tl = json.load(open(tl_path)) if os.path.exists(tl_path) else tiles()
    json.dump(tl, open(tl_path, "w"), indent=1)
    print("tiles", len(tl), flush=True)
    polys = [shape(json.loads(l)) for l in open(footprints(tl))]
    cen = np.array([[p.centroid.x, p.centroid.y] for p in polys])
    print("footprints", len(polys), flush=True)
    for s in ("train", "val", "test"):
        os.makedirs(os.path.join(D, "images", s), exist_ok=True); os.makedirs(os.path.join(D, "labels", s), exist_ok=True)
    random.seed(0)
    by_acq = {}
    for t in tl:
        b = t["bbox"]
        inside = np.nonzero((cen[:, 0] >= b[0]) & (cen[:, 0] <= b[2]) & (cen[:, 1] >= b[1]) & (cen[:, 1] <= b[3]))[0]
        t["n"] = len(inside); t["idx"] = inside
        by_acq.setdefault(t["acq"], []).append(t)
    meta = {"acquisitions": {}, "chips": {"train": 0, "val": 0, "test": 0}, "objects": {"train": 0, "val": 0, "test": 0}}
    for acq, ts in by_acq.items():
        ts = sorted([t for t in ts if t["n"] >= 150], key=lambda t: -t["n"])[:TILES_PER_ACQ]
        place, split = ACQ[acq]
        meta["acquisitions"][acq] = {"place": place, "split": split, "tiles": len(ts), "buildings": int(sum(t["n"] for t in ts))}
        for ti, t in enumerate(ts):
            fwd = Transformer.from_crs("EPSG:4326", f"EPSG:{t['epsg']}", always_xy=True).transform
            try:
                src = rasterio.open(t["href"])
            except Exception as e:
                print("  cannot open", t["href"][-50:], e, flush=True); continue
            with src:
                inv = ~src.transform
                picks = random.sample(list(t["idx"]), min(PER_TILE[split] * 3, len(t["idx"])))
                made = 0
                for k in picks:
                    if made >= PER_TILE[split]:
                        break
                    x, y = fwd(*cen[k]); col, row = inv * (x, y)
                    c0 = int(col - CHIP / 2 + random.randint(-150, 150)); r0 = int(row - CHIP / 2 + random.randint(-150, 150))
                    if c0 < 0 or r0 < 0 or c0 + CHIP > src.width or r0 + CHIP > src.height:
                        continue
                    win = Window(c0, r0, CHIP, CHIP)
                    img = src.read([1, 2, 3], window=win)
                    if (img.max(0) == 0).mean() > 0.05:          # outside the image footprint
                        continue
                    T = src.window_transform(win); Ti = ~T
                    x0, y0 = T * (0, 0); x1, y1 = T * (CHIP, CHIP)
                    # footprints in this chip (lon/lat -> image CRS -> pixels), clipped to the chip
                    lon0, lat0 = Transformer.from_crs(f"EPSG:{t['epsg']}", "EPSG:4326", always_xy=True).transform(min(x0, x1), min(y0, y1))
                    lon1, lat1 = Transformer.from_crs(f"EPSG:{t['epsg']}", "EPSG:4326", always_xy=True).transform(max(x0, x1), max(y0, y1))
                    near = np.nonzero((cen[:, 0] > lon0 - 0.0005) & (cen[:, 0] < lon1 + 0.0005) & (cen[:, 1] > lat0 - 0.0005) & (cen[:, 1] < lat1 + 0.0005))[0]
                    chip_box = box(0, 0, CHIP, CHIP)
                    lines = []
                    for j in near:
                        pp = stransform(lambda X, Y, Z=None: Ti * fwd(X, Y), polys[j]).intersection(chip_box)
                        if pp.is_empty or pp.area < 30:
                            continue
                        geoms = getattr(pp, "geoms", [pp])
                        for gg in geoms:
                            if gg.geom_type != "Polygon" or gg.area < 30:
                                continue
                            xy = np.array(gg.exterior.coords)[:-1] / CHIP
                            lines.append("0 " + " ".join(f"{v:.4f}" for v in np.clip(xy, 0, 1).ravel()))
                    if not lines:
                        continue
                    name = f"{acq}_{ti}_{made:02d}"
                    Image.fromarray(np.moveaxis(img, 0, -1)).save(os.path.join(D, "images", split, name + ".jpg"), quality=92)
                    open(os.path.join(D, "labels", split, name + ".txt"), "w").write("\n".join(lines) + "\n")
                    made += 1; meta["chips"][split] += 1; meta["objects"][split] += len(lines)
            print(f"  {acq} tile {ti}: {made} chips ({split})", flush=True)
    open(os.path.join(D, "data.yaml"), "w").write(f"path: {D}\ntrain: images/train\nval: images/val\ntest: images/test\nnames:\n  0: building\n")
    json.dump(meta, open(os.path.join(D, "meta.json"), "w"), indent=1)
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
