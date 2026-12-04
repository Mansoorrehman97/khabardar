/* Khabardar AI: river forecasts (LSTM + TCN), the Swat 2D flood scenario library with exposure, and the U-Net
   satellite flood map. Reads the files written by the Python models in ml/ (web/data/model/). Every file is optional:
   if one is missing the panel says so and the rest of the control room works as before. */
const AI = (() => {
  const st = { fc: null, skill: null, swat: null, unet: null, gauge: "swat_mingora", scen: null };
  const $ = (id) => document.getElementById(id);
  const fmt = (n) => (n == null ? "–" : n >= 1e6 ? (n / 1e6).toFixed(1) + " million" : n >= 1000 ? Math.round(n).toLocaleString("en-US") : String(Math.round(n)));
  const LEVEL_TXT = { normal: "Normal", watch: "Watch", warning: "Warning", evacuate: "Evacuate" };
  async function getJSON(u) { try { const r = await fetch(u, { cache: "no-cache" }); return r.ok ? r.json() : null; } catch (e) { return null; } }

  /* Risk signal for a Khabardar place from the gauge forecast that covers it (same 0-100 scale as the other signals):
     below the 2-year flood -> under Watch; 2-year -> Watch (30); 5-year -> Warning (55); 10-year -> Evacuate (80). */
  function forPlace(id) {
    if (!st.fc) return null;
    for (const [gid, g] of Object.entries(st.fc.gauges)) {
      if (!(g.places || []).includes(id)) continue;
      const t = g.thresholds, ens = g.ensemble || [];
      if (!ens.length) return null;
      const k = ens.indexOf(Math.max(...ens)), peak = ens[k];
      let s;
      if (peak < t.T2) s = 30 * peak / t.T2;
      else if (peak < t.T5) s = 30 + 25 * (peak - t.T2) / (t.T5 - t.T2);
      else if (peak < t.T10) s = 55 + 25 * (peak - t.T5) / (t.T10 - t.T5);
      else s = Math.min(100, 80 + 20 * (peak - t.T10) / Math.max(1, t.T25 - t.T10));
      const rp = peak >= t.T25 ? 25 : peak >= t.T10 ? 10 : peak >= t.T5 ? 5 : peak >= t.T2 ? 2 : 1;
      return { model_score: Math.round(s), model_peak: Math.round(peak), model_date: g.dates[k], model_rp: rp, model_gauge: gid };
    }
    return null;
  }

  function chart(g) {
    const W = 330, H = 130, P = { l: 38, r: 6, t: 8, b: 18 };
    const past = g.past_q || [], n = past.length, all = n + g.dates.length;
    const vals = [...past, ...g.lstm, ...g.tcn, ...g.ensemble, ...(g.glofas || []).filter((x) => x != null), g.thresholds.T2 * 0.6].filter((x) => x != null);
    const ymax = Math.max(...vals) * 1.12 || 1;
    const X = (i) => P.l + (W - P.l - P.r) * i / (all - 1), Y = (v) => P.t + (H - P.t - P.b) * (1 - v / ymax);
    const path = (arr, off) => arr.map((v, i) => (v == null ? "" : `${i && arr[i - 1] != null ? "L" : "M"}${X(i + off).toFixed(1)},${Y(v).toFixed(1)}`)).join("");
    const lastPast = past[n - 1];
    const link = (arr) => (lastPast != null ? [lastPast, ...arr] : arr);
    const thr = [["T2", "#f5c542", "2-yr"], ["T5", "#f28c28", "5-yr"], ["T10", "#e5383b", "10-yr"]].filter(([k]) => g.thresholds[k] < ymax)
      .map(([k, c, lab]) => `<line x1="${P.l}" x2="${W - P.r}" y1="${Y(g.thresholds[k])}" y2="${Y(g.thresholds[k])}" stroke="${c}" stroke-dasharray="4 3" stroke-width="1"/><text x="${W - P.r - 2}" y="${Y(g.thresholds[k]) - 2}" fill="${c}" font-size="9" text-anchor="end">${lab}</text>`).join("");
    const ticks = [0, ymax / 2, ymax].map((v) => `<text x="${P.l - 4}" y="${Y(v) + 3}" fill="#9fb1c6" font-size="9" text-anchor="end">${fmt(v)}</text>`).join("");
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="River flow forecast for ${g.name}">
      <rect x="${X(n - 1)}" y="${P.t}" width="${X(all - 1) - X(n - 1)}" height="${H - P.t - P.b}" fill="#13305e" opacity=".45"/>
      ${thr}${ticks}
      <path d="${path(past, 0)}" fill="none" stroke="#c9d6e5" stroke-width="1.6"/>
      <path d="${path(link(g.glofas || []), n - 1)}" fill="none" stroke="#2bb673" stroke-width="1.4" stroke-dasharray="2 3"/>
      <path d="${path(link(g.lstm), n - 1)}" fill="none" stroke="#7fb2ff" stroke-width="2"/>
      <path d="${path(link(g.tcn), n - 1)}" fill="none" stroke="#f0592a" stroke-width="1.6"/>
      <path d="${path(link(g.ensemble), n - 1)}" fill="none" stroke="#ffffff" stroke-width="2.6"/>
      <text x="${X(n - 1) + 3}" y="${P.t + 10}" fill="#cfe1ff" font-size="9">next 7 days</text>
      <text x="${P.l}" y="${H - 4}" fill="#9fb1c6" font-size="9">${g.past_dates[0] || ""}</text>
      <text x="${W - P.r}" y="${H - 4}" fill="#9fb1c6" font-size="9" text-anchor="end">${g.dates[g.dates.length - 1]}</text>
    </svg>
    <div class="ai-legend"><span style="color:#c9d6e5">━ past</span><span style="color:#ffffff">━ AI forecast</span><span style="color:#7fb2ff">━ LSTM</span><span style="color:#f0592a">━ TCN</span><span style="color:#2bb673">┅ GloFAS</span><span class="muted">m³/s</span></div>`;
  }

  function renderGauge() {
    const box = $("aiChart");
    if (!st.fc) { box.innerHTML = '<span class="muted small">River forecast not available yet (run ml/src/forecast.py).</span>'; return; }
    const g = st.fc.gauges[st.gauge];
    $("aiGauges").innerHTML = Object.entries(st.fc.gauges).map(([gid, x]) =>
      `<button class="mini${gid === st.gauge ? " go" : ""}" data-g="${gid}" title="${x.name}"><span class="lvl ${x.level}" style="padding:0 5px">${x.level === "normal" ? "" : "!"}</span> ${x.name.replace(/ (at|near) /, " · ")}</button>`).join("");
    box.innerHTML = chart(g);
    const peak = Math.max(...g.ensemble), k = g.ensemble.indexOf(peak);
    const sk = g.skill_NSE_lead3 || {};
    $("aiGaugeInfo").innerHTML = `<b>${g.name}</b>: AI forecast (LSTM + TCN average, error-corrected) peaks at <b>${fmt(peak)} m³/s</b> on ${g.dates[k]} · ` +
      `<span class="lvl ${g.level}">${LEVEL_TXT[g.level]}</span> ${g.return_period > 1 ? `· about a ${g.return_period}-year flood` : "· below the 2-year flood level"}` +
      `<div class="muted small">Flood levels: 2-yr ${fmt(g.thresholds.T2)}, 5-yr ${fmt(g.thresholds.T5)}, 10-yr ${fmt(g.thresholds.T10)} m³/s · ` +
      `test skill (2021–26, 3 days ahead, NSE, 1 = perfect): LSTM ${sk.lstm ?? "–"}, TCN ${sk.tcn ?? "–"}, AI forecast ${sk.ensemble_corrected ?? "–"}, “no change” ${sk.persistence ?? "–"}</div>`;
  }

  function overlays() {
    const dl = S.layers.ai_depth, al = S.layers.ai_arrival;
    dl.clearLayers(); al.clearLayers();
    if (!st.swat) return;
    const s = st.swat.scenarios.find((x) => x.scenario === st.scen) || st.swat.scenarios[0];
    L.imageOverlay("data/model/swat/" + s.depth_png, s.bounds, { opacity: 0.8, interactive: false, zIndex: 420 }).addTo(dl);
    L.imageOverlay("data/model/swat/" + s.arrival_png, s.bounds, { opacity: 0.75, interactive: false, zIndex: 420 }).addTo(al);
    for (const v of s.villages.slice(0, 120)) {
      L.circleMarker([v.lat, v.lon], { radius: 4, color: "#0b1726", weight: 1, fillColor: v.depth_m > 1.5 ? "#3c1482" : v.depth_m > 0.5 ? "#2d78dc" : "#9ccaf5", fillOpacity: 1 })
        .bindTooltip(`${v.name} (${v.kind}): water up to ${v.depth_m} m · arrives ${v.arrival_h == null ? "–" : "≈ " + v.arrival_h + " h"} · lasts ≈ ${v.duration_h} h · ${v.buildings_flooded} of ${v.buildings_total} buildings`)
        .addTo(dl);
    }
  }

  function renderSwat() {
    const box = $("aiImpact");
    if (!st.swat) { box.innerHTML = '<span class="muted">Flood scenario library not available yet (run ml/src/flood2d.py and exposure.py).</span>'; return; }
    const sel = $("aiScenario");
    if (!sel.options.length) {
      sel.innerHTML = st.swat.scenarios.map((s) => `<option value="${s.scenario}">${s.scenario} flood · peak ${fmt(s.peak_m3s)} m³/s</option>`).join("");
      const g = st.fc && st.fc.gauges.swat_mingora;
      st.scen = (g && g.scenario) || st.swat.scenarios[2]?.scenario || st.swat.scenarios[0].scenario;
      sel.value = st.scen;
    }
    const s = st.swat.scenarios.find((x) => x.scenario === st.scen);
    const g = st.fc && st.fc.gauges.swat_mingora;
    const auto = g && g.scenario ? `The AI forecast points to the <b>${g.scenario}</b> scenario${g.rises_above_2yr_on ? `, river above the 2-year level from <b>${g.rises_above_2yr_on}</b>` : ""}.` :
      "The AI forecast for the Swat is below the 2-year flood level; choose a scenario to plan ahead.";
    box.innerHTML = `${auto}<br>
      Flooded area <b>${s.flooded_km2} km²</b> · people living there <b>${fmt(s.people)}</b> · buildings <b>${fmt(s.buildings.total)}</b>
      (${fmt(s.buildings["0.15-0.5m"])} shallow, ${fmt(s.buildings["0.5-1.5m"])} 0.5–1.5 m, ${fmt(s.buildings["over 1.5m"])} deeper) ·
      roads <b>${s.roads_km} km</b> · bridges <b>${s.bridge_count}</b> · farmland <b>${fmt(s.cropland_ha)} ha</b> ·
      spreads up to <b>${fmt(s.max_distance_m)} m</b> from the river (90% within ${fmt(s.typical_distance_m)} m), up to ${s.max_spread_m} m above it
      ${s.people_upper_worldpop ? `<div class="muted small">People = flooded buildings × ${st.swat.people_per_building} people per building; WorldPop places up to ${fmt(s.people_upper_worldpop)} people in the flooded cells (upper bound).</div>` : ""}
      <div class="muted small">${st.swat.model}. Arrival = ${st.swat.arrival_clock}. Estimates for planning; the PDMA must confirm.</div>`;
    $("aiVillages").innerHTML = `<thead><tr><th>Village</th><th>Depth</th><th>Arrives</th><th>Lasts</th><th>Buildings</th></tr></thead><tbody>` +
      s.villages.slice(0, 40).map((v) => `<tr data-lat="${v.lat}" data-lon="${v.lon}"><td><b>${v.name}</b><div class="sub">${v.kind}</div></td><td>${v.depth_m} m</td>` +
        `<td>${v.arrival_h == null ? "–" : "≈ " + v.arrival_h + " h"}</td><td>≈ ${v.duration_h} h</td><td>${v.buildings_flooded}/${v.buildings_total}</td></tr>`).join("") +
      `</tbody>`;
    overlays();
  }

  function renderUnet() {
    const box = $("aiUnet"), lay = S.layers.ai_unet;
    lay.clearLayers();
    if (!st.unet) { box.innerHTML = "U-Net satellite flood map: not available yet (run ml/src/unet.py infer)."; return; }
    for (const m of st.unet.maps) L.imageOverlay("data/model/unet/" + m.png, m.bounds, { opacity: 0.85, interactive: false, zIndex: 430 }).addTo(lay);
    const t = st.unet.test || {};
    box.innerHTML = `U-Net flood map (Sentinel-1 radar): ${st.unet.maps.map((m) => `${m.area} ${m.date}`).join(", ")} · test IoU ${t.iou ?? "–"}, F1 ${t.f1 ?? "–"} (Sen1Floods11 hand-labelled test chips). Map layer: “U-Net flood map”.`;
  }

  async function init() {
    [st.fc, st.skill, st.swat, st.unet] = await Promise.all([getJSON("data/model/river_forecast.json"), getJSON("data/model/river_skill.json"),
      getJSON("data/model/swat/impacts.json"), getJSON("data/model/unet/flood_maps.json")]);
    $("aiIssued").textContent = st.fc ? `issued ${st.fc.issued}` : "";
    renderGauge(); renderSwat(); renderUnet();
    $("aiGauges").addEventListener("click", (e) => { const b = e.target.closest("button[data-g]"); if (b) { st.gauge = b.dataset.g; renderGauge(); } });
    $("aiScenario").addEventListener("change", (e) => { st.scen = e.target.value; renderSwat(); });
    $("aiVillages").addEventListener("click", (e) => { const tr = e.target.closest("tr[data-lat]"); if (!tr) return;
      const cb = document.querySelector('#layersBody input[data-layer="ai_depth"]'); if (cb && !cb.checked) { cb.checked = true; applyLayers(); }
      map.flyTo([+tr.dataset.lat, +tr.dataset.lon], 14, { duration: 0.7 }); });
    if (st.fc && typeof recompute === "function") { addLog("AI river forecast loaded (LSTM + TCN, issued " + st.fc.issued + ") — added to each place's risk as the “AI river forecast” signal"); recompute(); }
  }
  return { init, forPlace, state: st };
})();
AI.init();
