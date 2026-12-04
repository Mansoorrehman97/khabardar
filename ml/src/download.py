"""Download training data (resumable, polite):
   - NASA POWER daily weather (MERRA-2) for every upstream weather point, 1996 onwards
   - GloFAS v4 daily river discharge (Copernicus EMS, via the Open-Meteo Flood API) for every gauge
   Files are written under ml/data/raw/ only. Run:  ml/.venv/Scripts/python -I ml/src/download.py
"""
import json, os, sys, time, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import RAW, START, END, GAUGES, WX_POINTS, POWER_PARAMS

UA = {"User-Agent": "khabardar-research/1.0 (flood early warning prototype)"}


def get_json(url, tries=6):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            wait = 900 if e.code == 429 else 30 * (i + 1)
            print(f"  HTTP {e.code}; waiting {wait} s", flush=True)
            time.sleep(wait)
        except Exception as e:
            print(f"  {e}; retrying", flush=True)
            time.sleep(30 * (i + 1))
    raise RuntimeError("failed: " + url)


def power():
    d = os.path.join(RAW, "nasa_power"); os.makedirs(d, exist_ok=True)
    for name, (la, lo) in WX_POINTS.items():
        out = os.path.join(d, f"{name}.json")
        if os.path.exists(out):
            continue
        url = ("https://power.larc.nasa.gov/api/temporal/daily/point?parameters=" + ",".join(POWER_PARAMS) +
               f"&community=AG&longitude={lo}&latitude={la}&start={START.replace('-', '')}&end={END.replace('-', '')}&format=JSON")
        print("POWER", name, flush=True)
        js = get_json(url)
        with open(out, "w") as f:
            json.dump({"lat": la, "lon": lo, "parameter": js["properties"]["parameter"]}, f)
        time.sleep(3)


def glofas(pause=300):
    """Each gauge in two chunks of ~15 years (each well under the free API's per-minute weight), paced."""
    d = os.path.join(RAW, "glofas"); os.makedirs(d, exist_ok=True)
    chunks = [(START, "2011-06-30"), ("2011-07-01", END)]
    first = True
    for gid, g in GAUGES.items():
        for a, b in chunks:
            out = os.path.join(d, f"{gid}_{a[:4]}.json")
            if os.path.exists(out):
                continue
            if not first:
                time.sleep(pause)
            first = False
            url = (f"https://flood-api.open-meteo.com/v1/flood?latitude={g['lat']}&longitude={g['lon']}"
                   f"&daily=river_discharge&start_date={a}&end_date={b}")
            print("GloFAS", gid, a, b, flush=True)
            js = get_json(url)
            with open(out, "w") as f:
                json.dump({"lat": js["latitude"], "lon": js["longitude"], "daily": js["daily"]}, f)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("all", "power"):
        power()
    if what in ("all", "glofas"):
        glofas()
    print("done", what)
