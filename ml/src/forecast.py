"""Issue today's 7-day river forecast with the trained LSTM and TCN models, and link the Swat forecast to the flood
scenario library. Writes web/data/model/river_forecast.json for the control room.
   ml/.venv/Scripts/python -I ml/src/forecast.py

Inputs, kept as close as possible to what the models were trained on:
  - past weather: NASA POWER (the training source) for every day it already has (it lags a few days);
  - the last few days and the next 7 days: Open-Meteo forecast models, bias-corrected to NASA POWER with tables
    learned from 2022-2026 (src/wx_qmap.py: rain and snow by quantile mapping, temperatures by an offset, per point
    and month);
  - river flow up to today and GloFAS's own forecast: Open-Meteo Flood API.
Real flows: for the 4 IRSA rim stations it also forecasts the REAL measured flow (models fine-tuned on IRSA reports by
src/irsa_eval.py; their forecast rise or fall is applied to the latest IRSA figure in ml/data/irsa_daily.csv).
Error correction: yesterday's forecast for today is compared with today's flow, and that error is carried forward
with an exponential fade (tau = 2 days). On the 2021-2026 test years this raised the 1-day skill to match the
"no change" baseline while keeping the 3- and 7-day gains.
"""
import glob, json, os, sys, time, urllib.request
from datetime import date
import numpy as np
import pandas as pd
import torch
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import CACHE, RUNS, ROOT, OUT_WEB, WEIGHTS, GAUGES, BASIN_POINTS, WX_POINTS, LOOKBACK, HORIZON, POWER_PARAMS
from dataset import GIDS, WX_FEATS
from models import make
from irsa import CSV as IRSA_CSV, GAUGE_OF
from wx_qmap import correct, load_table

UA = {"User-Agent": "khabardar-research/1.0 (flood early warning prototype)"}
TAU = 2.0
REAL_NAME = {"tarbela_inflow": "Indus: Tarbela inflow", "kabul_nowshera": "Kabul at Nowshera",
             "mangla_inflow": "Jhelum: Mangla inflow", "marala": "Chenab at Marala"}


def get(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                return json.load(r)
        except Exception as e:
            print("retry", e); time.sleep(15 * (i + 1))
    raise RuntimeError(url)


def open_meteo():
    names = list(WX_POINTS)
    url = ("https://api.open-meteo.com/v1/forecast?latitude=" + ",".join(str(WX_POINTS[n][0]) for n in names) +
           "&longitude=" + ",".join(str(WX_POINTS[n][1]) for n in names) +
           "&daily=precipitation_sum,snowfall_sum,temperature_2m_max,temperature_2m_min&past_days=92&forecast_days=8&timezone=Asia%2FKarachi")   # 8 = today + the 7 days ahead
    js = get(url); js = js if isinstance(js, list) else [js]
    out = {}
    for n, r in zip(names, js):
        d = r["daily"]
        out[n] = pd.DataFrame({"p": d["precipitation_sum"], "snow": [x if x is not None else 0 for x in d["snowfall_sum"]],
                               "tmax": d["temperature_2m_max"], "tmin": d["temperature_2m_min"]},
                              index=pd.to_datetime(d["time"])).astype(float).interpolate().ffill().bfill()
    return out


def nasa_power(start, end):
    out = {}
    for n, (la, lo) in WX_POINTS.items():
        url = ("https://power.larc.nasa.gov/api/temporal/daily/point?parameters=" + ",".join(POWER_PARAMS) +
               f"&community=AG&longitude={lo}&latitude={la}&start={start:%Y%m%d}&end={end:%Y%m%d}&format=JSON")
        p = get(url)["properties"]["parameter"]
        df = pd.DataFrame({k: pd.Series(v) for k, v in p.items()})
        df.index = pd.to_datetime(df.index, format="%Y%m%d")
        out[n] = df.replace(-999.0, np.nan).astype(float).rename(
            columns={"PRECTOTCORR": "p", "PRECSNOLAND": "snow", "T2M_MAX": "tmax", "T2M_MIN": "tmin", "EVPTRNS": "evap"})
        time.sleep(1)
    return out


def qmap(src, ref, x):
    """Empirical quantile mapping: a value's rank among Open-Meteo's recent days -> the same rank among NASA POWER's
    days (tied values, e.g. dry days, get the mean of their rank range, so dry days get POWER's usual drizzle).
    Above Open-Meteo's recent range the excess is added unscaled: a dry season says nothing about storm sizes, so a
    forecast storm is never multiplied (a ratio of 3 learned from autumn drizzle once tripled a forecast storm)."""
    src, ref = np.sort(np.asarray(src, float)), np.sort(np.asarray(ref, float))
    out = np.empty(len(x))
    for i, v in enumerate(np.asarray(x, float)):
        if v > src[-1]:
            out[i] = ref[-1] + (v - src[-1])
        else:
            lo, hi = np.searchsorted(src, v, "left"), np.searchsorted(src, v, "right")
            out[i] = ref[lo:max(hi, lo + 1)].mean()
    return out


def blend(om, pw, idx, name=None, table=None):
    """NASA POWER where it has data; otherwise Open-Meteo corrected towards POWER. Normally with the tables learned
    from 2022-2026 (src/wx_qmap.py: quantile mapping per point and month); if those are missing, with the overlapping
    days of the last 3 months (rain and snow by quantile mapping, temperatures by an offset)."""
    om = om.reindex(idx).interpolate().ffill().bfill(); pw = pw.reindex(idx)
    if table is not None and name in table:
        fill = pw["p"].isna()
        cor = correct(table, name, om.loc[fill, ["p", "snow", "tmax", "tmin"]])
        out = pd.DataFrame(index=idx)
        for v in ("p", "snow", "tmax", "tmin"):
            out[v] = pw[v].where(~fill, cor[v].reindex(idx))
        out["evap"] = pw["evap"]
        return out
    both = pw["p"].notna() & om["p"].notna()
    out = pd.DataFrame(index=idx)
    for v in ("p", "snow"):
        fill = pw[v].isna()
        out[v] = pw[v]
        if both.sum() > 20:
            out.loc[fill, v] = qmap(om.loc[both, v].values, pw.loc[both, v].values, om.loc[fill, v].values)
        else:
            out.loc[fill, v] = om.loc[fill, v]
    for v in ("tmax", "tmin"):
        off = float((pw.loc[both, v] - om.loc[both, v]).mean()) if both.sum() > 10 else 0.0
        out[v] = pw[v].where(pw[v].notna(), om[v] + off)
    out["evap"] = pw["evap"]
    return out


def main():
    # works from a fresh checkout: training statistics and the evaporation climatology are published in ml/models
    st_path = os.path.join(CACHE, "stats.json")
    st = json.load(open(st_path if os.path.exists(st_path) else os.path.join(WEIGHTS, "stats.json")))
    metrics = json.load(open(os.path.join(ROOT, "reports", "metrics.json")))
    evclim = {g: {int(k): v for k, v in d.items()} for g, d in json.load(open(os.path.join(WEIGHTS, "evap_climatology.json"))).items()}
    today = pd.Timestamp(date.today())
    start = today - pd.Timedelta(days=LOOKBACK + 1)                      # one extra day for yesterday's forecast
    idx = pd.date_range(start, today + pd.Timedelta(days=HORIZON), freq="D")
    om = open_meteo(); pw = nasa_power(start, today)
    table = load_table()
    wx = {n: blend(om[n], pw[n], idx, n, table) for n in WX_POINTS}
    last_power = max(pw[n]["p"].dropna().index.max() for n in pw)
    gids = list(GAUGES)
    js = get("https://flood-api.open-meteo.com/v1/flood?latitude=" + ",".join(str(GAUGES[g]["lat"]) for g in gids) +
             "&longitude=" + ",".join(str(GAUGES[g]["lon"]) for g in gids) + "&daily=river_discharge&past_days=93&forecast_days=8")
    js = js if isinstance(js, list) else [js]
    flow = {g: pd.Series(r["daily"]["river_discharge"], index=pd.to_datetime(r["daily"]["time"]), dtype=float).interpolate()
            for g, r in zip(gids, js)}
    models = {k: [] for k in ("lstm", "tcn")}
    for k in models:
        for p in sorted(glob.glob(os.path.join(WEIGHTS, f"{k}_s*.pt")) or glob.glob(os.path.join(RUNS, f"{k}_s*.pt"))):
            m = make(k, len(WX_FEATS) + 4 + len(GIDS), HORIZON); m.load_state_dict(torch.load(p, weights_only=True)); m.eval()
            models[k].append(m)
    # the same models fine-tuned on real IRSA flows (src/irsa_eval.py), for the 4 rim stations only
    ftj = os.path.join(WEIGHTS, "irsa_finetune.json")
    tuned = {k: [] for k in (json.load(open(ftj))["use"] if os.path.exists(ftj) else ())}
    for k in tuned:
        for p in sorted(glob.glob(os.path.join(WEIGHTS, f"{k}_irsa_s*.pt"))):
            m = make(k, len(WX_FEATS) + 4 + len(GIDS), HORIZON); m.load_state_dict(torch.load(p, weights_only=True)); m.eval()
            tuned[k].append(m)
    real = pd.read_csv(IRSA_CSV, parse_dates=["date"]).set_index("date").sort_index() if os.path.exists(IRSA_CSV) else None
    station_of = {g: s for s, g in GAUGE_OF.items()}
    impacts_path = os.path.join(OUT_WEB, "swat", "impacts.json")
    impacts = json.load(open(impacts_path)) if os.path.exists(impacts_path) else None
    out = {"issued": today.strftime("%Y-%m-%d"), "lead_days": HORIZON,
           "weather_inputs": f"NASA POWER up to {last_power:%Y-%m-%d}, then Open-Meteo forecast corrected to NASA POWER" +
                             (" (quantile mapping learned from 2022-2026)" if table else " (last 3 months)"),
           "note": "Trained on GloFAS v4 river flow (1997-2016) with NASA POWER weather; tested on 2021-2026. "
                   "'AI forecast' = average of LSTM and TCN with error correction. For the 4 IRSA rim stations, 'real' is "
                   "a forecast of the real measured flow: models fine-tuned on IRSA reports, anchored to the latest report.",
           "models": {k: len(v) for k, v in models.items()}, "gauges": {}}
    for gid in GIDS:
        mu, sd = st["q"][gid]["mean"], st["q"][gid]["std"]
        evc = evclim[gid]

        def inputs(issue, extra_mm=0.0):
            d0 = issue - pd.Timedelta(days=LOOKBACK - 1)
            win = pd.date_range(d0, issue + pd.Timedelta(days=HORIZON), freq="D")
            pts = [wx[n].reindex(win) for n in BASIN_POINTS[gid]]
            P = pd.concat([p["p"] for p in pts], axis=1)
            ev = pd.concat([p["evap"] for p in pts], axis=1).mean(1)
            ev = ev.where(ev.notna(), pd.Series([evc.get(min(d.dayofyear, 365), 0.5) for d in win], index=win))
            feat = pd.DataFrame({"p_mean": P.mean(1), "p_max": P.max(1), "snow": pd.concat([p["snow"] for p in pts], axis=1).mean(1),
                                 "tmax": pd.concat([p["tmax"] for p in pts], axis=1).mean(1),
                                 "tmin": pd.concat([p["tmin"] for p in pts], axis=1).mean(1), "evap": ev}, index=win)
            if extra_mm:                      # what-if: extra basin rain spread over the next 3 days
                for d in win[LOOKBACK:LOOKBACK + 3]:
                    feat.loc[d, "p_mean"] += extra_mm / 3; feat.loc[d, "p_max"] += extra_mm / 3
            wxz = (feat[WX_FEATS].values - np.array(st["wx_mean"])) / np.array(st["wx_std"])
            qz = ((flow[gid].reindex(win) - mu) / sd).values
            qcol = np.concatenate([np.nan_to_num(qz[:LOOKBACK], nan=0.0), np.zeros(HORIZON)])
            fut = np.concatenate([np.zeros(LOOKBACK), np.ones(HORIZON)])
            doy = win.dayofyear.values
            season = np.stack([np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)], 1)
            onehot = np.zeros((len(win), len(GIDS))); onehot[:, GIDS.index(gid)] = 1
            return torch.tensor(np.nan_to_num(np.concatenate([wxz, qcol[:, None], fut[:, None], season, onehot], 1))[None], dtype=torch.float32), win

        preds, prev = {}, {}
        X, win = inputs(today); Xp, _ = inputs(today - pd.Timedelta(days=1))
        with torch.no_grad():
            for k, ms in models.items():
                preds[k] = np.mean([m(X).numpy()[0] for m in ms], 0) * sd + mu
                prev[k] = np.mean([m(Xp).numpy()[0] for m in ms], 0) * sd + mu
        ens = (preds["lstm"] + preds["tcn"]) / 2
        q_today = float(flow[gid].get(today, np.nan))
        err = q_today - float((prev["lstm"][0] + prev["tcn"][0]) / 2) if np.isfinite(q_today) else 0.0
        corr = np.clip(ens + err * np.exp(-np.arange(1, HORIZON + 1) / TAU), 0, None)
        thr = metrics["gauges"][gid]["thresholds"]
        fdates = [d.strftime("%Y-%m-%d") for d in win[LOOKBACK:]]
        glofas_fc = [None if np.isnan(flow[gid].get(d, np.nan)) else round(float(flow[gid].get(d)), 1) for d in win[LOOKBACK:]]
        peak = float(corr.max())
        level = "evacuate" if peak >= thr["T10"] else "warning" if peak >= thr["T5"] else "watch" if peak >= thr["T2"] else "normal"
        rp = 1
        for T in (2, 5, 10, 25):
            if peak >= thr[f"T{T}"]: rp = T
        past_idx = pd.date_range(today - pd.Timedelta(days=29), today, freq="D")
        sk = metrics["gauges"][gid]["skill"]
        g = {"name": GAUGES[gid]["name"], "river": GAUGES[gid]["river"], "places": GAUGES[gid]["places"],
             "past_dates": [d.strftime("%Y-%m-%d") for d in past_idx],
             "past_q": [None if np.isnan(flow[gid].get(d, np.nan)) else round(float(flow[gid].get(d)), 1) for d in past_idx],
             "dates": fdates, "lstm": [round(float(x), 1) for x in np.clip(preds["lstm"], 0, None)],
             "tcn": [round(float(x), 1) for x in np.clip(preds["tcn"], 0, None)],
             "ensemble": [round(float(x), 1) for x in corr], "ensemble_raw": [round(float(x), 1) for x in ens],
             "glofas": glofas_fc, "thresholds": {k: round(v, 1) for k, v in thr.items()}, "level": level, "return_period": rp,
             "skill_NSE_lead3": {k: sk[k][2]["NSE"] for k in ("lstm", "tcn", "ensemble_corrected", "persistence") if k in sk}}
        # what-if: the same forecast with extra rain over the basin in the next 3 days (same error correction)
        wi = {"extra_mm": [0, 30, 60, 120, 200], "lstm": [], "tcn": [], "ensemble": []}
        for extra in wi["extra_mm"]:
            Xe, _ = inputs(today, extra)
            with torch.no_grad():
                pl = np.mean([m(Xe).numpy()[0] for m in models["lstm"]], 0) * sd + mu
                pt = np.mean([m(Xe).numpy()[0] for m in models["tcn"]], 0) * sd + mu
            ce = np.clip((pl + pt) / 2 + err * np.exp(-np.arange(1, HORIZON + 1) / TAU), 0, None)
            wi["lstm"].append([round(float(x), 1) for x in np.clip(pl, 0, None)])
            wi["tcn"].append([round(float(x), 1) for x in np.clip(pt, 0, None)])
            wi["ensemble"].append([round(float(x), 1) for x in ce])
        g["whatif"] = wi
        if gid in station_of and real is not None and tuned and all(tuned.values()):
            # forecast of the REAL flow: the fine-tuned models' rise or fall (ratio) applied to the latest IRSA figure
            # (today or yesterday). On the 2025-2026 test days this beat both "no change" and the uncorrected models.
            ser = real[station_of[gid]].dropna()

            def ft(Xi):
                with torch.no_grad():
                    return np.mean([np.mean([m(Xi).numpy()[0] for m in tuned[k]], 0) for k in tuned], 0) * sd + mu
            rf = ft(X)
            recent = ser[ser.index <= today]
            latest = None
            if len(recent) and (today - recent.index[-1]).days <= 1:
                dR, qR = recent.index[-1], float(recent.iloc[-1]); lag = (today - dR).days
                Xr, _ = inputs(dR - pd.Timedelta(days=1))
                rf = qR * rf / max(float(ft(Xr)[0]), 1.0)        # model's estimate for that day = its lead-1 forecast
                latest = {"date": dR.strftime("%Y-%m-%d"), "q": round(qR, 1)}
            g["real"] = {"station": REAL_NAME[station_of[gid]] + " (IRSA)", "latest": latest,
                         "past_q": [None if d not in ser.index else round(float(ser[d]), 1) for d in past_idx],
                         "forecast": [round(float(x), 1) for x in np.clip(rf, 0, None)],
                         "method": " + ".join(k.upper() for k in tuned) + " fine-tuned on real IRSA flows" +
                                   (": its forecast rise or fall applied to the latest IRSA report" if latest else
                                    " (no IRSA report for today or yesterday, so not anchored to a real value)")}
        if gid == "swat_mingora" and impacts:
            names = [s["scenario"] for s in impacts["scenarios"]]
            pick = {2: "2-year", 5: "5-year", 10: "10-year", 25: "25-year"}.get(rp)
            g["scenario"] = pick if pick in names else None
            g["rises_above_2yr_on"] = next((fdates[i] for i, v in enumerate(corr) if v >= thr["T2"]), None)
        out["gauges"][gid] = g
        print(f"{gid:15s} today {q_today:8.1f}  AI forecast day1 {corr[0]:8.1f} day7 {corr[-1]:8.1f}  GloFAS day7 {glofas_fc[-1]}  ({level})")
    json.dump(out, open(os.path.join(OUT_WEB, "river_forecast.json"), "w"), indent=1)
    print("written river_forecast.json")


if __name__ == "__main__":
    main()
