"""YOLO26-Seg infrastructure module: finds buildings, bridges and roads in drone or high-resolution satellite images
(GeoTIFF or JPG/PNG) and writes georeferenced polygons that the exposure step can count.

Why it is a module and not the main building source: Pakistan already has AI building outlines (Microsoft / Google /
OpenStreetMap), which Khabardar's exposure step uses. YOLO26-Seg is for NEW images: after-flood drone surveys,
bridges and damaged buildings, places the open datasets miss.

   python -I ml/src/infra_yolo.py smoke                       -> checks the pipeline on Ultralytics' sample image
   python -I ml/src/infra_yolo.py train data.yaml [epochs] [imgsz] [batch] [workers] [hours]  -> fine-tunes on a YOLO-seg dataset (see yolo_data.py)
   python -I ml/src/infra_yolo.py evaluate data.yaml [weights|-] [imgsz]  -> val/test scores + picture for the AI Models page
   python -I ml/src/infra_yolo.py detect image.tif [weights]  -> polygons -> ml/runs/infra/<image>.geojson

Licence: Ultralytics YOLO26 is AGPL-3.0. Khabardar's code is public, which meets AGPL for this project; a closed
government deployment would need Ultralytics' Enterprise licence (or an Apache-2.0 model such as RF-DETR instead).
Training data options (check each licence): SpaceNet 2 buildings (CC BY-SA 4.0, AWS open data), OpenEarthMap,
or PDMA drone imagery labelled for Pakistan.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RUNS, ROOT, OUT_WEB, WEIGHTS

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


def train(data_yaml, epochs=50, imgsz=640, batch=4, workers=0, hours=None):
    """CPU training. Chips of crowded towns hold hundreds of buildings, and their masks use a lot of memory: batch 4 and
    no loader processes keep it inside an 8 GB laptop. On a 16 GB GitHub runner (.github/workflows/train-models.yml):
    batch 8, 2 loader processes, and a time limit in hours (the learning-rate schedule is fitted to it)."""
    m = _model("yolo26n-seg.pt")
    kw = {"time": float(hours)} if hours else {}
    m.train(data=data_yaml, epochs=int(epochs), imgsz=int(imgsz), project=OUT, name="train", exist_ok=True, device="cpu",
            batch=int(batch), workers=int(workers), patience=15, plots=True, seed=0, **kw)


def evaluate(data_yaml, weights=None, imgsz=512):
    """Score the trained model on the validation and test places (test = Nowshera, never seen in training) and write
    the numbers for the AI Models page, plus a picture: image, Microsoft outlines (the labels), YOLO's outlines."""
    import numpy as np
    from PIL import Image, ImageDraw
    import shutil
    w = weights or os.path.join(OUT, "train", "weights", "best.pt")
    imgsz = int(imgsz)
    m = _model(w)
    if not weights:      # publish the trained weights (optimizer already stripped by Ultralytics, about 6 MB)
        shutil.copy(w, os.path.join(WEIGHTS, "yolo_buildings.pt"))
    res = {}
    for split in ("val", "test"):
        r = m.val(data=data_yaml, split=split, imgsz=imgsz, batch=4, device="cpu", workers=0, plots=False, verbose=False,
                  project=OUT, name=f"eval_{split}", exist_ok=True)
        res[split] = {"mask_map50": round(float(r.seg.map50), 3), "mask_map50_95": round(float(r.seg.map), 3),
                      "mask_precision": round(float(r.seg.mp), 3), "mask_recall": round(float(r.seg.mr), 3),
                      "box_map50": round(float(r.box.map50), 3)}
        print(split, res[split], flush=True)
    root = os.path.dirname(os.path.abspath(data_yaml))
    # Building AREA agreement, pixel by pixel. mAP needs each building matched one to one (overlap above 50%), but
    # Microsoft's outlines often join several touching houses into one block and can sit a few metres off Maxar's image,
    # so a per-building score punishes outlines that are right on the roof. Pixel overlap is the fairer second measure.
    # YOLO's confidence scores run low on these images, so the cut-off is chosen on the VALIDATION place only (never on
    # the test town): the best area F1 among cut-offs that draw at most 25% more outlines than there are labelled buildings.
    CONFS = [0.05, 0.1, 0.15, 0.2, 0.25]

    def pixel_scores(split):
        ld, idr = os.path.join(root, "labels", split), os.path.join(root, "images", split)
        acc = {c: [0, 0, 0, 0] for c in CONFS}; n_lab = 0
        for f in sorted(os.listdir(ld)):
            im = Image.open(os.path.join(idr, f[:-4] + ".jpg")).convert("RGB"); S = im.size[0]
            L = Image.new("L", (S, S), 0); d = ImageDraw.Draw(L)
            for line in open(os.path.join(ld, f)):
                v = [float(x) * S for x in line.split()[1:]]
                if len(v) >= 6: d.polygon(list(zip(v[0::2], v[1::2])), fill=1); n_lab += 1
            L = np.array(L, bool)
            p = m.predict(im, imgsz=imgsz, conf=min(CONFS), verbose=False, max_det=1000)[0]
            polys = list(p.masks.xy) if p.masks is not None else []
            cf = p.boxes.conf.numpy() if p.masks is not None else []
            for c in CONFS:
                P = Image.new("L", (S, S), 0); d = ImageDraw.Draw(P); n = 0
                for poly, k in zip(polys, cf):
                    if k >= c and len(poly) >= 3: d.polygon([tuple(map(float, q)) for q in poly], fill=1); n += 1
                P = np.array(P, bool); t = acc[c]
                t[0] += int((L & P).sum()); t[1] += int((P & ~L).sum()); t[2] += int((L & ~P).sum()); t[3] += n
        out = {}
        for c, (tp, fp, fn, n) in acc.items():
            pr, rc = tp / max(1, tp + fp), tp / max(1, tp + fn)
            out[c] = {"pixel_iou": round(tp / max(1, tp + fp + fn), 3), "pixel_precision": round(pr, 3), "pixel_recall": round(rc, 3),
                      "pixel_f1": round(2 * pr * rc / max(1e-9, pr + rc), 3), "buildings_labelled": n_lab, "buildings_found": n}
        return out

    pv = pixel_scores("val")
    ok = [c for c in CONFS if pv[c]["buildings_found"] <= 1.25 * pv[c]["buildings_labelled"]] or CONFS[-1:]
    conf = max(ok, key=lambda c: pv[c]["pixel_f1"])
    pt = pixel_scores("test")
    res["val"].update(pv[conf]); res["test"].update(pt[conf])
    res["conf_sweep_val"] = {str(c): v for c, v in pv.items()}
    print("chosen cut-off", conf, "| val", pv[conf], "| test", pt[conf], flush=True)
    meta = json.load(open(os.path.join(root, "meta.json")))
    args = {}
    prev = os.path.join(OUT_WEB, "yolo", "metrics.json")
    ap = os.path.join(OUT, "train", "args.yaml")
    if weights and os.path.exists(prev):     # re-scoring published weights: keep the facts of the run that trained them
        pm = json.load(open(prev)); args = {"epochs": str(pm.get("epochs", 0)), "imgsz": str(pm.get("imgsz", 640))}
    elif os.path.exists(ap):
        for line in open(ap):
            k, _, v = line.partition(":"); args[k.strip()] = v.strip()
    rc = os.path.join(OUT, "train", "results.csv")          # epochs actually run (a time limit can end training early)
    if not weights and os.path.exists(rc):
        args["epochs"] = str(max(0, sum(1 for _ in open(rc)) - 1))
    out = {"model": "YOLO26n-seg, fine-tuned from the COCO weights", "classes": ["building"],
           "images": "Maxar Open Data Program, Pakistan floods 2022 (WorldView-2/3, GeoEye-1; CC BY-NC 4.0)",
           "labels": "Microsoft Global ML Building Footprints (ODbL)", "epochs": int(args.get("epochs", 0) or 0),
           "imgsz": int(args.get("imgsz", 640) or 640), "conf": conf,
           "conf_rule": "chosen on the validation place (Swat): best building-area F1 among cut-offs that draw at most 25% more outlines than labelled buildings",
           "chips": meta["chips"], "objects": meta["objects"],
           "acquisitions": meta["acquisitions"],
           "label_note": ("The labels are Microsoft's own AI outlines, not a survey. They often join touching houses into one block, "
                          "and in some places sit a few metres off Maxar's image (about 4 m at Charsadda; within 1 m at Nowshera, "
                          "the test town). The per-building score (mAP50) needs each building matched one to one, so it reads low "
                          "even where YOLO's outline sits on the roof; the pixel overlap measures the building area found."),
           **{k: v for k, v in res.items() if k in ("val", "test")}, "conf_sweep_val": res["conf_sweep_val"]}
    # demo picture from three test chips with the most buildings
    lab_dir, img_dir = os.path.join(root, "labels", "test"), os.path.join(root, "images", "test")
    names = sorted(os.listdir(lab_dir), key=lambda f: -sum(1 for _ in open(os.path.join(lab_dir, f))))[:3]
    rows = []
    for f in names:
        im = Image.open(os.path.join(img_dir, f[:-4] + ".jpg")).convert("RGB"); S = im.size[0]
        lab = im.copy(); d = ImageDraw.Draw(lab)
        for line in open(os.path.join(lab_dir, f)):
            v = [float(x) * S for x in line.split()[1:]]
            if len(v) >= 6: d.polygon(list(zip(v[0::2], v[1::2])), outline=(255, 210, 0), width=2)
        pr = im.copy(); d = ImageDraw.Draw(pr)
        p = m.predict(im, imgsz=imgsz, conf=conf, verbose=False, max_det=1000)[0]
        n = 0
        for poly in (p.masks.xy if p.masks is not None else []):
            if len(poly) >= 3: d.polygon([tuple(map(float, q)) for q in poly], outline=(0, 230, 255), width=2); n += 1
        rows.append([im, lab, pr])
    S = 420
    sheet = Image.new("RGB", (3 * S + 20, len(rows) * S + 10 * (len(rows) - 1)), (11, 23, 38))
    for i, row in enumerate(rows):
        for j, im in enumerate(row):
            sheet.paste(im.resize((S, S)), (j * (S + 10), i * (S + 10)))
    web = os.path.join(OUT_WEB, "yolo")
    os.makedirs(web, exist_ok=True)
    sheet.save(os.path.join(web, "buildings_test.jpg"), quality=85)
    json.dump(out, open(os.path.join(web, "metrics.json"), "w"), indent=1)
    rep = os.path.join(ROOT, "reports")
    json.dump(out, open(os.path.join(rep, "yolo_metrics.json"), "w"), indent=1)
    print("written", web)


def detect(image, weights=None, tile=1024, conf=None):
    """Detect on a (possibly huge) GeoTIFF by tiling; returns a GeoJSON FeatureCollection in WGS84. The confidence
    cut-off defaults to the one chosen on the validation place by evaluate()."""
    import numpy as np
    if conf is None:
        mp = os.path.join(OUT_WEB, "yolo", "metrics.json")
        conf = json.load(open(mp)).get("conf", 0.25) if os.path.exists(mp) else 0.25
    conf = float(conf)
    pub = os.path.join(WEIGHTS, "yolo_buildings.pt")
    m = _model(weights or (pub if os.path.exists(pub) else os.path.join(OUT, "train", "weights", "best.pt")))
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
    elif cmd == "train": train(*sys.argv[2:8])
    elif cmd == "evaluate": evaluate(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] != "-" else None, *sys.argv[4:5])
    elif cmd == "detect": detect(*sys.argv[2:4])
