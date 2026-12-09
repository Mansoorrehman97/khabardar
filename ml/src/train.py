"""Train a river-flow forecaster.   ml/.venv/Scripts/python -I ml/src/train.py lstm 1   (model kind, seed)
Continue an earlier run (e.g. one stopped early):   ml/.venv/Scripts/python -I ml/src/train.py tcn 1 --resume
(starts from runs/<kind>_s<seed>.pt, or ml/models/ if missing, at half the learning rate; saves only improvements)"""
import json, os, sys, time
import numpy as np
import torch
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import CACHE, RUNS, WEIGHTS, HORIZON
from models import make

torch.set_num_threads(int(os.environ.get("KH_THREADS", max(1, (os.cpu_count() or 4) - 2))))


def load():
    z = np.load(os.path.join(CACHE, "dataset.npz"), allow_pickle=False)
    return {s: (torch.from_numpy(z[f"{s}_X"]), torch.from_numpy(z[f"{s}_Y"])) for s in ("train", "val", "test")}


def run(kind, seed, epochs=40, patience=6, bs=256, lr=1e-3, resume=False):
    torch.manual_seed(seed); np.random.seed(seed)
    d = load()
    Xtr, Ytr = d["train"]; Xva, Yva = d["val"]
    model = make(kind, Xtr.shape[2], HORIZON)
    path = os.path.join(RUNS, f"{kind}_s{seed}.pt")
    if resume:
        start = path if os.path.exists(path) else os.path.join(WEIGHTS, f"{kind}_s{seed}.pt")
        model.load_state_dict(torch.load(start, weights_only=True)); lr = lr / 2
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    sched = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, factor=0.5, patience=2)
    lossf = torch.nn.MSELoss()
    best, bad, log = 1e9, 0, []
    if resume:
        model.eval()
        with torch.no_grad():
            best = float(np.mean([lossf(model(Xva[i:i + 2048]), Yva[i:i + 2048]).item() for i in range(0, len(Xva), 2048)]))
        print(f"{kind} s{seed} resumed, val {best:.4f}", flush=True)
    t0 = time.time()
    for ep in range(epochs):
        model.train()
        perm = torch.randperm(len(Xtr))
        tot = 0.0
        for i in range(0, len(perm), bs):
            b = perm[i:i + bs]
            opt.zero_grad()
            loss = lossf(model(Xtr[b]), Ytr[b])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            tot += loss.item() * len(b)
        model.eval()
        with torch.no_grad():
            vl = float(np.mean([lossf(model(Xva[i:i + 2048]), Yva[i:i + 2048]).item() for i in range(0, len(Xva), 2048)]))
        sched.step(vl)
        log.append({"epoch": ep + 1, "train": tot / len(perm), "val": vl, "sec": round(time.time() - t0)})
        print(f"{kind} s{seed} ep{ep + 1:02d} train {tot / len(perm):.4f} val {vl:.4f} ({time.time() - t0:.0f}s)", flush=True)
        if vl < best - 1e-4:
            best, bad = vl, 0
            torch.save(model.state_dict(), path)
        else:
            bad += 1
            if bad >= patience:
                break
    with open(os.path.join(RUNS, f"{kind}_s{seed}{'_resume' if resume else ''}.log.json"), "w") as f:
        json.dump({"best_val": best, "epochs": log, "params": sum(p.numel() for p in model.parameters())}, f, indent=1)
    return best


if __name__ == "__main__":
    kind = sys.argv[1]; resume = "--resume" in sys.argv
    seeds = [int(s) for s in sys.argv[2:] if s.isdigit()] or [1]
    for s in seeds:
        run(kind, s, resume=resume)
