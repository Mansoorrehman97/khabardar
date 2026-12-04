# Khabardar AI: flood prediction and impact models

This folder adds AI and physics models to Khabardar **without changing how the app runs**. To see each model working on its own, open **`web/models.html`** (the AI Models page, linked from the control room). The Python models run
offline (on a laptop or a server) and write small files into `web/data/model/`. The control room reads them
(`web/js/ai.js`). If the files are missing, the app works exactly as before.

| Step | Model | What it does | Code | Output for the app |
|---|---|---|---|---|
| 1 | **LSTM** | Forecasts daily river flow 1–7 days ahead at 6 gauges | `src/models.py`, `src/train.py` | `river_forecast.json` |
| 2 | **TCN** | A second forecaster with the same inputs, compared with the LSTM; the app shows both and their average | same | `river_skill.json` |
| 1+2 | **Real flows (IRSA)** | Collects IRSA's daily reports of real measured flow, tests GloFAS and the models against them, fine-tunes the TCN on them, and forecasts the real flow at the 4 rim stations | `src/irsa.py`, `src/irsa_eval.py` | `river_forecast.json` (`real`), `irsa_check.json` |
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

**Checked against real river flows (IRSA).** IRSA's Daily Water Situation report gives the real measured flow at the
rim stations, but IRSA keeps only about 8 days online. We collected **268 daily reports** (Sept 2020 – Dec 2026, about
40 days a year) from copies saved by the Internet Archive plus IRSA's site; every report is kept only if its four
stations add up to its printed total (all 268 did). Stations: Indus (Tarbela inflow ↔ GloFAS at Besham), Kabul at
Nowshera, Jhelum (Mangla inflow ↔ GloFAS at Kohala; Mangla also receives the Poonch, so it is larger) and Chenab at Marala.

- **GloFAS reads low at all four**: on average 23% (Tarbela), 35% (Kabul), 38% (Mangla) and 45% (Marala) below the real
  flow; typical same-day error 25–49%. So the models, which learned GloFAS, inherit that error.
- **Fine-tuning on real flows** (fit on reports up to 2023, stopped on 2024, tested on 2025–2026; the TCN was chosen
  over the LSTM on the 2024 validation days) roughly halves the error against the real flow:

| Forecast of the real flow, test days 2025–2026 (mean of 4 stations) | 1 day | 3 days | 7 days | Jun–Sep, 3 days |
|---|---|---|---|---|
| AI trained on GloFAS only (typical error · NSE) | 46% · 0.32 | 44% · 0.24 | 49% · 0.10 | 41% · −3.1 |
| AI fine-tuned on IRSA | 25% · 0.81 | 27% · 0.80 | 27% · 0.81 | 23% · −0.6 |
| **AI fine-tuned + today's IRSA flow** (used in the app) | 8.4% · 0.89 | 12.9% · **0.83** | 17.8% · **0.87** | **16.3% · 0.58** |
| No change (today's IRSA flow) | **6.8% · 0.90** | **12.2%** · 0.79 | **12.1%** · 0.80 | 18.4% · 0.22 |
| Test days (4 stations together) | 364 | 248 | 68 | 36 |

  "Today's IRSA flow" version: the fine-tuned forecast's rise or fall (as a ratio) is applied to the latest real
  figure. It catches big changes better than "no change" (higher NSE at 3 and 7 days and in the flood season), while on
  ordinary steady days "no change" is as good or better. The test days are few (only 36 flood-season days at 3 days
  ahead) and this method was picked after seeing these scores, so treat them as indicative; the daily record will
  confirm or correct them. Full scores: `reports/irsa_metrics.json`; plot: `reports/irsa_vs_glofas.png`.

**Live weather correction (December 2026 fix).** The live forecasts used to drift upward in winter (Kabul's 7-day
forecast reached 321 m³/s against 199 from GloFAS). Two causes in the live weather input, neither in the models: (1) the
request asked for 7 forecast days, but Open-Meteo counts today as day 1, so day +7 was a copy of day +6; (2) rain was
bias-corrected by a ratio learned from the last 91 days, which after a dry autumn reached 3 and tripled a forecast
storm. Now the request covers all 7 days, and rain, snow and temperatures are corrected with tables learned from
**2022–2026** (Open-Meteo's archive of the same forecast models against NASA POWER, per point and month: quantile
mapping for rain and snow, mean offsets for temperature). Hindcast December 2025 – November 2026 (same models and
samples, only the weather changed; tables fitted on earlier years; `reports/weather_correction_check.json`):

| Weather given to the models (7 days ahead) | NSE | Median bias | Forecast ≥ 1.5× actual | Worst overshoot |
|---|---|---|---|---|
| NASA POWER (as in training) | 0.965 | +0.5% | 1.3% | 4.5× |
| Open-Meteo, uncorrected | 0.665 | +15.1% | 18.4% | 5.2× |
| Open-Meteo, old 91-day ratio | 0.964 | −0.8% | 2.1% | 3.3× |
| **Open-Meteo, 2022–2026 quantile mapping (now used)** | **0.963** | −3.5% | **1.7%** | **2.5×** |

On 4 December 2026 the 7-day forecasts went from 605 → 409 m³/s (Indus; GloFAS 450), 321 → 183 (Kabul; 199),
295 → 250 (Jhelum; 252) and 464 → 203 (Chenab; 196).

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
ml/.venv/Scripts/python -I ml/src/wx_qmap.py download   # Open-Meteo archived forecasts 2022-2026 at the 23 points (paced)
ml/.venv/Scripts/python -I ml/src/wx_qmap.py fit        # live weather correction tables -> ml/models/wx_qmap.json
ml/.venv/Scripts/python -I ml/src/wx_qmap.py check      # hindcast of the correction (reports/weather_correction_check.json)
ml/.venv/Scripts/python -m pip install pypdfium2     # reads IRSA's PDF reports
ml/.venv/Scripts/python -I ml/src/irsa.py download   # 268 IRSA reports (Internet Archive copies + IRSA site), paced
ml/.venv/Scripts/python -I ml/src/irsa.py parse      # -> ml/data/irsa_daily.csv (real flows, m³/s)
ml/.venv/Scripts/python -I ml/src/irsa_eval.py       # GloFAS + models vs real flows; fine-tuned TCN -> ml/models/tcn_irsa_s1.pt
ml/.venv/Scripts/python -I ml/src/forecast.py        # today's forecast (+ rain what-if, + real-flow forecast) -> web/data/model/river_forecast.json
ml/.venv/Scripts/python -I ml/src/page_assets.py     # files for the AI Models page (scores, flood animation, examples)
```

`irsa.py today` and `forecast.py` are the only steps to repeat every day. They run automatically every morning at
05:30 Pakistan time with the GitHub Action `.github/workflows/daily-forecast.yml`, which saves IRSA's newest reports
into `ml/data/irsa_daily.csv` (so the real record grows by one day a day) and commits it with the new
`river_forecast.json`, so Vercel republishes the site. If IRSA's site cannot be reached, the forecast still runs. To run it by hand: GitHub → Actions → "Daily AI river forecast" → Run workflow.

## Data

| Data | Source | Used for |
|---|---|---|
| Daily weather 1996–2026 (rain, snowfall, Tmax, Tmin, evapotranspiration) at 23 points upstream of the gauges | NASA POWER (MERRA-2) | LSTM/TCN inputs |
| Daily river flow 1996–2026 at 6 gauges | GloFAS v4 (Copernicus EMS) via the Open-Meteo Flood API | LSTM/TCN target (see limits) |
| Real measured daily flow at 4 rim stations, 268 days 2020–2026 + every new day | IRSA Daily Water Situation reports (pakirsa.gov.pk; older days from Internet Archive copies) | Testing, fine-tuning, real-flow forecast |
| Live weather (last 90 days + next 7) and live river flow | Open-Meteo forecast and flood APIs | Daily forecast |
| Archived forecasts of the same weather models, 2022–2026, at the 23 points | Open-Meteo Historical Forecast API | Live weather correction tables |
| Terrain | Copernicus DEM GLO-30 (AWS open data) | 2D flood model |
| Land cover / roughness / farmland | ESA WorldCover 2021, 10 m (AWS open data) | 2D model roughness, farmland exposure |
| Rivers, roads, bridges, villages | OpenStreetMap (Overpass API) | Channel, exposure |
| Buildings | Microsoft Global ML Building Footprints | Exposure |
| Population | WorldPop 2020 constrained, 100 m | Exposure |
| Flood sizes for the Swat | Observed annual peaks at Munda Headworks 1999–2018 (KP Irrigation Department, in Ahmed et al. 2021) | Scenario peaks |
| Radar flood labels | Sen1Floods11 hand-labelled chips (Cloud to Street / Google) | U-Net training |
| Radar images of Pakistan | Sentinel-1 RTC, Microsoft Planetary Computer | U-Net maps |

## Honest limits

- **The main river forecasters learn GloFAS, which reads 23–45% below the real flow** at the IRSA stations. For those
  four stations a TCN fine-tuned on real IRSA flows forecasts the real flow, but the real record is patchy (about 40
  archived days a year) and the Swat has no IRSA station. A full, continuous record (WAPDA request or GRDC account)
  would allow retraining from scratch; the daily IRSA archive builds one from now on. GloFAS also underestimates
  small steep rivers like the Swat.
- **Training weather (NASA MERRA-2) differs from the live forecast weather (Open-Meteo models).** The live forecast
  corrects Open-Meteo towards NASA with tables learned from 2022–2026 (`src/wx_qmap.py`; see "Live weather
  correction" above). The correction is tested on archived short-range forecasts, so it fixes the bias between the
  two weather sources but not the error of a 7-day weather forecast itself.
- **Mangla's IRSA inflow is noisy** (computed from the reservoir balance; winter day-to-day swings of about 10%, against
  3–4% at the other stations), so the real-flow forecast for the Jhelum can jump on day 1 when the latest report is an
  outlier.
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
