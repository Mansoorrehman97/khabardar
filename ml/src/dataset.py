"""Build model-ready arrays from the downloaded weather (NASA POWER) and river (GloFAS) files.

Each sample = one forecast issued at the end of day t for one gauge:
  X: (LOOKBACK + HORIZON) days x F features
     - basin weather: mean precipitation, max precipitation over the points, mean snowfall, mean Tmax, mean Tmin,
       mean evapotranspiration (the last HORIZON days are the weather forecast; in training the observed values)
     - river flow up to day t (z-score per gauge), 0 for future days, and a 0/1 "future day" flag
     - season (sin/cos of day of year) and a one-hot gauge id
  y: river flow on days t+1 .. t+HORIZON (z-score per gauge)
"""
import json, os, sys
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RAW, CACHE, GAUGES, BASIN_POINTS, WX_POINTS, LOOKBACK, HORIZON, SPLITS, START, END

GIDS = list(GAUGES)
WX_FEATS = ["p_mean", "p_max", "snow", "tmax", "tmin", "evap"]


def load_power(name):
    with open(os.path.join(RAW, "nasa_power", f"{name}.json")) as f:
        js = json.load(f)
    df = pd.DataFrame({k: pd.Series(v) for k, v in js["parameter"].items()})
    df.index = pd.to_datetime(df.index, format="%Y%m%d")
    df = df.replace(-999.0, np.nan).astype(float)
    return df.interpolate(limit=5).ffill().bfill()


def basin_weather(gid, cache={}):
    frames = [cache.setdefault(n, load_power(n)) for n in BASIN_POINTS[gid]]
    p = pd.concat([f["PRECTOTCORR"] for f in frames], axis=1)
    out = pd.DataFrame({
        "p_mean": p.mean(axis=1), "p_max": p.max(axis=1),
        "snow": pd.concat([f["PRECSNOLAND"] for f in frames], axis=1).mean(axis=1),
        "tmax": pd.concat([f["T2M_MAX"] for f in frames], axis=1).mean(axis=1),
        "tmin": pd.concat([f["T2M_MIN"] for f in frames], axis=1).mean(axis=1),
        "evap": pd.concat([f["EVPTRNS"] for f in frames], axis=1).mean(axis=1),
    })
    return out


def load_glofas(gid):
    parts = []
    d = os.path.join(RAW, "glofas")
    for fn in sorted(os.listdir(d)):
        if fn.startswith(gid + "_") and fn.endswith(".json"):
            with open(os.path.join(d, fn)) as f:
                js = json.load(f)
            parts.append(pd.Series(js["daily"]["river_discharge"], index=pd.to_datetime(js["daily"]["time"]), dtype=float))
    s = pd.concat(parts).sort_index()
    s = s[~s.index.duplicated()]
    return s.interpolate(limit=5)


def frames():
    """Daily table per gauge: weather features + discharge Q (m3/s)."""
    idx = pd.date_range(START, END, freq="D")
    out = {}
    for gid in GIDS:
        df = basin_weather(gid).reindex(idx)
        df["Q"] = load_glofas(gid).reindex(idx)
        out[gid] = df
    return out


def stats(tables):
    a, b = SPLITS["train"]
    wx = pd.concat([t.loc[a:b, WX_FEATS] for t in tables.values()])
    s = {"wx_mean": wx.mean().tolist(), "wx_std": (wx.std() + 1e-6).tolist(), "q": {}}
    for gid, t in tables.items():
        q = t.loc[a:b, "Q"].dropna()
        s["q"][gid] = {"mean": float(q.mean()), "std": float(q.std() + 1e-6)}
    return s


def feature_matrix(t, gid, st):
    """Per-day feature matrix (without the future flag/Q masking, which depends on the issue date)."""
    wx = (t[WX_FEATS].values - np.array(st["wx_mean"])) / np.array(st["wx_std"])
    doy = t.index.dayofyear.values
    season = np.stack([np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)], axis=1)
    qz = (t["Q"].values - st["q"][gid]["mean"]) / st["q"][gid]["std"]
    onehot = np.zeros((len(t), len(GIDS))); onehot[:, GIDS.index(gid)] = 1
    return wx.astype(np.float32), season.astype(np.float32), qz.astype(np.float32), onehot.astype(np.float32)


def windows(t, gid, st, issue_mask):
    """Build samples for every issue day t (index position) where issue_mask is True and data are complete."""
    wx, season, qz, onehot = feature_matrix(t, gid, st)
    n, W = len(t), LOOKBACK + HORIZON
    X, Y, Q0, D = [], [], [], []
    for i in range(LOOKBACK - 1, n - HORIZON):
        if not issue_mask[i]:
            continue
        s, e = i - LOOKBACK + 1, i + HORIZON + 1
        q_in = qz[s:i + 1]; y = qz[i + 1:e]
        if np.isnan(q_in).any() or np.isnan(y).any() or np.isnan(wx[s:e]).any():
            continue
        qcol = np.concatenate([q_in, np.zeros(HORIZON, np.float32)])
        fut = np.concatenate([np.zeros(LOOKBACK, np.float32), np.ones(HORIZON, np.float32)])
        x = np.concatenate([wx[s:e], qcol[:, None], fut[:, None], season[s:e], onehot[s:e]], axis=1)
        X.append(x); Y.append(y); Q0.append(qz[i]); D.append(t.index[i].strftime("%Y-%m-%d"))
    return (np.array(X, np.float32).reshape(-1, W, len(WX_FEATS) + 4 + len(GIDS)), np.array(Y, np.float32),
            np.array(Q0, np.float32), np.array(D))


def build():
    tables = frames()
    st = stats(tables)
    data = {}
    for split, (a, b) in SPLITS.items():
        Xs, Ys, Q0s, Ds, Gs = [], [], [], [], []
        for gid, t in tables.items():
            m = (t.index >= a) & (t.index <= b)
            X, Y, Q0, D = windows(t, gid, st, m)
            Xs.append(X); Ys.append(Y); Q0s.append(Q0); Ds.append(D); Gs.append(np.array([gid] * len(D)))
        data[split] = {"X": np.concatenate(Xs), "Y": np.concatenate(Ys), "Q0": np.concatenate(Q0s),
                       "D": np.concatenate(Ds), "G": np.concatenate(Gs)}
        print(split, data[split]["X"].shape)
    np.savez_compressed(os.path.join(CACHE, "dataset.npz"),
                        **{f"{s}_{k}": v for s, d in data.items() for k, v in d.items()})
    with open(os.path.join(CACHE, "stats.json"), "w") as f:
        json.dump(st, f, indent=1)
    # daily tables for evaluation and thresholds
    pd.concat({g: t for g, t in tables.items()}, names=["gauge", "date"]).to_csv(os.path.join(CACHE, "daily.csv.gz"))
    return data, st


if __name__ == "__main__":
    build()
