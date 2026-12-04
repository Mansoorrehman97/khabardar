"""2D flood spreading model for the Swat pilot (local-inertial shallow-water scheme, Bates et al. 2010 /
de Almeida et al. 2012 - the same family of equations as LISFLOOD-FP and HEC-RAS 2D's diffusion-wave option).

It is the open stand-in for HEC-RAS 2D until HEC-RAS is installed on this laptop: the inputs (terrain, roughness,
river, inflow hydrographs) and the outputs (depth, extent, arrival time, duration per cell) are the same, so HEC-RAS
results can replace these files later without changing the app.

   ml/.venv/Scripts/python -I ml/src/flood2d.py          -> runs every scenario, writes ml/data/cache/swat_runs.npz
"""
import json, os, sys, time
import numpy as np
from numba import njit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import CACHE
from scipy import ndimage

G = 9.81
WET = 0.15            # m: a cell counts as flooded above this depth
# ESA WorldCover class -> Manning's n
MANNING = {10: 0.12, 20: 0.07, 30: 0.045, 40: 0.05, 50: 0.10, 60: 0.035, 70: 0.03, 80: 0.033, 90: 0.06, 95: 0.08, 100: 0.04}
CHANNEL_N = 0.035


def setup():
    g = np.load(os.path.join(CACHE, "swat_grid.npz"))
    z = g["z"].astype(np.float64); lc = g["lc"]; river = g["river"].astype(bool); dx = float(g["dx"])
    z = np.where(np.isnan(z), np.nanmax(z), z)
    n = np.vectorize(lambda c: MANNING.get(int(c), 0.06))(lc).astype(np.float64)
    # height above the river (approximate HAND): elevation minus the elevation of the nearest river cell
    _, (iy, ix) = ndimage.distance_transform_edt(~river, return_indices=True)
    zr = ndimage.minimum_filter(np.where(river, z, 1e9), size=5)
    zr = np.where(river, np.minimum(z, zr), z)
    hand = z - zr[iy, ix]
    active = hand < 35.0
    # burn the river channel so it carries ordinary floods (about a 2-year flood) before spilling
    depth_ch = 3.0
    zb = np.where(river, z - depth_ch, z)
    n = np.where(river, CHANNEL_N, n)
    # river cells sorted by elevation: inflow at the top end, outflow at the bottom end
    ry, rx = np.nonzero(river & active)
    order = np.argsort(z[ry, rx])
    lo = order[:6]; hi = order[-6:]
    inflow = np.stack([ry[hi], rx[hi]], 1); outflow = np.stack([ry[lo], rx[lo]], 1)
    slope = float((z[ry[hi], rx[hi]].mean() - z[ry[lo], rx[lo]].mean()) /
                  (dx * np.hypot(ry[hi].mean() - ry[lo].mean(), rx[hi].mean() - rx[lo].mean()) + 1))
    return dict(z=zb, n=n, active=active, river=river, inflow=inflow, outflow=outflow, dx=dx,
                slope=max(slope, 0.001), hand=hand, transform=g["transform"], pop=g["pop"], lc=lc)


@njit(cache=True)
def step(z, h, qx, qy, n, act, dx, dt):
    ny, nx = h.shape
    # x faces: between (i, j-1) and (i, j)
    for i in range(ny):
        for j in range(1, nx):
            if not (act[i, j - 1] and act[i, j]):
                qx[i, j] = 0.0; continue
            el = z[i, j - 1] + h[i, j - 1]; er = z[i, j] + h[i, j]
            hf = max(el, er) - max(z[i, j - 1], z[i, j])
            if hf <= 1e-3:
                qx[i, j] = 0.0; continue
            nf = 0.5 * (n[i, j - 1] + n[i, j])
            q = (qx[i, j] - G * hf * dt * (er - el) / dx) / (1.0 + G * dt * nf * nf * abs(qx[i, j]) / hf ** (7.0 / 3.0))
            # do not take more water than the upwind cell holds in one step
            lim = (h[i, j - 1] if q > 0 else h[i, j]) * dx / (4.0 * dt)
            qx[i, j] = max(-lim, min(lim, q))
    for i in range(1, ny):
        for j in range(nx):
            if not (act[i - 1, j] and act[i, j]):
                qy[i, j] = 0.0; continue
            el = z[i - 1, j] + h[i - 1, j]; er = z[i, j] + h[i, j]
            hf = max(el, er) - max(z[i - 1, j], z[i, j])
            if hf <= 1e-3:
                qy[i, j] = 0.0; continue
            nf = 0.5 * (n[i - 1, j] + n[i, j])
            q = (qy[i, j] - G * hf * dt * (er - el) / dx) / (1.0 + G * dt * nf * nf * abs(qy[i, j]) / hf ** (7.0 / 3.0))
            lim = (h[i - 1, j] if q > 0 else h[i, j]) * dx / (4.0 * dt)
            qy[i, j] = max(-lim, min(lim, q))
    hmax = 0.0
    for i in range(ny):
        for j in range(nx):
            if not act[i, j]:
                continue
            dh = dt / dx * (qx[i, j] - (qx[i, j + 1] if j + 1 < nx else 0.0) + qy[i, j] - (qy[i + 1, j] if i + 1 < ny else 0.0))
            h[i, j] = max(0.0, h[i, j] + dh)
            if h[i, j] > hmax:
                hmax = h[i, j]
    return hmax


@njit(cache=True)
def track(h, t_hours, maxd, first, dur_steps, river, dt):
    ny, nx = h.shape
    for i in range(ny):
        for j in range(nx):
            d = h[i, j]
            if d > maxd[i, j]:
                maxd[i, j] = d
            if d > 0.15 and not river[i, j]:
                if first[i, j] < 0:
                    first[i, j] = t_hours
                dur_steps[i, j] += dt


def hydrograph(qpeak, qbase=150.0, t_peak=18.0, t_end=60.0):
    """Flash-flood shaped inflow (m3/s) vs time (h): gamma-like rise to the peak, slower fall."""
    t = np.arange(0, t_end + 0.25, 0.25)
    k = 4.0
    shape = (t / t_peak) ** k * np.exp(k * (1 - t / t_peak))
    return t, qbase + (qpeak - qbase) * shape


def simulate(m, qpeak, t_end=60.0, alpha=0.6, dt_max=8.0, verbose=True):
    z, n, act, dx = m["z"], m["n"], m["active"], m["dx"]
    ny, nx = z.shape
    h = np.zeros_like(z); qx = np.zeros((ny, nx + 1)); qy = np.zeros((ny + 1, nx))
    # start with the river at base flow depth so the first hours are not spent filling the channel
    h[m["river"] & act] = 1.0
    maxd = np.zeros_like(z); first = -np.ones_like(z); dur = np.zeros_like(z)
    th, qh = hydrograph(qpeak, t_end=t_end)
    t, hmax, rating, stage_pt = 0.0, 1.0, [], tuple(m["inflow"][0])
    inn, out = m["inflow"], m["outflow"]
    bank_t = None
    t0 = time.time()
    while t < t_end * 3600:
        dt = min(dt_max, alpha * dx / np.sqrt(G * max(hmax, 0.5)))
        qin = np.interp(t / 3600, th, qh)
        if bank_t is None and qin >= CLOCK_Q * 0.98:  # inflow reaches the 2-year flood: the clock for arrival times
            bank_t = t / 3600
        hmax = step(z, h, qx, qy, n, act, dx, dt)
        # inflow: spread over the top river cells
        h[inn[:, 0], inn[:, 1]] += qin * dt / (dx * dx * len(inn))
        # outflow: normal depth at the bottom river cells
        ho = h[out[:, 0], out[:, 1]]
        qo = ho ** (5 / 3) * np.sqrt(m["slope"]) / CHANNEL_N * dx      # m3/s per cell
        h[out[:, 0], out[:, 1]] = np.maximum(0, ho - qo * dt / (dx * dx))
        t += dt
        track(h, t / 3600 - (bank_t if bank_t is not None else 1e9), maxd, first, dur, m["river"], dt)
        if len(rating) == 0 or t / 3600 - rating[-1][0] >= 0.5:
            rating.append((t / 3600, float(qin), float(z[stage_pt] + h[stage_pt])))
        if verbose and int(t) % 21600 < dt:
            print(f"  Qp {qpeak:.0f}: t={t / 3600:5.1f} h  Qin={qin:6.0f}  hmax={hmax:5.2f} m  wet cells={(h > WET).sum()}  ({time.time() - t0:.0f}s)", flush=True)
    first = np.where(first < 0, np.nan, first)
    return dict(maxd=maxd.astype(np.float32), arrival=first.astype(np.float32), duration=(dur / 3600).astype(np.float32),
                rating=np.array(rating, np.float32), bank_t=bank_t)


# Scenarios: peak inflow at the top of the reach (m3/s). Return periods come from a Log-Pearson III fit to the observed
# annual peaks of the Swat at Munda Headworks 1999-2018 (KP Irrigation Department, in Ahmed et al. 2021: 2-yr 909,
# 5-yr 1636, 10-yr 2582, 25-yr 4804, 50-yr 7781 m3/s; 2010 flood 10052 m3/s), scaled by 0.6 to this smaller reach
# (catchment above Chakdara is roughly 45% of Munda's; peak flows scale with about area^0.7). Approximate.
SCENARIOS = [("2-year", 550), ("5-year", 1000), ("10-year", 1550), ("25-year", 2900), ("50-year", 4700),
             ("2010-type", 6000)]
CLOCK_Q = 550        # m3/s: arrival times are counted from when the inflow passes the 2-year flood


def run_one(name):
    """Run one scenario and save it on its own (so scenarios can run in parallel processes)."""
    m = setup()
    qp = dict(SCENARIOS)[name]
    print("active cells", int(m["active"].sum()), "of", m["active"].size, "slope", round(m["slope"], 4), flush=True)
    r = simulate(m, qp)
    wet = (r["maxd"] > WET) & ~m["river"]
    print(f"{name}: peak {qp} m3/s -> flooded {wet.sum() * m['dx'] ** 2 / 1e6:.1f} km2", flush=True)
    np.savez_compressed(os.path.join(CACHE, f"swat_run_{name}.npz"), **{f: v for f, v in r.items() if f != "bank_t"})


def merge():
    m = setup()
    runs = {}
    for name, qp in SCENARIOS:
        z = np.load(os.path.join(CACHE, f"swat_run_{name}.npz"))
        runs[name] = {f: z[f] for f in z.files}
    np.savez_compressed(os.path.join(CACHE, "swat_runs.npz"),
                        **{f"{k}__{f}": v for k, r in runs.items() for f, v in r.items()},
                        names=np.array([s[0] for s in SCENARIOS]), peaks=np.array([s[1] for s in SCENARIOS]),
                        active=m["active"], river=m["river"], hand=m["hand"].astype(np.float32))
    print("merged", len(runs), "scenarios")


def main():
    m = setup()
    print("active cells", int(m["active"].sum()), "of", m["active"].size, "slope", round(m["slope"], 4), flush=True)
    runs = {}
    for name, qp in SCENARIOS:
        r = simulate(m, qp)
        wet = (r["maxd"] > WET) & ~m["river"]
        print(f"{name}: peak {qp} m3/s -> flooded {wet.sum() * m['dx'] ** 2 / 1e6:.1f} km2", flush=True)
        runs[name] = r
    np.savez_compressed(os.path.join(CACHE, "swat_runs.npz"),
                        **{f"{k}__{f}": v for k, r in runs.items() for f, v in r.items() if f != "bank_t"},
                        names=np.array([s[0] for s in SCENARIOS]), peaks=np.array([s[1] for s in SCENARIOS]),
                        active=m["active"], river=m["river"], hand=m["hand"].astype(np.float32))
    print("saved runs")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "merge":
        merge()
    elif len(sys.argv) > 1:
        run_one(sys.argv[1])
    else:
        main()
