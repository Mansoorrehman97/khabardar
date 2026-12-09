"""Extra files for the AI Models page (web/models.html):
   - web/data/model/river_metrics.json   : test scores for every gauge, model and lead time
   - web/data/model/events_lead{1,3}.png  : event plots (copied from ml/reports)
   - web/data/model/swat/anim_<scenario>.png : flood growth over time, encoded per pixel
         R = arrival time x 4 (hours, 0.25 h steps), G = max depth x 40 (m), A = 255 where it floods
   - web/data/model/unet/examples.png    : radar image | true water | U-Net | classic threshold, for test chips
   - web/data/model/yolo/smoke.jpg        : YOLO26-Seg masks on the sample image
   ml/.venv/Scripts/python -I ml/src/page_assets.py
"""
import json, os, shutil, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import ROOT, CACHE, RUNS, WEIGHTS, OUT_WEB, GAUGES

WET = 0.15


def river_metrics():
    m = json.load(open(os.path.join(ROOT, "reports", "metrics.json")))
    out = {"test_period": m["test_period"], "summary_mean_NSE": m["summary_mean_NSE"], "gauges": {}}
    for g, v in m["gauges"].items():
        out["gauges"][g] = {"name": v["name"], "thresholds": v["thresholds"], "samples": v["samples"],
                            "skill": {k: [{x: L[x] for x in ("lead", "NSE", "KGE", "POD", "FAR", "CSI")} for L in leads]
                                      for k, leads in v["skill"].items()}}
    json.dump(out, open(os.path.join(OUT_WEB, "river_metrics.json"), "w"), indent=1)
    for L in (1, 3):
        shutil.copy(os.path.join(ROOT, "reports", f"events_lead{L}.png"), os.path.join(OUT_WEB, f"events_lead{L}.png"))
    print("river metrics + event plots")


def flood_animation():
    import rasterio
    from rasterio.warp import reproject, Resampling, calculate_default_transform
    from rasterio.transform import Affine
    from pyproj import Transformer
    from PIL import Image
    g = np.load(os.path.join(CACHE, "swat_grid.npz")); r = np.load(os.path.join(CACHE, "swat_runs.npz"))
    tr = Affine(*g["transform"]); river = r["river"]
    h, w = river.shape
    dst_tr, dw, dh = calculate_default_transform("EPSG:32643", "EPSG:3857", w, h, *rasterio.transform.array_bounds(h, w, tr))
    inv = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True).transform
    west, north = dst_tr * (0, 0); east, south = dst_tr * (dw, dh)
    (lo1, la1), (lo2, la2) = inv(west, south), inv(east, north)
    bounds = [[round(la1, 5), round(lo1, 5)], [round(la2, 5), round(lo2, 5)]]
    meta = {"bounds": bounds, "encoding": "R = arrival hours x 4, G = max depth m x 40, A = 255 where flooded", "scenarios": []}
    for name in r["names"]:
        maxd = r[f"{name}__maxd"]; arr = r[f"{name}__arrival"]
        wet = (maxd > WET) & ~river & np.isfinite(arr)
        out = {}
        for key, a in (("arr", np.where(wet, arr, np.nan)), ("dep", np.where(wet, maxd, np.nan))):
            o = np.full((dh, dw), np.nan, np.float32)
            reproject(a.astype(np.float32), o, src_transform=tr, src_crs="EPSG:32643", dst_transform=dst_tr, dst_crs="EPSG:3857",
                      resampling=Resampling.nearest, src_nodata=np.nan, dst_nodata=np.nan)
            out[key] = o
        m = np.isfinite(out["arr"]) & np.isfinite(out["dep"])
        rgba = np.zeros((dh, dw, 4), np.uint8)
        rgba[..., 0] = np.clip(np.nan_to_num(out["arr"]) * 4, 0, 255).astype(np.uint8)
        rgba[..., 1] = np.clip(np.nan_to_num(out["dep"]) * 40, 0, 255).astype(np.uint8)
        rgba[..., 3] = np.where(m, 255, 0)
        slug = str(name).replace("-", "_")
        Image.fromarray(rgba, "RGBA").save(os.path.join(OUT_WEB, "swat", f"anim_{slug}.png"), optimize=True)
        meta["scenarios"].append({"scenario": str(name), "png": f"anim_{slug}.png",
                                  "max_arrival_h": round(float(np.nanmax(out["arr"][m])) if m.any() else 0, 1)})
    json.dump(meta, open(os.path.join(OUT_WEB, "swat", "anim.json"), "w"), indent=1)
    print("flood animation frames", len(meta["scenarios"]))


def unet_examples(n=4):
    import torch, matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import unet as U
    X, Y = U.load_split("test")
    net = U.UNet(); net.load_state_dict(torch.load(os.path.join(WEIGHTS, "unet.pt"), weights_only=True)); net.eval()
    with torch.no_grad():
        P = np.concatenate([torch.sigmoid(net(torch.from_numpy(X[i:i + 4]))).numpy()[:, 0] for i in range(0, len(X), 4)])
    frac = np.array([np.mean(y == 1) for y in Y]); valid = np.array([np.mean(y >= 0) for y in Y])
    cand = [i for i in np.argsort(-frac) if valid[i] > 0.9 and 0.08 < frac[i] < 0.6]
    pick = [cand[k] for k in np.linspace(0, len(cand) - 1, n).astype(int)] if len(cand) >= n else list(np.argsort(-frac)[:n])
    fig, axes = plt.subplots(n, 4, figsize=(11, 2.8 * n))
    rows = []
    for r_, i in enumerate(pick):
        vv = X[i, 0] * U.STD[0] + U.MEAN[0]
        pred = P[i] > 0.5; thr = vv < -15; y = Y[i]
        s_u = U.scores(pred, y); s_t = U.scores(thr, y)
        def show(ax, img, title, cmap="Blues"):
            ax.imshow(img, cmap=cmap, vmin=0, vmax=1, interpolation="nearest"); ax.set_title(title, fontsize=9); ax.axis("off")
        axes[r_, 0].imshow(vv, cmap="gray", vmin=-25, vmax=0); axes[r_, 0].set_title("Sentinel-1 radar (VV)", fontsize=9); axes[r_, 0].axis("off")
        show(axes[r_, 1], np.where(y < 0, 0.15, y == 1), "True water (hand label)")
        show(axes[r_, 2], pred.astype(float), f"U-Net (IoU {s_u['iou']})")
        show(axes[r_, 3], thr.astype(float), f"Classic threshold (IoU {s_t['iou']})")
        rows.append({"unet_iou": s_u["iou"], "threshold_iou": s_t["iou"]})
    fig.suptitle("U-Net on test chips it never saw in training (Sen1Floods11). Dark = radar sees smooth water.", fontsize=10)
    fig.tight_layout(); os.makedirs(os.path.join(OUT_WEB, "unet"), exist_ok=True)
    fig.savefig(os.path.join(OUT_WEB, "unet", "examples.png"), dpi=90); plt.close(fig)
    json.dump(rows, open(os.path.join(OUT_WEB, "unet", "examples.json"), "w"))
    print("unet examples", rows)


def yolo_example():
    from ultralytics import YOLO
    from PIL import Image
    w = os.path.join(RUNS, "yolo26n-seg.pt")
    img = os.path.join(RUNS, "bus.jpg")
    res = YOLO(w).predict(img, imgsz=640, verbose=False)[0]
    os.makedirs(os.path.join(OUT_WEB, "yolo"), exist_ok=True)
    Image.fromarray(res.plot()[..., ::-1]).save(os.path.join(OUT_WEB, "yolo", "smoke.jpg"), quality=82)
    names = [res.names[int(c)] for c in res.boxes.cls]
    json.dump({"model": "yolo26n-seg (COCO, not yet trained on buildings)", "objects": names,
               "confidence": [round(float(c), 2) for c in res.boxes.conf]}, open(os.path.join(OUT_WEB, "yolo", "smoke.json"), "w"))
    print("yolo example", names)


if __name__ == "__main__":
    steps = {"river": river_metrics, "anim": flood_animation, "unet": unet_examples, "yolo": yolo_example}
    for k in (sys.argv[1:] or steps):      # e.g. "page_assets.py unet" redoes only the U-Net examples
        steps[k]()
