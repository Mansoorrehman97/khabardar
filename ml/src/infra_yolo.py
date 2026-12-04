"""YOLO26-Seg infrastructure module: finds buildings, bridges and roads in drone or high-resolution satellite images
(GeoTIFF or JPG/PNG) and writes georeferenced polygons that the exposure step can count.

Why it is a module and not the main building source: Pakistan already has AI building outlines (Microsoft / Google /
OpenStreetMap), which Khabardar's exposure step uses. YOLO26-Seg is for NEW images: after-flood drone surveys,
bridges and damaged buildings, places the open datasets miss.

   python -I ml/src/infra_yolo.py smoke                       -> checks the pipeline on Ultralytics' sample image
   python -I ml/src/infra_yolo.py train data.yaml [epochs]    -> fine-tunes on a YOLO-seg dataset (building / bridge / road)
   python -I ml/src/infra_yolo.py detect image.tif [weights]  -> polygons -> ml/runs/infra/<image>.geojson

Licence: Ultralytics YOLO26 is AGPL-3.0. Khabardar's code is public, which meets AGPL for this project; a closed
government deployment would need Ultralytics' Enterprise licence (or an Apache-2.0 model such as RF-DETR instead).
Training data options (check each licence): SpaceNet 2 buildings (CC BY-SA 4.0, AWS open data), OpenEarthMap,
or PDMA drone imagery labelled for Pakistan.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RUNS

OUT = os.path.join(RUNS, "infra"); os.makedirs(OUT, exist_ok=True)
CLASSES = ["building", "bridge", "road"]


def _model(weights):
    from ultralytics import YOLO
    return YOLO(weights)


def smoke():
    """Run the pretrained YOLO26n-seg (COCO classes) on Ultralytics' sample image to prove the pipeline end to end."""
    m = _model("yolo26n-seg.pt")
    res = m.predict("https://ultralytics.com/images/bus.jpg", imgsz=640, verbose=False)[0]
    names = [res.names[int(c)] for c in res.boxes.cls]
    out = {"ok": True, "model": "yolo26n-seg.pt (COCO)", "detections": len(names), "classes": sorted(set(names)),
           "masks": 0 if res.masks is None else int(res.masks.data.shape[0])}
    json.dump(out, open(os.path.join(OUT, "smoke.json"), "w"), indent=1)
    print(out)


def train(data_yaml, epochs=50, imgsz=640):
    m = _model("yolo26n-seg.pt")
    m.train(data=data_yaml, epochs=int(epochs), imgsz=imgsz, project=OUT, name="train", device="cpu", batch=8)


def detect(image, weights=None, tile=1024, conf=0.35):
    """Detect on a (possibly huge) GeoTIFF by tiling; returns a GeoJSON FeatureCollection in WGS84."""
    import numpy as np
    m = _model(weights or os.path.join(OUT, "train", "weights", "best.pt"))
    feats = []
    if image.lower().endswith((".tif", ".tiff")):
        import rasterio
        from rasterio.warp import transform as wtransform
        with rasterio.open(image) as src:
            for r in range(0, src.height, tile):
                for c in range(0, src.width, tile):
                    win = rasterio.windows.Window(c, r, min(tile, src.width - c), min(tile, src.height - r))
                    arr = src.read([1, 2, 3], window=win)
                    img = np.moveaxis(arr, 0, -1)
                    if img.max() > 255: img = (255 * img / max(1, img.max())).astype("uint8")
                    res = m.predict(img, imgsz=min(tile, 1280), conf=conf, verbose=False)[0]
                    if res.masks is None: continue
                    T = src.window_transform(win)
                    for poly, cls, cf in zip(res.masks.xy, res.boxes.cls, res.boxes.conf):
                        xs, ys = zip(*[T * (float(x), float(y)) for x, y in poly])
                        lon, lat = wtransform(src.crs, "EPSG:4326", list(xs), list(ys))
                        ring = [[round(a, 7), round(b, 7)] for a, b in zip(lon, lat)]
                        feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring + ring[:1]]},
                                      "properties": {"class": res.names[int(cls)], "confidence": round(float(cf), 2)}})
    else:
        res = m.predict(image, conf=conf, verbose=False)[0]
        for poly, cls, cf in zip(res.masks.xy if res.masks is not None else [], res.boxes.cls, res.boxes.conf):
            ring = [[float(x), float(y)] for x, y in poly]
            feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring + ring[:1]]},
                          "properties": {"class": res.names[int(cls)], "confidence": round(float(cf), 2), "pixel_coords": True}})
    fc = {"type": "FeatureCollection", "features": feats}
    out = os.path.join(OUT, os.path.splitext(os.path.basename(image))[0] + ".geojson")
    json.dump(fc, open(out, "w"))
    print(len(feats), "objects ->", out)
    return fc


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "smoke": smoke()
    elif cmd == "train": train(*sys.argv[2:4])
    elif cmd == "detect": detect(*sys.argv[2:4])
