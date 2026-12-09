"""U-Net flood-water segmentation from Sentinel-1 radar (VV + VH), trained on Sen1Floods11 hand-labelled chips.

   python -I ml/src/unet.py download   -> ml/data/raw/sen1floods11/ (S1Hand + LabelHand + split lists, about 1 GB)
   python -I ml/src/unet.py train      -> ml/runs/unet.pt, test scores in ml/reports/unet_metrics.json
   python -I ml/src/unet.py infer      -> water maps for Pakistan flood dates from Sentinel-1 RTC (Microsoft Planetary
                                          Computer), web/data/model/unet/*.png + flood_maps.json
"""
import csv, io, json, math, os, sys, time, urllib.request
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RAW, RUNS, ROOT, OUT_WEB, WEIGHTS

BASE = "https://storage.googleapis.com/sen1floods11/v1.1"
D = os.path.join(RAW, "sen1floods11")
UA = {"User-Agent": "khabardar-research/1.0 (flood early warning prototype)"}


def http(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
                return r.read()
        except Exception as e:
            print("  retry", url[-60:], e, flush=True); time.sleep(10 * (i + 1))
    raise RuntimeError(url)


def split_names(split):
    txt = open(os.path.join(D, f"flood_{split}_data.csv")).read().splitlines()
    return [row.split(",")[0].replace("_S1Hand.tif", "") for row in txt if row.strip()]


def download():
    os.makedirs(os.path.join(D, "S1Hand"), exist_ok=True); os.makedirs(os.path.join(D, "LabelHand"), exist_ok=True)
    for split in ("train", "valid", "test"):
        p = os.path.join(D, f"flood_{split}_data.csv")
        if not os.path.exists(p):
            open(p, "wb").write(http(f"{BASE}/splits/flood_handlabeled/flood_{split}_data.csv"))
    names = sorted({n for s in ("train", "valid", "test") for n in split_names(s)})
    print("chips", len(names), flush=True)
    for k, n in enumerate(names):
        for sub, suf in (("S1Hand", "S1Hand"), ("LabelHand", "LabelHand")):
            p = os.path.join(D, sub, f"{n}_{suf}.tif")
            if not os.path.exists(p):
                open(p, "wb").write(http(f"{BASE}/data/flood_events/HandLabeled/{sub}/{n}_{suf}.tif"))
        if k % 50 == 0: print(" ", k, n, flush=True)
    print("download done")


# --------------------------------------------------------------------------------------------- model
import torch
import torch.nn as nn
import torch.nn.functional as F
torch.set_num_threads(int(os.environ.get("KH_THREADS", max(1, (os.cpu_count() or 4) - 2))))


def block(ci, co):
    return nn.Sequential(nn.Conv2d(ci, co, 3, padding=1), nn.BatchNorm2d(co), nn.ReLU(inplace=True),
                         nn.Conv2d(co, co, 3, padding=1), nn.BatchNorm2d(co), nn.ReLU(inplace=True))


class UNet(nn.Module):
    def __init__(self, cin=2, base=16):
        super().__init__()
        c = [base, base * 2, base * 4, base * 8, base * 16]
        self.e = nn.ModuleList([block(cin, c[0]), block(c[0], c[1]), block(c[1], c[2]), block(c[2], c[3]), block(c[3], c[4])])
        self.up = nn.ModuleList([nn.ConvTranspose2d(c[i + 1], c[i], 2, stride=2) for i in range(4)])
        self.d = nn.ModuleList([block(c[i] * 2, c[i]) for i in range(4)])
        self.out = nn.Conv2d(c[0], 1, 1)

    def forward(self, x):
        skips = []
        for i, b in enumerate(self.e):
            x = b(x)
            if i < 4:
                skips.append(x); x = F.max_pool2d(x, 2)
        for i in reversed(range(4)):
            x = self.up[i](x); x = self.d[i](torch.cat([x, skips[i]], 1))
        return self.out(x)


MEAN, STD = np.array([-10.4, -17.2], np.float32), np.array([4.0, 4.6], np.float32)   # VV, VH in dB (typical land/water mix)


def norm_db(vv_vh_db):
    x = np.nan_to_num(vv_vh_db, nan=-25.0).clip(-35, 5)
    return ((x - MEAN[:, None, None]) / STD[:, None, None]).astype(np.float32)


def load_split(split):
    import rasterio
    X, Y = [], []
    for n in split_names(split):
        with rasterio.open(os.path.join(D, "S1Hand", f"{n}_S1Hand.tif")) as s:
            x = s.read().astype(np.float32)            # (2, 512, 512) VV, VH in dB
        with rasterio.open(os.path.join(D, "LabelHand", f"{n}_LabelHand.tif")) as s:
            y = s.read(1).astype(np.int16)              # -1 no data, 0 not water, 1 water
        X.append(norm_db(x)); Y.append(y)
    return np.stack(X), np.stack(Y)


def loss_fn(logit, y):
    m = (y >= 0).float(); t = (y == 1).float()
    bce = (F.binary_cross_entropy_with_logits(logit, t, reduction="none") * m).sum() / m.sum().clamp(min=1)
    p = torch.sigmoid(logit) * m
    dice = 1 - (2 * (p * t).sum() + 1) / (p.sum() + (t * m).sum() + 1)
    return bce + dice


def scores(pred, y):
    m = y >= 0; p = pred[m]; t = y[m] == 1
    tp = np.sum(p & t); fp = np.sum(p & ~t); fn = np.sum(~p & t)
    return {"iou": round(float(tp / max(1, tp + fp + fn)), 3), "f1": round(float(2 * tp / max(1, 2 * tp + fp + fn)), 3),
            "precision": round(float(tp / max(1, tp + fp)), 3), "recall": round(float(tp / max(1, tp + fn)), 3)}


def augment(x):
    """Make a training crop look like other radar products: a random overall gain (whole image, +-4 dB: calibration
    and gamma0/sigma0 differences), extra speckle, and sometimes a coarser resolution (2x or 3x), so that wide water
    areas fill the crop the way they do in 20-30 m images of big floods."""
    g = np.random.uniform(-4, 4); x = x.copy()
    x[0] += g / STD[0]; x[1] += (g + np.random.uniform(-1, 1)) / STD[1]
    if np.random.rand() < .5:
        x += np.random.normal(0, np.random.uniform(0.1, 0.35), x.shape).astype(np.float32)
    f = np.random.choice([1, 1, 2, 3])
    if f > 1:
        c, h, w = x.shape; hh, ww = h // f * f, w // f * f
        x = x[:, :hh, :ww].reshape(c, hh // f, f, ww // f, f).mean((2, 4)).repeat(f, 1).repeat(f, 2)
        x = np.pad(x, ((0, 0), (0, h - x.shape[1]), (0, w - x.shape[2])), mode="edge")
    return x.astype(np.float32)


def train(epochs=35, crop=256, bs=8, resume=False, aug=False, tag="unet"):
    """aug=True, tag='unet_adapt': continue from the trained weights with the augmentations above (December 2026
    fix: the first U-Net missed the interiors of wide floods in Planetary Computer RTC images)."""
    torch.manual_seed(0); np.random.seed(0)
    Xtr, Ytr = load_split("train"); Xva, Yva = load_split("valid"); Xte, Yte = load_split("test")
    print("chips", len(Xtr), len(Xva), len(Xte), flush=True)
    path = os.path.join(RUNS, f"{tag}.pt")
    start = os.path.join(WEIGHTS, "unet.pt") if os.path.exists(os.path.join(WEIGHTS, "unet.pt")) else os.path.join(RUNS, "unet.pt")
    net = UNet()
    if resume and os.path.exists(start):          # continue from the trained weights with a smaller learning rate
        net.load_state_dict(torch.load(start, weights_only=True)); print("resumed from", start, flush=True)
    opt = torch.optim.AdamW(net.parameters(), lr=5e-4 if resume else 2e-3, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, epochs)
    best, t0 = -1, time.time()

    def predict(X):
        net.eval(); out = []
        with torch.no_grad():
            for i in range(0, len(X), 4):
                out.append(torch.sigmoid(net(torch.from_numpy(X[i:i + 4]))).numpy()[:, 0])
        return np.concatenate(out)

    if resume and os.path.exists(start):
        best = scores(predict(Xva) > 0.5, Yva)["iou"] - (0.02 if aug else 0); print("checkpoint val IoU", best, flush=True)
        torch.save(net.state_dict(), path)
    for ep in range(epochs):
        net.train(); perm = np.random.permutation(len(Xtr)); tot = 0
        for i in range(0, len(perm), bs):
            idx = perm[i:i + bs]; xb, yb = [], []
            for k in idx:
                r, c = np.random.randint(0, 512 - crop + 1, 2)
                x = Xtr[k, :, r:r + crop, c:c + crop]; y = Ytr[k, r:r + crop, c:c + crop]
                if np.random.rand() < .5: x, y = x[:, :, ::-1], y[:, ::-1]
                if np.random.rand() < .5: x, y = x[:, ::-1], y[::-1]
                if aug: x = augment(np.ascontiguousarray(x))
                xb.append(x.copy()); yb.append(y.copy())
            xb = torch.from_numpy(np.stack(xb)); yb = torch.from_numpy(np.stack(yb)).float()
            opt.zero_grad(); l = loss_fn(net(xb)[:, 0], yb); l.backward(); opt.step(); tot += l.item() * len(idx)
        sched.step()
        sv = scores(predict(Xva) > 0.5, Yva)
        print(f"unet ep{ep + 1:02d} loss {tot / len(perm):.3f} val IoU {sv['iou']} F1 {sv['f1']} ({time.time() - t0:.0f}s)", flush=True)
        if sv["iou"] > best:
            best = sv["iou"]; torch.save(net.state_dict(), path)
    net.load_state_dict(torch.load(path, weights_only=True))
    st = scores(predict(Xte) > 0.5, Yte)
    # baseline: a fixed radar threshold (VV below -15 dB = water), the classic method
    thr = (Xte[:, 0] * STD[0] + MEAN[0]) < -15
    sb = scores(thr, Yte)
    res = {"test": st, "val_best_iou": best, "baseline_threshold_vv_-15dB": sb, "chips": {"train": len(Xtr), "valid": len(Xva), "test": len(Xte)}}
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    json.dump(res, open(os.path.join(ROOT, "reports", f"{tag}_metrics.json"), "w"), indent=1)
    print(json.dumps(res, indent=1))


# --------------------------------------------------------------------------------------------- Pakistan maps
AREAS = [  # area, bbox (lon_min, lat_min, lon_max, lat_max), date window
    ("Swat valley", (72.00, 34.62, 72.52, 34.98), "2022-08-26/2022-09-02"),
    ("Chenab at Sialkot-Narowal", (74.35, 32.05, 74.95, 32.55), "2025-08-26/2025-09-08"),
]
RES = 30.0          # Web-Mercator metres per pixel for the Pakistan maps


def pc_json(req, tries=6):
    """JSON from Planetary Computer; its servers sometimes answer 502/503 for a moment, so wait and try again."""
    for i in range(tries):
        try:
            return json.load(urllib.request.urlopen(req, timeout=120))
        except Exception as e:
            if i == tries - 1:
                raise
            print("  Planetary Computer busy, retrying:", str(e)[:80], flush=True); time.sleep(20 * (i + 1))


def pc_items(bbox, dt):
    q = json.dumps({"collections": ["sentinel-1-rtc"], "bbox": list(bbox), "datetime": dt, "limit": 20}).encode()
    req = urllib.request.Request("https://planetarycomputer.microsoft.com/api/stac/v1/search", data=q,
                                 headers={**UA, "Content-Type": "application/json"})
    return pc_json(req)["features"]


def water_map(bbox, dt, net=None, res=RES, return_db=False):
    """Water seen by the U-Net in Sentinel-1 radar over bbox (lon_min, lat_min, lon_max, lat_max) in the date window dt
    ("YYYY-MM-DD/YYYY-MM-DD"), newest scenes first. Returns (water bool HxW, Web-Mercator bounds, dates used, valid mask)
    or None when there is no usable image. With return_db=True the radar mosaic in dB (2xHxW: VV, VH) is added at the end."""
    os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "5"); os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "3")
    import rasterio
    from rasterio.warp import reproject, Resampling, transform_bounds
    from rasterio.transform import from_bounds
    if net is None:
        wpath = os.path.join(WEIGHTS, "unet.pt") if os.path.exists(os.path.join(WEIGHTS, "unet.pt")) else os.path.join(RUNS, "unet.pt")
        net = UNet(); net.load_state_dict(torch.load(wpath, weights_only=True)); net.eval()

    def new_token():
        return pc_json(urllib.request.Request("https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc", headers=UA))["token"]
    token = new_token()
    items = pc_items(bbox, dt)
    print("  scenes", len(items), flush=True)
    if not items:
        return None
    b3857 = transform_bounds("EPSG:4326", "EPSG:3857", *bbox)
    W = int((b3857[2] - b3857[0]) / res); H = int((b3857[3] - b3857[1]) / res)
    tr = from_bounds(*b3857, W, H)
    mosaic = np.full((2, H, W), np.nan, np.float32); date_used = set()
    for it in sorted(items, key=lambda f: f["properties"]["datetime"], reverse=True):
        got = []
        for bi, band in enumerate(("vv", "vh")):
            href = it["assets"][band]["href"] + "?" + token
            tmp = None
            for attempt in range(3):            # the image server sometimes drops a tile read: try again
                try:
                    tmp = np.full((H, W), np.nan, np.float32)
                    with rasterio.open(href) as src:
                        reproject(rasterio.band(src, 1), tmp, dst_transform=tr, dst_crs="EPSG:3857",
                                  resampling=Resampling.average, src_nodata=src.nodata, dst_nodata=np.nan)
                    break
                except Exception as e:
                    print("  read failed, retrying:", str(e)[:80], flush=True); tmp = None; time.sleep(5 * (attempt + 1))
                    if "403" in str(e):
                        token = new_token(); href = it["assets"][band]["href"] + "?" + token
            got.append(tmp)
        if any(t is None for t in got):
            print("  skipped scene", it["properties"]["datetime"][:10], flush=True); continue
        added = False
        for bi, tmp in enumerate(got):
            fill = np.isnan(mosaic[bi]) & np.isfinite(tmp) & (tmp > 0)
            added |= bool(fill.any())
            mosaic[bi][fill] = tmp[fill]
        if added:
            date_used.add(it["properties"]["datetime"][:10])
        if np.isfinite(mosaic).all(axis=0).mean() > 0.98:
            break
    if not date_used:
        return None
    db = 10 * np.log10(np.clip(mosaic, 1e-6, None)) - 1.0      # gamma0 (RTC) -> approx. sigma0 dB like the training chips
    prob = prob_from_db(net, db)
    valid = np.isfinite(mosaic[0])
    if return_db:
        return (prob > 0.5) & valid, b3857, sorted(date_used), valid, db
    return (prob > 0.5) & valid, b3857, sorted(date_used), valid


def prob_from_db(net, db, T=512):
    """Water probability for a radar mosaic in dB (2xHxW: VV, VH), in overlapping 512-pixel tiles."""
    x = norm_db(db); H, W = db.shape[1:]
    prob = np.zeros((H, W), np.float32)
    with torch.no_grad():
        for r in range(0, H, T - 64):
            for c in range(0, W, T - 64):
                tile = x[:, r:r + T, c:c + T]
                ph, pw = T - tile.shape[1], T - tile.shape[2]
                tile = np.pad(tile, ((0, 0), (0, ph), (0, pw)), mode="reflect")
                p = torch.sigmoid(net(torch.from_numpy(np.ascontiguousarray(tile[None])))).numpy()[0, 0][:T - ph, :T - pw]
                prob[r:r + T, c:c + T] = np.maximum(prob[r:r + T, c:c + T], p)
    return prob


# Wide-flood check (December 2026): on the Chenab flood of 28 Aug 2025 the first U-Net marked only the edges of the
# water (74 km2) where the classic threshold found 496 km2. This compares weights on that image.
CHECK = ("the Chenab flood between Marala and Khanki", (73.90, 32.33, 74.55, 32.75), "2025-08-28T00:00:00Z/2025-08-28T23:59:59Z")


def _load(w):
    net = UNet(); net.load_state_dict(torch.load(w, weights_only=True)); net.eval(); return net


def wide_flood_check(weights):
    """For each weights file: U-Net water area, and the share of the radar-threshold water (VV below -15 dB, 3x3
    majority filter) it also finds, on the CHECK image."""
    from scipy import ndimage
    name, bbox, dt = CHECK
    got = water_map(bbox, dt, _load(weights[0]), return_db=True)
    if got is None:
        raise RuntimeError("no radar image for the wide-flood check")
    _, _, dates, valid, db = got
    thr = (ndimage.uniform_filter(((db[0] < -15) & valid).astype(np.float32), 3) > 0.5) & valid
    km2 = (RES * math.cos(math.radians((bbox[1] + bbox[3]) / 2))) ** 2 / 1e6
    out = {"image": f"{name} (Sentinel-1, {', '.join(dates)})", "threshold_water_km2": round(float(thr.sum() * km2), 1), "weights": {}}
    for w in weights:
        m = (prob_from_db(_load(w), db) > 0.5) & valid
        out["weights"][os.path.basename(w)] = {"unet_water_km2": round(float(m.sum() * km2), 1),
                                               "share_of_threshold_water_found": round(float((m & thr).sum() / max(1, thr.sum())), 3),
                                               "iou_with_threshold": round(float((m & thr).sum() / max(1, (m | thr).sum())), 3)}
        print(os.path.basename(w), out["weights"][os.path.basename(w)], flush=True)
    return out


def adopt():
    """Keep the adapted U-Net only if it stays as good on the Sen1Floods11 test chips (IoU within 0.02) AND finds much
    more of a wide flood (at least 25 points more of the threshold water). If kept: new weights, new Pakistan maps."""
    import shutil
    rep = os.path.join(ROOT, "reports")
    old_m = json.load(open(os.path.join(rep, "unet_metrics.json")))
    new_m = json.load(open(os.path.join(rep, "unet_adapt_metrics.json")))
    old_w, new_w = os.path.join(WEIGHTS, "unet.pt"), os.path.join(RUNS, "unet_adapt.pt")
    cand = os.path.join(WEIGHTS, "unet_adapt.pt")       # candidate committed by the GitHub training run
    if os.path.exists(cand):
        shutil.move(cand, new_w)
    chk = wide_flood_check([old_w, new_w])
    so = chk["weights"]["unet.pt"]["share_of_threshold_water_found"]
    sn = chk["weights"]["unet_adapt.pt"]["share_of_threshold_water_found"]
    keep = new_m["test"]["iou"] >= old_m["test"]["iou"] - 0.02 and sn >= so + 0.25
    res = {"rule": "keep if Sen1Floods11 test IoU drops by at most 0.02 and the wide-flood share found rises by at least 0.25",
           "first_unet_test": old_m["test"], "adapted_unet_test": new_m["test"], "wide_flood_check": chk, "kept": bool(keep)}
    print(json.dumps(res, indent=1), flush=True)
    if keep:
        shutil.copy(old_w, os.path.join(RUNS, "unet_first.pt"))
        shutil.copy(new_w, old_w)
        json.dump(new_m, open(os.path.join(rep, "unet_metrics.json"), "w"), indent=1)
    json.dump(res, open(os.path.join(rep, "unet_adapt_check.json"), "w"), indent=1)
    infer(check=res)


def infer(check=None):
    from PIL import Image
    wpath = os.path.join(WEIGHTS, "unet.pt") if os.path.exists(os.path.join(WEIGHTS, "unet.pt")) else os.path.join(RUNS, "unet.pt")
    net = UNet(); net.load_state_dict(torch.load(wpath, weights_only=True)); net.eval()
    out_dir = os.path.join(OUT_WEB, "unet"); os.makedirs(out_dir, exist_ok=True)
    maps = []
    for area, bbox, dt in AREAS:
        print(area, flush=True)
        got = water_map(bbox, dt, net)
        if got is None:
            print(area, "no usable image - skipped", flush=True); continue
        water, b3857, dates, _ = got
        H, W = water.shape
        rgba = np.zeros((H, W, 4), np.uint8); rgba[water] = (0, 200, 255, 190)
        slug = area.split()[0].lower()
        Image.fromarray(rgba, "RGBA").save(os.path.join(out_dir, f"unet_{slug}.png"), optimize=True)
        np.save(os.path.join(RUNS, f"unet_{slug}_water.npy"), water)
        maps.append({"area": area, "date": ", ".join(dates), "png": f"unet_{slug}.png",
                     "bounds": [[bbox[1], bbox[0]], [bbox[3], bbox[2]]], "water_km2": round(float(water.sum() * (RES * math.cos(math.radians((bbox[1] + bbox[3]) / 2))) ** 2 / 1e6), 1),
                     "grid_3857": list(b3857), "shape": [H, W]})
        print(area, maps[-1]["date"], maps[-1]["water_km2"], "km2 water", flush=True)
    met = json.load(open(os.path.join(ROOT, "reports", "unet_metrics.json")))
    cp = os.path.join(ROOT, "reports", "unet_adapt_check.json")
    if check is None and os.path.exists(cp):
        check = json.load(open(cp))
    note = ("Water seen by Sentinel-1 radar (rivers and lakes included). Trained on Sen1Floods11 hand labels; "
            "Planetary Computer RTC images converted to approximate sigma0.")
    wide = None
    if check:
        c = check["wide_flood_check"]; w = c["weights"]
        first = w["unet.pt"]["share_of_threshold_water_found"]; new = w["unet_adapt.pt"]["share_of_threshold_water_found"]
        wide = {"image": c["image"], "threshold_water_km2": c["threshold_water_km2"], "first_share": first, "adapted_share": new,
                "kept": check["kept"]}
        if check["kept"]:
            note += (f" Retrained in December 2026 to find the inside of wide floods: on {c['image']} it finds {round(new * 100)}% "
                     f"of the water the classic radar threshold marks ({c['threshold_water_km2']} km²); the first U-Net, which marked mostly "
                     f"the edges of the water, found {round(first * 100)}%. It still misses parts of the widest river channels.")
        else:
            note += (f" Be careful: on wide floods in these images the U-Net marks mostly the edges of the water. On {c['image']} it "
                     f"found {round(first * 100)}% of the water the classic radar threshold marks ({c['threshold_water_km2']} km²), so these maps "
                     f"undercount big floods; the HAND flood maps use the threshold instead. A retrain with harder examples reached "
                     f"{round(new * 100)}% but was not kept (it had to stay as good on the test images and gain at least 25 points).")
    json.dump({"maps": maps, "test": met["test"], "baseline": met["baseline_threshold_vv_-15dB"], "wide_flood": wide,
               "note": note}, open(os.path.join(out_dir, "flood_maps.json"), "w"), indent=1)
    print("written", out_dir)


if __name__ == "__main__":
    if sys.argv[1] == "train" and len(sys.argv) > 2:
        train(epochs=int(sys.argv[2]), resume="resume" in sys.argv[3:])
    else:
        {"download": download, "train": train, "infer": infer, "adopt": adopt,
         "check": lambda: wide_flood_check(sys.argv[2:] or [os.path.join(WEIGHTS, "unet.pt")]),
         "adapt": lambda: train(epochs=int(os.environ.get("KH_ADAPT_EPOCHS", 12)), resume=True, aug=True, tag="unet_adapt")}[sys.argv[1]]()
