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
| 3b | **HAND flood maps** | Flood extent, depth and impacts for any flow on two big-river reaches: the Kabul (Peshawar valley) and the Chenab (Marala – Khanki), tuned and checked on Sentinel-1 radar images of real floods | `src/hand_fim.py` | `hand/*.png`, `hand/impacts.json` |
| 4 | **Exposure** | Villages, buildings, roads, bridges, farmland and people inside each flood | `src/exposure.py`, `src/hand_fim.py` | `swat/impacts.json`, `hand/impacts.json` |
| 5 | **U-Net** | Finds water in Sentinel-1 radar images (sees through clouds) | `src/unet.py` | `unet/*.png`, `unet/flood_maps.json` |
| 6 | **YOLO26-Seg** | Outlines buildings in high-resolution satellite or drone images; fine-tuned on free Maxar images of the 2022 floods with Microsoft's outlines as labels, tested on a town it never saw | `src/yolo_data.py`, `src/infra_yolo.py` | `yolo/metrics.json`, GeoJSON for the exposure step |

## Results (December 2026)

**River forecasts.** Test years 2021–2026 (never used in training; includes the 2022 and 2025 floods), average NSE over
the 6 gauges (1 = perfect). One LSTM and one TCN with the same seed are compared; "AI forecast" is their average with
error correction (yesterday's forecast for today vs today's flow, faded over about 2 days).

| Model | 1 day ahead | 3 days ahead | 7 days ahead |
|---|---|---|---|
| LSTM | 0.959 | 0.945 | 0.915 |
| TCN | 0.974 | 0.955 | 0.927 |
| **AI forecast** (average + error correction) | **0.986** | **0.959** | **0.930** |
| "No change" (today's flow) | 0.986 | 0.939 | 0.862 |
| Calendar average | 0.806 | 0.806 | 0.806 |

The TCN beat the LSTM at every lead time. It was still improving when first stopped at 15 passes, so in December 2026
its training was continued at half the learning rate until it stopped improving: validation loss fell 5% (0.0277 →
0.0264) but the test scores did not change (7-day NSE 0.929 → 0.927). The continued model is kept, because it was
chosen on validation, not on the test years. Flood detection (above the 2-year level, 3 days ahead) is good on the
Kabul (CSI 0.67: 77% of flood days caught, 17% false alarms) and weak elsewhere, partly because GloFAS itself misses floods on small steep rivers:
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
| AI trained on GloFAS only (typical error · NSE) | 45% · 0.32 | 42% · 0.25 | 49% · 0.11 | 41% · −3.1 |
| AI fine-tuned on IRSA | 25% · 0.82 | 30% · 0.81 | 29% · 0.84 | 24% · −0.5 |
| **AI fine-tuned + today's IRSA flow** (used in the app) | 8.7% · 0.90 | 12.8% · **0.85** | 14.3% · **0.90** | **16.2% · 0.64** |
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

**HAND flood maps for the big rivers** (`src/hand_fim.py`, 30 m cells, flows on the GloFAS scale like the app's
forecast). For every cell: its height above the nearest river cell (Copernicus DEM; river lines from OpenStreetMap
plus the permanent water joined to them), then a synthetic rating curve for the reach (Manning's equation over the
valley's shape, roughness from ESA WorldCover; the method behind NOAA's national flood maps, Nobre et al. 2011, Zheng
et al. 2018) turns a flow into a water level, and every cell below that level and connected to the river is flooded.
One roughness factor per reach is tuned on radar water seen in Sentinel-1 during a real flood (VV below −15 dB):

| Reach | Radar image (GloFAS flow) | Radar flood on land | Tuned map (CSI) | Flat height, best case | Check on another day |
|---|---|---|---|---|---|
| Chenab, Marala – Wazirabad – Khanki | 28 Aug 2025 (3,054 m³/s) | 310 km² | **0.45** | 0.45 (3 m) | **0.61** on 27 Aug 2025 (3,706 m³/s); flat 3 m: 0.61 |
| Kabul, Warsak – Charsadda – Nowshera | 6 Sep 2022 (1,351 m³/s) | 9 km² | 0.06, not used | 0.06 | – |

CSI = area flooded in both ÷ area flooded in either, on land (30–60% is usual for this kind of map). The Chenab map
matches the radar on 45% of the combined flood on the day it was tuned and on 61% the day before, which it was not
tuned on. A flat height picked with hindsight does as well on these two days, whose flows are close, so they cannot
show what the rating curve adds (different levels for different flows); radar images at other flows would. The
Kabul's only radar image came nine days after the 2022 peak, when the water had drained, so the Kabul borrows the
Chenab's factor and its maps are uncertain (embankments are not in the 30 m terrain, and GloFAS reads low at
Nowshera). The Jhelum at Muzaffarabad is not mapped: it is a narrow gorge that 30 m terrain cannot resolve, and
Microsoft's outlines cover few of its buildings.

| Flood (GloFAS scale) | Chenab: flooded | buildings | people (est.) | main roads | villages | Kabul: flooded | buildings | people (est.) | main roads | villages |
|---|---|---|---|---|---|---|---|---|---|---|
| 2-year | 297 km² | 5,879 | 71,116 | 77 km | 117 | 135 km² | 9,533 | 94,352 | 28 km | 114 |
| 5-year | 372 km² | 7,880 | 95,322 | 99 km | 149 | 190 km² | 16,736 | 165,643 | 49 km | 136 |
| 10-year | 469 km² | 11,865 | 143,527 | 121 km | 214 | 216 km² | 21,089 | 208,726 | 63 km | 143 |
| 25-year | 536 km² | 14,732 | 178,208 | 142 km | 236 | 240 km² | 25,788 | 255,234 | 74 km | 149 |

People = flooded buildings × people per building (WorldPop 2020 ÷ Microsoft buildings: 12.1 on the Chenab, 9.9 on the
Kabul). The Chenab's floodplain (the bela) is kilometres wide, so even a 2-year flood covers much of it.

**U-Net** (Sen1Floods11 hand-labelled test chips, 90 chips never seen in training): IoU 0.648, F1 0.787,
precision 0.780, recall 0.794 — against IoU 0.447, F1 0.618 for the classic radar threshold (VV below −15 dB). The first
version scored IoU 0.624 but, on wide floods in Planetary Computer RTC images, marked mostly the edges of the water.
It was retrained in December 2026 on GitHub Actions with harder examples (random radar gain, speckle, coarser pixels;
`unet.py adapt`, 20 passes from the first version's weights) and kept by a fixed rule (`unet.py adopt`: test IoU may drop
by at most 0.02, and the share of a wide flood found must rise by at least 25 points):

| Chenab flood, Marala – Khanki, 28 Aug 2025 (radar threshold: 496 km² of water) | U-Net water | Share of the threshold's water found |
|---|---|---|
| First U-Net | 74 km² | 10.5% |
| **Retrained U-Net (in use)** | 401 km² | **55.3%** |

It still misses parts of the widest river channels, and part of what it adds lies outside the threshold's water (flooded
fields or false water; there is no survey to tell), so the HAND maps stay tuned on the threshold.
Pakistan maps with the retrained U-Net: Swat valley 31 Aug – 1 Sep 2022 (36.8 km² water; first U-Net 17.3 km²), Chenab at
Sialkot–Narowal 4 Sep 2025 (211.2 km²; first U-Net 86.5 km²).

**YOLO26-Seg** (buildings; fine-tuned on GitHub Actions for 45 passes at 640 px, see "Training on GitHub Actions"
below). Images: Maxar Open Data of the 2022 floods; labels: Microsoft's building outlines. Split by place: trained on Swat,
Mardan and Charsadda (351 chips, 12,371 buildings), validated on another Swat image (100 chips), tested on Nowshera
(120 chips, 5,960 buildings), which it never saw:

| Place | Building-area overlap (IoU) | Area precision / recall | Outlines drawn / labelled | mAP50 (per building) |
|---|---|---|---|---|
| Validation: Swat | 0.47 | 0.63 / 0.66 | 6,644 / 5,401 | 0.06 |
| **Test: Nowshera** | **0.57** | **0.71 / 0.74** | 5,805 / 5,960 | 0.30 |

Outlines count at confidence 0.10 or more, a cut-off chosen on the validation place only (the best area F1 among
cut-offs that draw at most 25% more outlines than labelled buildings); YOLO's scores run low on these images, and at the
default 0.25 it finds only 38% of the test building area. Microsoft's outlines are an imperfect yardstick: they often
join touching houses into one block, and sit about 4 m off Maxar's image at Charsadda (within 1 m at Nowshera), so the
per-building mAP reads low, worst in Swat's dense old towns. Weights: `models/yolo_buildings.pt` (6.6 MB).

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
ml/.venv/Scripts/python -I ml/src/unet.py adapt      # retrain with harder examples (better on GitHub Actions, see below)
ml/.venv/Scripts/python -I ml/src/unet.py adopt      # wide-flood check; keeps the retrained U-Net only if it passes, redoes the maps
ml/.venv/Scripts/python -I ml/src/hand_fim.py prep          # terrain, rivers, HAND, buildings, roads for the 3 reaches
ml/.venv/Scripts/python -I ml/src/hand_fim.py observe       # radar flood on the tuning day (VV < -15 dB)
ml/.venv/Scripts/python -I ml/src/hand_fim.py observe-check # radar flood on the check day
ml/.venv/Scripts/python -I ml/src/hand_fim.py run           # tune, check, scenarios, impacts -> web/data/model/hand/
ml/.venv/Scripts/python -I ml/src/wx_qmap.py download   # Open-Meteo archived forecasts 2022-2026 at the 23 points (paced)
ml/.venv/Scripts/python -I ml/src/wx_qmap.py fit        # live weather correction tables -> ml/models/wx_qmap.json
ml/.venv/Scripts/python -I ml/src/wx_qmap.py check      # hindcast of the correction (reports/weather_correction_check.json)
ml/.venv/Scripts/python -m pip install pypdfium2     # reads IRSA's PDF reports
ml/.venv/Scripts/python -I ml/src/irsa.py download   # 268 IRSA reports (Internet Archive copies + IRSA site), paced
ml/.venv/Scripts/python -I ml/src/irsa.py parse      # -> ml/data/irsa_daily.csv (real flows, m³/s)
ml/.venv/Scripts/python -I ml/src/irsa_eval.py       # GloFAS + models vs real flows; fine-tuned TCN -> ml/models/tcn_irsa_s1.pt
ml/.venv/Scripts/python -I ml/src/forecast.py        # today's forecast (+ rain what-if, + real-flow forecast) -> web/data/model/river_forecast.json
ml/.venv/Scripts/python -I ml/src/page_assets.py     # files for the AI Models page (scores, flood animation, examples)
# step 6 (optional, AGPL-3.0; several hours on a CPU)
ml/.venv/Scripts/python -I ml/src/yolo_data.py         # Maxar chips + Microsoft outlines -> ml/data/raw/yolo (split by place)
ml/.venv/Scripts/python -I ml/src/infra_yolo.py train ml/data/raw/yolo/data.yaml 20 512 4
ml/.venv/Scripts/python -I ml/src/infra_yolo.py evaluate ml/data/raw/yolo/data.yaml   # val + Nowshera test -> web/data/model/yolo/
```

`irsa.py today` and `forecast.py` are the only steps to repeat every day. They run automatically every morning at
05:30 Pakistan time with the GitHub Action `.github/workflows/daily-forecast.yml`, which saves IRSA's newest reports
into `ml/data/irsa_daily.csv` (so the real record grows by one day a day) and commits it with the new
`river_forecast.json`, so Vercel republishes the site. If IRSA's site cannot be reached, the forecast still runs. To run it by hand: GitHub → Actions → "Daily AI river forecast" → Run workflow.

### Training on GitHub Actions

The two heavy models train on GitHub's free runners (4 CPUs, 16 GB memory; free for public repositories) with
`.github/workflows/train-models.yml`: edit `ml/train-request.txt` and push, or GitHub → Actions → "Train AI models" →
Run workflow. The YOLO job builds the dataset, trains within a time limit (at most about 5 hours, a GitHub job can run
6) and scores it on Nowshera; the U-Net job retrains and checks the U-Net. Each job commits its results
(`web/data/model/yolo/`, `ml/models/yolo_buildings.pt`, `web/data/model/unet/`, `ml/reports/`) and keeps the full
training run as a download for 14 days.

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
| Radar images of Pakistan | Sentinel-1 RTC, Microsoft Planetary Computer | U-Net maps; radar flood (VV below −15 dB) to tune and check the HAND maps |
| Flood sizes for the Chenab and Kabul | GloFAS v4 annual peaks 1996–2026 (Gumbel fit) | HAND scenario flows (GloFAS scale) |
| High-resolution satellite images | Maxar Open Data Program, Pakistan floods 2022 (WorldView-2/3, GeoEye-1), CC BY-NC 4.0 | YOLO training and test images |
| Building outlines as labels | Microsoft Global ML Building Footprints (ODbL) | YOLO labels |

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
  seen by radar, including rivers and lakes. Its wide-flood check is against the classic threshold, not a survey, and the
  retrained U-Net still misses parts of the widest river channels.
- **HAND maps** were tuned on one radar image (Chenab) and checked on the day before; the Kabul map borrows the
  Chenab's setting, and embankments are not in the 30 m terrain. A flat 3 m water level does about as well on the
  Chenab's wide floodplain; HAND's value is that it works for any flow without a radar image.
- **YOLO26-Seg learned from Microsoft's AI outlines**, not a survey, so its score measures agreement with them. It
  outlines buildings only; bridges and roads need labelled images. Maxar's images are free for non-commercial use
  (CC BY-NC 4.0): a government deployment would use SUPARCO or its own drone images. Ultralytics YOLO is AGPL-3.0.
