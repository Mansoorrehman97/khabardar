"""Weather bias correction for the live forecast, learned from years of overlap.

The river models were trained on NASA POWER (MERRA-2) weather, but the live forecast's last few days and next 7 days
come from Open-Meteo's forecast models, which differ (e.g. NASA shows more light drizzle). This script compares the two
at each of the 23 weather points over 2022-2026, using Open-Meteo's historical-forecast archive (the same models), and
stores, per point and calendar month (pooled with the months either side):
  - rain and snowfall: quantile tables (an Open-Meteo value -> the NASA value of the same rank),
  - Tmax and Tmin: mean offsets.
An earlier version learned a rain ratio from the last 91 days only; after a dry autumn that ratio reached 3 and
tripled a forecast storm, which made the live forecasts drift upward in winter.

   python -I ml/src/wx_qmap.py download   -> ml/data/raw/openmeteo_hist/<point>.json (paced; untrusted data)
   python -I ml/src/wx_qmap.py fit        -> ml/models/wx_qmap.json (read by forecast.py)
   python -I ml/src/wx_qmap.py check      -> hindcast: the models fed Open-Meteo weather (each correction) vs NASA
                                             weather, on Dec 2025 - Nov 2026 (tables fitted on earlier years only)
"""
import glob, json, os, sys, time, urllib.request
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RAW, CACHE, ROOT, WEIGHTS, WX_POINTS, BASIN_POINTS, GAUGES, LOOKBACK, HORIZON, END

D = os.path.join(RAW, "openmeteo_hist")
TABLE = os.path.join(WEIGHTS, "wx_qmap.json")
H0 = "2022-01-01"
QS = np.r_[np.linspace(0, 0.99, 100), 0.995, 0.999]
UA = {"User-Agent": "khabardar-research/1.0 (flood early warning prototype)"}


# ------------------------------------------------------------------ applying a table (also used by forecast.py)
def map_q(src, ref, v):
    """One value through a quantile table. Tied table entries (e.g. many dry days at 0 mm) map to the mean of their
    NASA values; above the table's top the excess is added unscaled (constant correction, as in Boe et al. 2007)."""
    if not np.isfinite(v):
        return v
    if v > src[-1]:
        return ref[-1] + (v - src[-1])
    lo, hi = np.searchsorted(src, v, "left"), np.searchsorted(src, v, "right")
    if hi > lo:                                   # v equals one or more table entries
        return float(np.mean(ref[lo:hi]))
    if lo == 0:
        return float(ref[0])
    f = (v - src[lo - 1]) / (src[lo] - src[lo - 1])
    return float(ref[lo - 1] + f * (ref[lo] - ref[lo - 1]))


def correct(table, name, df):
    """Open-Meteo daily frame (p, snow, tmax, tmin) at a point -> NASA-like values, month by month."""
    out = df.copy()
    t = table[name]
    for i, d in enumerate(df.index):
        m = t[str(d.month)]
        for v in ("p", "snow"):
            out.iloc[i, out.columns.get_loc(v)] = max(0.0, map_q(np.array(m[v][0]), np.array(m[v][1]), float(df[v].iloc[i])))
        for v in ("tmax", "tmin"):
            out.iloc[i, out.columns.get_loc(v)] = float(df[v].iloc[i]) + m[v]
    return out


def load_table():
    return json.load(open(TABLE))["points"] if os.path.exists(TABLE) else None


# ------------------------------------------------------------------ data
def download():
    os.makedirs(D, exist_ok=True)
    todo = [n for n in WX_POINTS if not os.path.exists(os.path.join(D, f"{n}.json"))]
    for i in range(0, len(todo), 4):                # 4 points per request keeps under Open-Meteo's per-minute limit
        names = todo[i:i + 4]
        url = ("https://historical-forecast-api.open-meteo.com/v1/forecast?latitude=" + ",".join(str(WX_POINTS[n][0]) for n in names) +
               "&longitude=" + ",".join(str(WX_POINTS[n][1]) for n in names) + f"&start_date={H0}&end_date={END}" +
               "&daily=precipitation_sum,snowfall_sum,temperature_2m_max,temperature_2m_min&timezone=Asia%2FKarachi")
        for k in range(6):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300) as r:
                    js = json.load(r)
                break
            except Exception as e:
                print("  retry", names, e, flush=True); time.sleep(70 * (k + 1))
        js = js if isinstance(js, list) else [js]
        for n, r in zip(names, js):
            json.dump(r["daily"], open(os.path.join(D, f"{n}.json"), "w"))
        print("saved", names, flush=True)
        time.sleep(65)


def load_om(name):
    d = json.load(open(os.path.join(D, f"{name}.json")))
    df = pd.DataFrame({"p": d["precipitation_sum"], "snow": d["snowfall_sum"], "tmax": d["temperature_2m_max"],
                       "tmin": d["temperature_2m_min"]}, index=pd.to_datetime(d["time"])).astype(float)
    return df.interpolate(limit=5)


def load_nasa(name):
    from dataset import load_power
    return load_power(name).rename(columns={"PRECTOTCORR": "p", "PRECSNOLAND": "snow", "T2M_MAX": "tmax", "T2M_MIN": "tmin", "EVPTRNS": "evap"})


def fit_tables(before=None):
    pts = {}
    for n in WX_POINTS:
        om, pw = load_om(n), load_nasa(n)
        j = om.add_suffix("_om").join(pw[["p", "snow", "tmax", "tmin"]].add_suffix("_pw"), how="inner").dropna()
        if before:
            j = j[j.index < before]
        pts[n] = {}
        for m in range(1, 13):
            months = {(m - 2) % 12 + 1, m, m % 12 + 1}
            s = j[j.index.month.isin(months)]
            pts[n][str(m)] = {v: [np.quantile(s[v + "_om"], QS).round(3).tolist(), np.quantile(s[v + "_pw"], QS).round(3).tolist()] for v in ("p", "snow")}
            pts[n][str(m)].update({v: round(float((s[v + "_pw"] - s[v + "_om"]).mean()), 3) for v in ("tmax", "tmin")})
    return pts, int(len(j))


def fit():
    pts, n = fit_tables()
    json.dump({"source": "Open-Meteo historical forecasts vs NASA POWER, " + H0 + " to " + END,
               "method": "per point and month (+/- 1 month): quantile mapping for rain and snow, mean offset for Tmax/Tmin",
               "points": pts}, open(TABLE, "w"))
    print("wrote", TABLE, "days per point:", n)


# ------------------------------------------------------------------ hindcast check
def check(test_from="2025-12-01", step=3):
    """Same samples, same models; only the weather of the last 3 observed days and the 7 forecast days changes."""
    import torch
    from models import make
    from dataset import WX_FEATS
    from forecast import blend as blend91                       # current 91-day fallback (quantile map)
    st = json.load(open(os.path.join(CACHE, "stats.json")))
    z = np.load(os.path.join(CACHE, "dataset.npz"))
    X, Y, Dd, G = z["test_X"], z["test_Y"], pd.to_datetime(z["test_D"]), z["test_G"]
    issue = pd.date_range(test_from, Dd.max(), freq=f"{step}D")
    keep = np.isin(Dd, issue)
    X, Y, Dd, G = X[keep].copy(), Y[keep], Dd[keep], G[keep]
    om = {n: load_om(n) for n in WX_POINTS}; pw = {n: load_nasa(n) for n in WX_POINTS}
    tab, _ = fit_tables(before=test_from)
    om_new = {n: correct(tab, n, om[n].loc["2025-08-01":]) for n in WX_POINTS}

    def ratio91(o, p, idx):                                     # the original method (before today's fixes)
        o = o.reindex(idx).interpolate().ffill().bfill(); p = p.reindex(idx)
        both = p["p"].notna() & o["p"].notna(); out = pd.DataFrame(index=idx)
        for v in ("p", "snow"):
            so, sp = o.loc[both, v].sum(), p.loc[both, v].sum()
            r = float(np.clip(sp / so, 0.3, 3.0)) if so > 5 else 1.0
            out[v] = p[v].where(p[v].notna(), o[v] * r)
        for v in ("tmax", "tmin"):
            off = float((p.loc[both, v] - o.loc[both, v]).mean()) if both.sum() > 10 else 0.0
            out[v] = p[v].where(p[v].notna(), o[v] + off)
        out["evap"] = p["evap"]
        return out

    methods = ["NASA weather (as in training)", "Open-Meteo, no correction", "Open-Meteo, 91-day ratio (old)",
               "Open-Meteo, 91-day quantile map", "Open-Meteo, 5-year quantile map (new)"]
    Xs = {m: X.copy() for m in methods}
    rows = slice(LOOKBACK - 3, LOOKBACK + HORIZON)              # live: NASA lags ~3 days, so those days are Open-Meteo too
    mu_w, sd_w = np.array(st["wx_mean"][:5]), np.array(st["wx_std"][:5])
    cache = {}
    for i, (d, g) in enumerate(zip(Dd, G)):
        days = pd.date_range(d - pd.Timedelta(days=2), d + pd.Timedelta(days=HORIZON))
        idx = pd.date_range(d - pd.Timedelta(days=93), d + pd.Timedelta(days=HORIZON))
        for m in methods[1:]:
            pts = []
            for n in BASIN_POINTS[g]:
                key = (m, n, d)
                if key not in cache:
                    p_obs = pw[n].copy(); p_obs.loc[d - pd.Timedelta(days=2):, :] = np.nan      # what live would have
                    if m == "Open-Meteo, no correction":
                        cache[key] = om[n].reindex(days)
                    elif m == "Open-Meteo, 91-day ratio (old)":
                        cache[key] = ratio91(om[n], p_obs, idx).reindex(days)
                    elif m == "Open-Meteo, 91-day quantile map":
                        cache[key] = blend91(om[n], p_obs, idx).reindex(days)
                    else:
                        cache[key] = om_new[n].reindex(days)
                pts.append(cache[key])
            P = pd.concat([p["p"] for p in pts], axis=1)
            f = np.stack([P.mean(1), P.max(1), pd.concat([p["snow"] for p in pts], axis=1).mean(1),
                          pd.concat([p["tmax"] for p in pts], axis=1).mean(1), pd.concat([p["tmin"] for p in pts], axis=1).mean(1)], 1)
            Xs[m][i, rows, :5] = (f - mu_w) / sd_w
    preds = {}
    for m in methods:
        out = []
        for k in ("lstm", "tcn"):
            for p in sorted(glob.glob(os.path.join(WEIGHTS, f"{k}_s*.pt"))):
                net = make(k, X.shape[2], HORIZON); net.load_state_dict(torch.load(p, weights_only=True)); net.eval()
                with torch.no_grad():
                    out.append((k, net(torch.from_numpy(Xs[m].astype(np.float32))).numpy()))
        preds[m] = (np.mean([o for k, o in out if k == "lstm"], 0) + np.mean([o for k, o in out if k == "tcn"], 0)) / 2
    mu = np.array([st["q"][g]["mean"] for g in G])[:, None]; sd = np.array([st["q"][g]["std"] for g in G])[:, None]
    obs = Y * sd + mu
    winter = np.isin(Dd.month, [11, 12, 1, 2, 3])
    res = {"issue_dates": f"{issue[0].date()} to {issue[-1].date()}, every {step} days", "samples": int(len(G)), "methods": {}}
    for m in methods:
        q = preds[m] * sd + mu
        r = {}
        for h in (1, 3, 7):
            nse = [1 - np.sum((q[G == g, h - 1] - obs[G == g, h - 1]) ** 2) / np.sum((obs[G == g, h - 1] - obs[G == g, h - 1].mean()) ** 2) for g in GAUGES]
            r[f"lead{h}"] = {"mean_NSE": round(float(np.mean(nse)), 3),
                             "median_bias_pct": round(float(np.median(q[:, h - 1] / obs[:, h - 1] - 1) * 100), 1),
                             "winter_median_bias_pct": round(float(np.median(q[winter, h - 1] / obs[winter, h - 1] - 1) * 100), 1),
                             "false_big_rise_pct": round(float(np.mean(q[:, h - 1] >= 1.5 * obs[:, h - 1]) * 100), 2),
                             "worst_overshoot_x": round(float(np.max(q[:, h - 1] / obs[:, h - 1])), 2)}
        res["methods"][m] = r
    json.dump(res, open(os.path.join(ROOT, "reports", "weather_correction_check.json"), "w"), indent=1)
    for m, r in res["methods"].items():
        print(f"{m:40s}", "  ".join(f"L{h}: NSE {r[f'lead{h}']['mean_NSE']:.3f} bias {r[f'lead{h}']['median_bias_pct']:+.1f}% "
                                      f">=1.5x {r[f'lead{h}']['false_big_rise_pct']:.2f}% worst {r[f'lead{h}']['worst_overshoot_x']:.2f}x" for h in (1, 3, 7)))


if __name__ == "__main__":
    {"download": download, "fit": fit, "check": check}[sys.argv[1]]()
