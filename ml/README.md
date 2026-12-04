# Khabardar AI: flood prediction and impact models

This folder adds AI and physics models to Khabardar **without changing how the app runs**. To see each model working on its own, open **`web/models.html`** (the AI Models page, linked from the control room). The Python models run
offline (on a laptop or a server) and write small files into `web/data/model/`. The control room reads them
(`web/js/ai.js`). If the files are missing, the app works exactly as before.

| Step | Model | What it does | Code | Output for the app |
|---|---|---|---|---|
| 1 | **LSTM** | Forecasts daily river flow 1–7 days ahead at 6 gauges | `src/models.py`, `src/train.py` | `river_forecast.json` |
| 2 | **TCN** | A second forecaster with the same inputs, compared with the LSTM; the app shows both and their average | same | `river_skill.json` |
| 3 | **2D flood model** (open stand-in for HEC-RAS 2D) | Spreads river water over the Swat valley: depth, extent, arrival time, duration for 6 flood sizes | `src/swat_prep.py`, `src/flood2d.py` | `swat/*.png`, `swat/impacts.json` |
| 4 | **Exposure** | Villages, buildings, roads, bridges, farmland and people inside each flood | `src/exposure.py` | `swat/impacts.json` |
| 5 | **U-Net** | Finds water in Sentinel-1 radar images (sees through clouds) | `src/unet.py` | `unet/*.png`, `unet/flood_maps.json` |
| 6 | **YOLO26-Seg** | Finds buildings, bridges and roads in drone / high-resolution images | `src/infra_yolo.py` | GeoJSON for the exposure step |

## Results (December 2026)

**River forecasts.** Test years 2021–2026 (never used in training; includes the 2022 and 2025 floods), average NSE over
the 6 gauges (1 = perfect). One LSTM and one TCN with the same seed are compared; "AI forecast" is their average with
error correction (yesterday's forecast for today vs today's flow, faded over about 2 days).

| Model | 1 day ahead | 3 days ahead | 7 days ahead |
|---|---|---|---|
| LSTM | 0.959 | 0.945 | 0.915 |
| TCN | 0.974 | 0.955 | 0.929 |
| **AI forecast** (average + error correction) | **0.986** | **0.959** | **0.931** |
| "No change" (today's flow) | 0.986 | 0.939 | 0.862 |
| Calendar average | 0.806 | 0.806 | 0.806 |

The TCN beat the LSTM at every lead time (and was still improving when training was stopped at 15 passes; the LSTM
had converged). Flood detection (above the 2-year level, 3 days ahead) is good on the Kabul (CSI 0.70: 82% of flood
days caught, 18% false alarms) and weak elsewhere, partly because GloFAS itself misses floods on small steep rivers:
in August 2022 GloFAS barely rose on the Swat while the real flood was huge. Plots: `reports/events_lead1.png`,
`reports/events_lead3.png`; all scores: `reports/metrics.json`.

**Swat 2D flood scenarios** (60 m cells, Khwazakhela to Chakdara):

| Flood | Peak (m³/s) | Flooded (km²) | Buildings | People (est.) | Roads (km) | Bridges | Villages / towns |
|---|---|---|---|---|---|---|---|
| 2-year | 550 | 12.0 | 30 | 362 | 1.5 | 3 | 7 |
| 5-year | 1,000 | 20.3 | 69 | 834 | 3.3 | 6 | 10 |
| 10-year | 1,550 | 28.4 | 163 | 1,969 | 6.5 | 7 | 13 |
| 25-year | 2,900 | 44.6 | 612 | 7,394 | 17.0 | 8 | 14 |
| 50-year | 4,700 | 58.4 | 1,250 | 15,101 | 31.6 | 14 | 15 |
| 2010-type | 6,000 | 64.7 | 1,796 | 21,697 | 42.3 | 15 | 16 |

Most affected in a 25-year flood: Chakdara, Barikot, Khwazakhela, Kanju, Manglawar, Sangota, Kabal, Udigram.
Ninety per cent of flooded land lies within 420–720 m of the river. People = flooded buildings × 12.1 people per
building (WorldPop 2020 / Microsoft buildings in the area).

**U-Net** (Sen1Floods11 hand-labelled test chips, 90 chips never seen in training): IoU 0.624, F1 0.768,
precision 0.793, recall 0.745 — against IoU 0.447, F1 0.618 for the classic radar threshold (VV below −15 dB).
Pakistan maps: Swat valley 31 Aug – 1 Sep 2022 (17.3 km² water), Chenab at Sialkot–Narowal 4 Sep 2025 (86.5 km²).

**YOLO26-Seg**: pipeline tested on Ultralytics' sample image (5 objects segmented); not yet trained on buildings.

**Known weakness of the live forecast:** at low winter flows the models can drift upward over the week (Kabul and
Chenab in December 2026), even after bias-correcting the weather; flood-season skill is what the test scores measure.

## Run it

```powershell
py -3.12 -m venv ml/.venv
ml/.venv/Scripts/python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
ml/.venv/Scripts/python -m pip install numpy pandas requests scipy matplotlib rasterio pyproj shapely numba pillow onnx onnxruntime scikit-image
# optional, step 6 only (AGPL-3.0):  ml/.venv/Scripts/python -m pip install ultralytics

ml/.venv/Scripts/python -I ml/src/download.py        # weather + river history (paced, about an hour)
ml/.venv/Scripts/python -I ml/src/dataset.py         # model-ready arrays
ml/.venv/Scripts/python -I ml/src/train.py lstm 1 2 3
ml/.venv/Scripts/python -I ml/src/train.py tcn 1 2 3
ml/.venv/Scripts/python -I ml/src/evaluate.py        # test scores + event plots (ml/reports/)
ml/.venv/Scripts/python -I ml/src/swat_prep.py       # terrain, land cover, OSM, buildings, population
ml/.venv/Scripts/python -I ml/src/flood2d.py         # 6 flood scenarios
ml/.venv/Scripts/python -I ml/src/exposure.py        # impacts + map overlays
ml/.venv/Scripts/python -I ml/src/unet.py download   # Sen1Floods11 (about 1 GB)
ml/.venv/Scripts/python -I ml/src/unet.py train
ml/.venv/Scripts/python -I ml/src/unet.py infer      # Pakistan water maps from Sentinel-1
ml/.venv/Scripts/python -I ml/src/forecast.py        # today's forecast (+ rain what-if) -> web/data/model/river_forecast.json
ml/.venv/Scripts/python -I ml/src/page_assets.py     # files for the AI Models page (scores, flood animation, examples)
```

`forecast.py` is the only step to repeat every day. It runs automatically every morning at 05:30 Pakistan time
with the GitHub Action `.github/workflows/daily-forecast.yml`, which commits the new `river_forecast.json` so Vercel
republishes the site. To run it by hand: GitHub → Actions → "Daily AI river forecast" → Run workflow.

## Data

| Data | Source | Used for |
|---|---|---|
| Daily weather 1996–2026 (rain, snowfall, Tmax, Tmin, evapotranspiration) at 23 points upstream of the gauges | NASA POWER (MERRA-2) | LSTM/TCN inputs |
| Daily river flow 1996–2026 at 6 gauges | GloFAS v4 (Copernicus EMS) via the Open-Meteo Flood API | LSTM/TCN target (see limits) |
| Live weather (last 90 days + next 7) and live river flow | Open-Meteo forecast and flood APIs | Daily forecast |
| Terrain | Copernicus DEM GLO-30 (AWS open data) | 2D flood model |
| Land cover / roughness / farmland | ESA WorldCover 2021, 10 m (AWS open data) | 2D model roughness, farmland exposure |
| Rivers, roads, bridges, villages | OpenStreetMap (Overpass API) | Channel, exposure |
| Buildings | Microsoft Global ML Building Footprints | Exposure |
| Population | WorldPop 2020 constrained, 100 m | Exposure |
| Flood sizes for the Swat | Observed annual peaks at Munda Headworks 1999–2018 (KP Irrigation Department, in Ahmed et al. 2021) | Scenario peaks |
| Radar flood labels | Sen1Floods11 hand-labelled chips (Cloud to Street / Google) | U-Net training |
| Radar images of Pakistan | Sentinel-1 RTC, Microsoft Planetary Computer | U-Net maps |

## Honest limits

- **The river forecasters learn GloFAS, not real gauges.** Real daily gauge data for Pakistan need a WAPDA request or
  a GRDC account. Until then the LSTM and TCN learn to forecast GloFAS's flow from weather; they can track GloFAS but
  cannot be more accurate than it. The code is ready for real data: replace the target series with IRSA / WAPDA /
  GRDC gauge records and retrain. GloFAS also underestimates small steep rivers like the Swat.
- **Training weather (NASA MERRA-2) differs from the live forecast weather (Open-Meteo models).** This adds error
  to live forecasts; a later step is to correct the bias between the two.
- **The 2D model is not HEC-RAS.** It solves the same kind of shallow-water equations (local inertial, as in
  LISFLOOD-FP) on 60 m cells. HEC-RAS 2D needs a Windows install whose licence the user must accept; its depth,
  arrival and duration rasters can replace these files without changing the app.
- **Terrain is 30 m and has no river bed.** Depth maps are indicative (elevation errors are about 1–3 m); embankments
  and channels are not surveyed. The river channel is carved 3 m deep so it carries about a 2-year flood.
- **Scenario flood sizes are scaled from a downstream gauge** (Munda) and are approximate.
- **U-Net was trained on Sen1Floods11 (11 flood events worldwide)**, not on Pakistan; the Pakistan maps show water
  seen by radar, including rivers and lakes.
- **YOLO26-Seg needs a building/bridge training set and high-resolution images**, which are not free for Pakistan;
  the module is ready and tested on a sample image only. Ultralytics YOLO is AGPL-3.0.
