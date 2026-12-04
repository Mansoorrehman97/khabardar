"""Khabardar AI models - shared configuration (gauges, weather points, paths, periods)."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))          # .../ml
REPO = os.path.dirname(ROOT)
RAW = os.path.join(ROOT, "data", "raw")          # downloaded files (untrusted data, never imported)
CACHE = os.path.join(ROOT, "data", "cache")      # derived arrays
RUNS = os.path.join(ROOT, "runs")                # training output, logs
WEIGHTS = os.path.join(ROOT, "models")           # published trained weights (committed): lstm_s*.pt, tcn_s*.pt, unet.pt
OUT_WEB = os.path.join(REPO, "web", "data", "model")   # what the web app reads

START = "1996-01-01"
END = "2026-11-25"

# River gauges. lat/lon = the GloFAS v4 grid cell on the MAIN channel (found by searching the 5x5 neighbourhood
# for the largest flow; the town coordinates often fall on a side stream). "places" = Khabardar places this gauge
# informs. "irsa" = the IRSA rim station whose real daily figures can replace GloFAS as the training target later.
GAUGES = {
    "indus_besham":   {"name": "Indus at Besham Qila",  "river": "Indus",  "lat": 34.825, "lon": 72.875,
                       "places": ["dasu", "attock"], "irsa": "Indus at Tarbela (inflow)"},
    "kabul_nowshera": {"name": "Kabul at Nowshera",     "river": "Kabul",  "lat": 34.025, "lon": 71.975,
                       "places": ["nowshera", "charsadda", "peshawar"], "irsa": "Kabul at Nowshera"},
    "jhelum_kohala":  {"name": "Jhelum at Kohala",      "river": "Jhelum", "lat": 34.075, "lon": 73.475,
                       "places": ["muzaffarabad"], "irsa": "Jhelum at Mangla (inflow)"},
    "chenab_marala":  {"name": "Chenab at Marala",      "river": "Chenab", "lat": 32.675, "lon": 74.425,
                       "places": ["marala", "sialkot"], "irsa": "Chenab at Marala"},
    "swat_chakdara":  {"name": "Swat at Chakdara",      "river": "Swat",   "lat": 34.675, "lon": 72.025,
                       "places": ["charsadda"], "irsa": None},
    "swat_mingora":   {"name": "Swat near Mingora",     "river": "Swat",   "lat": 34.775, "lon": 72.275,
                       "places": ["mingora", "madyan", "bahrain"], "irsa": None},
}

# Weather points in each gauge's upstream catchment (NASA POWER / MERRA-2, ~0.5 degree cells).
WX_POINTS = {
    "leh": (34.15, 77.58), "skardu": (35.30, 75.63), "gilgit": (35.92, 74.31), "hunza": (36.32, 74.66),
    "astore": (35.37, 74.86), "dasu": (35.29, 73.29),
    "kabul": (34.53, 69.17), "jalalabad": (34.43, 70.45), "panjshir": (35.30, 69.30), "chitral": (35.85, 71.79),
    "asadabad": (34.87, 71.15),
    "srinagar": (34.08, 74.80), "pahalgam": (34.01, 75.32), "gurez": (34.63, 74.84), "muzaffarabad": (34.37, 73.47),
    "naran": (34.90, 73.65),
    "kishtwar": (33.31, 75.77), "lahaul": (32.57, 77.03), "doda": (33.15, 75.55), "udhampur": (32.93, 75.14),
    "jammu": (32.73, 74.86),
    "kalam": (35.48, 72.58), "mingora": (34.77, 72.36),
}
BASIN_POINTS = {
    "indus_besham":   ["leh", "skardu", "gilgit", "hunza", "astore", "dasu"],
    "kabul_nowshera": ["kabul", "jalalabad", "panjshir", "chitral", "asadabad", "kalam", "mingora"],
    "jhelum_kohala":  ["srinagar", "pahalgam", "gurez", "muzaffarabad", "naran"],
    "chenab_marala":  ["kishtwar", "lahaul", "doda", "udhampur", "jammu"],
    "swat_chakdara":  ["kalam", "mingora"],
    "swat_mingora":   ["kalam", "mingora"],
}
POWER_PARAMS = ["PRECTOTCORR", "PRECSNOLAND", "T2M_MAX", "T2M_MIN", "EVPTRNS"]

# Model setup
LOOKBACK = 90        # days of history the model reads (matches what the live forecast API can supply)
HORIZON = 7          # days ahead it forecasts
SPLITS = {"train": ("1996-01-01", "2016-12-31"), "val": ("2017-01-01", "2020-12-31"), "test": ("2021-01-01", END)}

for d in (RAW, CACHE, RUNS, OUT_WEB):
    os.makedirs(d, exist_ok=True)
