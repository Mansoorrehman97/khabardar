"""Compare LSTM, TCN, their average, and two simple baselines on the test years (2021 onwards: includes the 2022 and
2025 floods). Writes ml/reports/metrics.json, event plots, and web/data/model/river_skill.json for the app.
   ml/.venv/Scripts/python -I ml/src/evaluate.py
"""
import glob, json, os, sys
import numpy as np
import pandas as pd
import torch
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import CACHE, RUNS, ROOT, OUT_WEB, GAUGES, HORIZON, SPLITS
from models import make

REPORT = os.path.join(ROOT, "reports"); os.makedirs(REPORT, exist_ok=True)


def nse(o, s):
    return float(1 - np.sum((s - o) ** 2) / np.sum((o - o.mean()) ** 2))


def kge(o, s):
    r = np.corrcoef(o, s)[0, 1]
    return float(1 - np.sqrt((r - 1) ** 2 + (s.std() / o.std() - 1) ** 2 + (s.mean() / o.mean() - 1) ** 2))


def thresholds(daily):
    """Flood levels per gauge from the annual maxima 1996-2026 (Gumbel fit): 2-, 5-, 10- and 25-year."""
    out = {}
    for gid in GAUGES:
        q = daily.loc[gid, "Q"].dropna()
        am = q.groupby(q.index.year).max()
        am = am[am.index < 2026] if len(am) > 5 else am
        mu, sd = am.mean(), am.std()
        beta = sd * np.sqrt(6) / np.pi; loc = mu - 0.5772 * beta
        out[gid] = {f"T{T}": float(loc - beta * np.log(-np.log(1 - 1 / T))) for T in (2, 5, 10, 25)}
        out[gid]["mean"] = float(q.mean())
    return out


def seeds(kind):
    return {os.path.basename(p)[len(kind) + 2:-3] for p in glob.glob(os.path.join(RUNS, f"{kind}_s*.pt"))}


def predict(kind, X, use=None):
    """Average of the trained seeds; `use` limits it to the seeds both models have, so the comparison is fair."""
    outs = []
    for p in sorted(glob.glob(os.path.join(RUNS, f"{kind}_s*.pt"))):
        if use is not None and os.path.basename(p)[len(kind) + 2:-3] not in use:
            continue
        m = make(kind, X.shape[2], HORIZON); m.load_state_dict(torch.load(p, weights_only=True)); m.eval()
        with torch.no_grad():
            outs.append(np.concatenate([m(torch.from_numpy(X[i:i + 4096])).numpy() for i in range(0, len(X), 4096)]))
    return np.mean(outs, axis=0) if outs else None, len(outs)


TAU = 2.0     # days: how fast the correction fades


def error_correct(p, Q0, D, G, tau=TAU):
    """Operational error correction: yesterday's forecast for today vs today's flow; carry that error forward with an
    exponential fade (lead h gets error x exp(-h / tau)). Uses only information available at the issue time."""
    out = p.copy()
    dates = pd.to_datetime(D)
    for i in range(1, len(p)):
        if G[i] == G[i - 1] and (dates[i] - dates[i - 1]).days == 1:
            e = Q0[i] - p[i - 1, 0]
            out[i] = p[i] + e * np.exp(-np.arange(1, p.shape[1] + 1) / tau)
    return out


def main():
    z = np.load(os.path.join(CACHE, "dataset.npz"))
    st = json.load(open(os.path.join(CACHE, "stats.json")))
    daily = pd.read_csv(os.path.join(CACHE, "daily.csv.gz"), index_col=[0, 1], parse_dates=[1])
    thr = thresholds(daily)
    X, Y, Q0, D, G = (z["test_X"], z["test_Y"], z["test_Q0"], z["test_D"], z["test_G"])
    preds, nmodels = {}, {}
    common = seeds("lstm") & seeds("tcn")
    for k in ("lstm", "tcn"):
        preds[k], nmodels[k] = predict(k, X, common)
    preds["ensemble"] = (preds["lstm"] + preds["tcn"]) / 2
    preds["ensemble_corrected"] = error_correct(preds["ensemble"], Q0, D, G)
    preds["persistence"] = np.repeat(Q0[:, None], HORIZON, axis=1)
    # climatology: mean flow on that calendar day in the training years
    a, b = SPLITS["train"]
    clim = {}
    for gid in GAUGES:
        q = daily.loc[gid, "Q"].loc[a:b]
        clim[gid] = q.groupby(q.index.dayofyear).mean()
    climz = np.zeros_like(Y)
    for i, (d, g) in enumerate(zip(D, G)):
        base = pd.Timestamp(d)
        for h in range(HORIZON):
            doy = min((base + pd.Timedelta(days=h + 1)).dayofyear, 365)
            climz[i, h] = (clim[g].get(doy, np.nan) - st["q"][g]["mean"]) / st["q"][g]["std"]
    preds["climatology"] = climz

    def to_q(arr, gids):
        mu = np.array([st["q"][g]["mean"] for g in gids]); sd = np.array([st["q"][g]["std"] for g in gids])
        return arr * sd[:, None] + mu[:, None]

    obs = to_q(Y, G)
    res = {"test_period": f"{SPLITS['test'][0]} to {SPLITS['test'][1]}", "models_averaged": nmodels, "gauges": {}}
    for gid in GAUGES:
        m = G == gid
        o = obs[m]
        gres = {}
        for k, p in preds.items():
            s = to_q(p[m], G[m])
            leads = []
            for h in range(HORIZON):
                oo, ss = o[:, h], s[:, h]
                t2 = thr[gid]["T2"]
                hit = np.sum((oo >= t2) & (ss >= t2)); miss = np.sum((oo >= t2) & (ss < t2)); fa = np.sum((oo < t2) & (ss >= t2))
                leads.append({"lead": h + 1, "NSE": round(nse(oo, ss), 3), "KGE": round(kge(oo, ss), 3),
                              "RMSE": round(float(np.sqrt(np.mean((ss - oo) ** 2))), 1),
                              "POD": None if hit + miss == 0 else round(float(hit / (hit + miss)), 2),
                              "FAR": None if hit + fa == 0 else round(float(fa / (hit + fa)), 2),
                              "CSI": None if hit + miss + fa == 0 else round(float(hit / (hit + miss + fa)), 2)})
            gres[k] = leads
        res["gauges"][gid] = {"name": GAUGES[gid]["name"], "samples": int(m.sum()), "skill": gres, "thresholds": thr[gid]}
    # summary: average NSE over gauges, lead 1, 3 and 7
    summ = {}
    for k in preds:
        summ[k] = {f"lead{L}": round(float(np.mean([res["gauges"][g]["skill"][k][L - 1]["NSE"] for g in GAUGES])), 3) for L in (1, 3, 7)}
    res["summary_mean_NSE"] = summ
    json.dump(res, open(os.path.join(REPORT, "metrics.json"), "w"), indent=1)
    json.dump({"summary_mean_NSE": summ, "test_period": res["test_period"],
               "gauges": {g: {"name": v["name"], "thresholds": v["thresholds"],
                              "NSE_lead3": {k: v["skill"][k][2]["NSE"] for k in preds},
                              "CSI_lead3": {k: v["skill"][k][2]["CSI"] for k in preds}} for g, v in res["gauges"].items()}},
              open(os.path.join(OUT_WEB, "river_skill.json"), "w"), indent=1)
    print(json.dumps(summ, indent=1))
    plots(preds, obs, D, G, st, thr, to_q)


def plots(preds, obs, D, G, st, thr, to_q):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    events = [("swat_mingora", "2022-07-15", "2022-09-15", "Swat near Mingora, 2022 monsoon"),
              ("kabul_nowshera", "2022-07-15", "2022-09-15", "Kabul at Nowshera, 2022 monsoon"),
              ("chenab_marala", "2025-08-01", "2025-09-20", "Chenab at Marala, 2025 Punjab floods"),
              ("indus_besham", "2022-06-15", "2022-09-15", "Indus at Besham, 2022")]
    for lead in (1, 3):
        fig, axes = plt.subplots(2, 2, figsize=(13, 7.5))
        for ax, (gid, a, b, title) in zip(axes.ravel(), events):
            m = (G == gid) & (D >= a) & (D <= b)
            if not m.any():
                ax.set_title(title + " (no data)"); continue
            dates = pd.to_datetime(D[m]) + pd.Timedelta(days=lead)
            ax.plot(dates, obs[m][:, lead - 1], color="black", lw=2, label="GloFAS (target)")
            for k, c in (("lstm", "#2363a8"), ("tcn", "#f0592a"), ("persistence", "#999999")):
                ax.plot(dates, to_q(preds[k][m], G[m])[:, lead - 1], color=c, lw=1.4, label=k.upper() if k != "persistence" else "Persistence")
            ax.axhline(thr[gid]["T2"], color="#c62828", ls="--", lw=1, label="2-year flood level")
            ax.set_title(title, fontsize=10); ax.set_ylabel("m³/s"); ax.tick_params(axis="x", labelsize=7)
        axes[0, 0].legend(fontsize=7)
        fig.suptitle(f"Khabardar river forecasts, {lead}-day lead (test years, not used in training)")
        fig.tight_layout(); fig.savefig(os.path.join(REPORT, f"events_lead{lead}.png"), dpi=110); plt.close(fig)


if __name__ == "__main__":
    main()
