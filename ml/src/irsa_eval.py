"""Test GloFAS and the AI river forecasters against real measured flows (IRSA rim stations), and fine-tune the
forecasters on those real flows.
   ml/.venv/Scripts/python -I ml/src/irsa_eval.py
Needs ml/data/irsa_daily.csv (src/irsa.py) and ml/data/cache/dataset.npz + daily.csv.gz (src/dataset.py).

The archived IRSA reports are scattered days (about 260 in 2020-2026), so:
  - fit / fine-tune on real flows with dates up to 2023, stop training using 2024, and test on 2025-2026 only;
  - every method is scored on exactly the same test days.
Writes ml/reports/irsa_metrics.json, ml/reports/irsa_vs_glofas.png and, for the live forecast,
ml/models/<model>_irsa_s<seed>.pt (fine-tuned weights, used only for the 4 IRSA stations) + ml/models/irsa_map.json.
"""
import copy, glob, json, os, shutil, sys
import numpy as np
import pandas as pd
import torch
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import CACHE, ROOT, WEIGHTS, GAUGES, HORIZON, OUT_WEB
from models import make
from irsa import CSV, GAUGE_OF

REPORT = os.path.join(ROOT, "reports")
TAU = 2.0
FIT_END, VAL_YEAR, TEST_FROM = "2023-12-31", 2024, "2025-01-01"
torch.manual_seed(0); np.random.seed(0)
torch.set_num_threads(int(os.environ.get("KH_THREADS", "4")))


def nse(o, s):
    return float(1 - np.sum((s - o) ** 2) / np.sum((o - o.mean()) ** 2)) if len(o) > 2 else None


def mdape(o, s):
    return float(np.median(np.abs(s - o) / o) * 100) if len(o) else None


def score(o, s):
    o, s = np.asarray(o, float), np.asarray(s, float)
    return {"n": int(len(o)), "NSE": None if nse(o, s) is None else round(nse(o, s), 3),
            "typical_error_pct": None if not len(o) else round(mdape(o, s), 1),
            "bias_pct": None if not len(o) else round(float(s.mean() / o.mean() - 1) * 100, 1)}


def fit_map(g, r):
    """Real flow from GloFAS-scale flow: log R = a + b log G (least squares)."""
    b, a = np.polyfit(np.log(g), np.log(r), 1)
    return float(a), float(b)


def apply_map(ab, x):
    return np.exp(ab[0]) * np.clip(x, 1, None) ** ab[1]


def predict(m, X):
    m.eval()
    with torch.no_grad():
        return np.concatenate([m(torch.from_numpy(X[i:i + 4096])).numpy() for i in range(0, len(X), 4096)])


def load(path, kind, n_in):
    m = make(kind, n_in, HORIZON); m.load_state_dict(torch.load(path, weights_only=True)); return m


def finetune(m, X, Y, Mtr, Mva, epochs=100, lr=1e-4):
    """Fine-tune the whole network on real flows; loss only where a real value exists (mask)."""
    opt = torch.optim.Adam(m.parameters(), lr=lr, weight_decay=1e-5)
    tr = np.where(Mtr.sum(1) > 0)[0]
    Xt, Yt, Mt = torch.from_numpy(X), torch.from_numpy(Y), torch.from_numpy(Mtr)

    def val():
        p = predict(m, X)
        return float(((p - Y) ** 2 * Mva).sum() / Mva.sum())
    best, state, bad, hist = val(), copy.deepcopy(m.state_dict()), 0, []
    hist.append(round(best, 4))
    for ep in range(epochs):
        m.train(); perm = np.random.permutation(tr)
        for i in range(0, len(perm), 64):
            b = torch.from_numpy(perm[i:i + 64])
            p = m(Xt[b]); mk = Mt[b]
            loss = ((p - Yt[b]) ** 2 * mk).sum() / mk.sum().clamp(min=1)
            opt.zero_grad(); loss.backward(); torch.nn.utils.clip_grad_norm_(m.parameters(), 1.0); opt.step()
        v = val(); hist.append(round(v, 4))
        if v < best - 1e-4: best, state, bad = v, copy.deepcopy(m.state_dict()), 0
        else: bad += 1
        if bad >= 6: break
    m.load_state_dict(state)
    return m, hist


def main():
    irsa = pd.read_csv(CSV, parse_dates=["date"]).set_index("date").sort_index()
    st = json.load(open(os.path.join(CACHE, "stats.json")))
    daily = pd.read_csv(os.path.join(CACHE, "daily.csv.gz"), index_col=[0, 1], parse_dates=[1])
    gl = {g: daily.loc[g, "Q"] for g in GAUGES}
    station_of = {g: s for s, g in GAUGE_OF.items()}
    res = {"source": "IRSA Daily Water Situation reports (Wayback Machine copies + IRSA website)",
           "days": {s: int(irsa[s].notna().sum()) for s in GAUGE_OF}, "first": str(irsa.index.min().date()),
           "last": str(irsa.index.max().date()), "split": {"fit": "up to 2023", "early_stopping": "2024", "test": "2025-2026"}}

    # ---- A. same-day: GloFAS against the real flow ----
    A, maps = {}, {}
    for s, g in GAUGE_OF.items():
        r = irsa[s].dropna(); r = r[r.index.isin(gl[g].index)]
        gg = gl[g].reindex(r.index)
        lags = {}
        for lag in (-1, 0, 1):        # does IRSA's report date line up with GloFAS's day?
            x = gl[g].reindex(r.index + pd.Timedelta(days=lag)).values
            ok = np.isfinite(x)
            lags[lag] = round(float(np.corrcoef(np.log(x[ok]), np.log(r.values[ok]))[0, 1]), 3)
        fit = r.index <= FIT_END
        maps[g] = fit_map(gg[fit].values, r[fit].values)
        te = r.index >= TEST_FROM
        A[s] = {"gauge": g, "all_days": score(r, gg), "corr_log_by_lag": lags,
                "test_days_glofas": score(r[te], gg[te]),
                "test_days_glofas_mapped": score(r[te], apply_map(maps[g], gg[te].values)),
                "map_logR_eq_a_plus_b_logG": [round(v, 4) for v in maps[g]],
                "mean_real_m3s": round(float(r.mean()), 1), "mean_glofas_m3s": round(float(gg.mean()), 1)}
    res["same_day"] = A

    # ---- B. forecasts ----
    z = np.load(os.path.join(CACHE, "dataset.npz"))
    X = np.concatenate([z["val_X"], z["test_X"]]); D = np.concatenate([z["val_D"], z["test_D"]])
    G = np.concatenate([z["val_G"], z["test_G"]]); Q0z = np.concatenate([z["val_Q0"], z["test_Q0"]])
    keep = np.isin(G, list(GAUGE_OF.values()))
    X, D, G, Q0z = X[keep], D[keep], G[keep], Q0z[keep]
    order = np.lexsort((D, G)); X, D, G, Q0z = X[order], D[order], G[order], Q0z[order]
    dates = pd.to_datetime(D)
    mu = np.array([st["q"][g]["mean"] for g in G]); sd = np.array([st["q"][g]["std"] for g in G])
    Q0 = Q0z * sd + mu                                   # GloFAS on the issue day (m3/s)
    # real flow at each lead's target date, and on the issue day
    R = np.full((len(D), HORIZON), np.nan); R0 = np.full(len(D), np.nan)
    for g in GAUGE_OF.values():
        ser = irsa[station_of[g]]
        m = G == g
        R0[m] = ser.reindex(dates[m]).values
        for h in range(HORIZON):
            R[m, h] = ser.reindex(dates[m] + pd.Timedelta(days=h + 1)).values
    tdates = np.stack([dates + pd.Timedelta(days=h + 1) for h in range(HORIZON)], 1)
    T = pd.DatetimeIndex(tdates.ravel()).values.reshape(tdates.shape)
    has = ~np.isnan(R)
    Mtr = (has & (T <= np.datetime64(FIT_END))).astype(np.float32)
    Mva = (has & (pd.DatetimeIndex(T.ravel()).year.values.reshape(T.shape) == VAL_YEAR)).astype(np.float32)
    Mte = has & (T >= np.datetime64(TEST_FROM))
    Yz = np.nan_to_num((R - mu[:, None]) / sd[:, None]).astype(np.float32)

    def ecorr(p, obs0):
        """Yesterday's lead-1 forecast vs today's observed flow; carry the error forward with a fade."""
        out = p.copy()
        for i in range(1, len(p)):
            if G[i] == G[i - 1] and (dates[i] - dates[i - 1]).days == 1 and np.isfinite(obs0[i]):
                out[i] = p[i] + (obs0[i] - p[i - 1, 0]) * np.exp(-np.arange(1, HORIZON + 1) / TAU)
        return out

    base, tuned, hist = {}, {}, {}
    for kind in ("lstm", "tcn"):
        pb, pt = [], []
        for path in sorted(glob.glob(os.path.join(WEIGHTS, f"{kind}_s*.pt"))):
            seed = os.path.basename(path)[len(kind) + 2:-3]
            if not seed.isdigit():
                continue
            m = load(path, kind, X.shape[2])
            pb.append(predict(m, X) * sd[:, None] + mu[:, None])
            m, hist[f"{kind}_s{seed}"] = finetune(m, X, Yz, Mtr, Mva)
            torch.save(m.state_dict(), os.path.join(WEIGHTS, f"{kind}_irsa_s{seed}.pt"))
            pt.append(predict(m, X) * sd[:, None] + mu[:, None])
            print(kind, seed, "val loss by pass:", hist[f"{kind}_s{seed}"], flush=True)
        base[kind], tuned[kind] = np.mean(pb, 0), np.mean(pt, 0)
    ai = ecorr((base["lstm"] + base["tcn"]) / 2, Q0)                       # today's app forecast (GloFAS scale)
    # which fine-tuned models to use: chosen on the 2024 validation days only (never on the test days)
    vb = {k: float(np.mean([min(v) for n, v in hist.items() if n.startswith(k + "_")])) for k in tuned}
    use = [k for k in tuned if vb[k] <= 1.25 * min(vb.values())]
    for k in tuned:
        if k not in use:
            for f in glob.glob(os.path.join(WEIGHTS, f"{k}_irsa_s*.pt")): os.remove(f)
    print("validation loss", vb, "-> using", use, flush=True)
    ft = np.mean([tuned[k] for k in use], 0)
    ft_now = np.full(len(D), np.nan)                       # fine-tuned model's estimate of today (yesterday's lead 1)
    for i in range(1, len(D)):
        if G[i] == G[i - 1] and (dates[i] - dates[i - 1]).days == 1:
            ft_now[i] = ft[i - 1, 0]
    methods = {
        "AI forecast (trained on GloFAS)": ai,
        "AI forecast + GloFAS-to-real conversion": np.stack([apply_map(maps[g], ai[i]) for i, g in enumerate(G)]),
        "Fine-tuned on real flows": ft,
        "Fine-tuned + today's real flow": ecorr(ft, R0),
        # the forecast rise or fall (as a ratio) applied to today's real flow
        "AI change applied to today's real flow": R0[:, None] * ai / np.clip(Q0, 1, None)[:, None],
        "Fine-tuned change applied to today's real flow": R0[:, None] * ft / np.clip(ft_now, 1, None)[:, None],
        "No change (today's real flow)": np.repeat(R0[:, None], HORIZON, 1),
    }
    month = pd.DatetimeIndex(T.ravel()).month.values.reshape(T.shape)
    wet = (month >= 6) & (month <= 9)
    B = {}
    for s, g in GAUGE_OF.items():
        B[s] = {}
        for h in (1, 3, 7):
            sel = (G == g) & Mte[:, h - 1] & np.isfinite(R0) & np.isfinite(ft_now)   # same days for every method
            B[s][f"lead{h}"] = {k: score(R[sel, h - 1], p[sel, h - 1]) for k, p in methods.items()}
            sw = sel & wet[:, h - 1]
            B[s][f"lead{h}_flood_season"] = {k: score(R[sw, h - 1], p[sw, h - 1]) for k, p in methods.items()}
    pooled = {}
    for key in [f"lead{h}{x}" for h in (1, 3, 7) for x in ("", "_flood_season")]:
        pooled[key] = {}
        for k in methods:
            v = [B[s][key][k]["NSE"] for s in GAUGE_OF if B[s][key][k]["NSE"] is not None]
            e = [B[s][key][k]["typical_error_pct"] for s in GAUGE_OF if B[s][key][k]["typical_error_pct"] is not None]
            pooled[key][k] = {"mean_NSE": round(float(np.mean(v)), 3) if v else None,
                              "mean_typical_error_pct": round(float(np.mean(e)), 1) if e else None,
                              "days": int(sum(B[s][key][k]["n"] for s in GAUGE_OF))}
    res["forecast_test_2025_2026"] = B
    res["forecast_summary"] = pooled
    res["finetune_val_loss"] = hist
    res["finetune_models_used"] = use
    os.makedirs(REPORT, exist_ok=True)
    json.dump(res, open(os.path.join(REPORT, "irsa_metrics.json"), "w"), indent=1)
    json.dump({g: {"a": a, "b": b, "station": station_of[g]} for g, (a, b) in maps.items()},
              open(os.path.join(WEIGHTS, "irsa_map.json"), "w"), indent=1)
    json.dump({"use": use, "validation_loss_2024": {k: round(v, 4) for k, v in vb.items()},
               "method": "fine-tuned forecast's rise or fall (ratio) applied to the latest real IRSA flow"},
              open(os.path.join(WEIGHTS, "irsa_finetune.json"), "w"), indent=1)
    print(json.dumps({"days": res["days"], "same_day": {s: {k: A[s][k] for k in ("all_days", "corr_log_by_lag", "test_days_glofas", "test_days_glofas_mapped")} for s in A},
                      "summary": pooled}, indent=1))
    plot(irsa, gl, station_of)
    # small copy for the AI Models page
    shutil.copy(os.path.join(REPORT, "irsa_vs_glofas.png"), os.path.join(OUT_WEB, "irsa_vs_glofas.png"))
    json.dump({"days": res["days"], "first": res["first"], "last": res["last"], "split": res["split"],
               "same_day": {s: {k: A[s][k] for k in ("gauge", "all_days", "test_days_glofas", "test_days_glofas_mapped",
                                                      "mean_real_m3s", "mean_glofas_m3s")} for s in A},
               "forecast_summary": pooled,
               "lead3": {s: B[s]["lead3"] for s in B}},
              open(os.path.join(OUT_WEB, "irsa_check.json"), "w"), indent=1)


def plot(irsa, gl, station_of):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    names = {"tarbela_inflow": "Indus: Tarbela inflow (IRSA) vs GloFAS at Besham",
             "kabul_nowshera": "Kabul at Nowshera (IRSA) vs GloFAS",
             "mangla_inflow": "Jhelum: Mangla inflow (IRSA) vs GloFAS at Kohala",
             "marala": "Chenab at Marala (IRSA) vs GloFAS"}
    fig, axes = plt.subplots(4, 1, figsize=(13, 12), sharex=True)
    for ax, (s, g) in zip(axes, GAUGE_OF.items()):
        q = gl[g].loc["2020-01-01":]
        ax.plot(q.index, q.values, color="#2363a8", lw=0.9, label="GloFAS (what the models learned)")
        r = irsa[s].dropna()
        ax.scatter(r.index, r.values, s=9, color="#e5383b", zorder=3, label="IRSA measured (archived reports)")
        ax.set_title(names[s], fontsize=10); ax.set_ylabel("m³/s")
    axes[0].legend(fontsize=8, loc="upper left")
    fig.suptitle("Real measured river flow (IRSA) against GloFAS, 2020-2026")
    fig.tight_layout(); fig.savefig(os.path.join(REPORT, "irsa_vs_glofas.png"), dpi=105); plt.close(fig)


if __name__ == "__main__":
    main()
