/* Khabardar AI models page: shows each model on its own, from the files the Python models write (data/model/). */
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (n) => (n == null || isNaN(n) ? "–" : Math.abs(n) >= 1000 ? Math.round(n).toLocaleString("en-US") : Math.abs(n) >= 100 ? String(Math.round(n)) : String(Math.round(n * 10) / 10));
  const get = async (u) => { try { const r = await fetch(u, { cache: "no-cache" }); return r.ok ? r.json() : null; } catch (e) { return null; } };
  const S = { gauge: "swat_mingora", rain: 0, scen: "25-year", t: 48, playing: null };
  const RAIN = [0, 30, 60, 120, 200];
  const LEVEL = { normal: "Normal", watch: "Watch", warning: "Warning", evacuate: "Evacuate" };
  const title = (id) => id.replace(/(^|_)(\w)/g, (m, a, b) => (a ? " " : "") + b.toUpperCase());

  // ------------------------------------------------------------------ 1. river forecast
  function series(g) {
    const w = g.whatif, k = RAIN.indexOf(RAIN[S.rain]);
    if (w && k > 0) return { lstm: w.lstm[k], tcn: w.tcn[k], ai: w.ensemble[k] };
    return { lstm: g.lstm, tcn: g.tcn, ai: g.ensemble };
  }
  function chart(g) {
    const W = 640, H = 270, P = { l: 52, r: 10, t: 12, b: 26 };
    const s = series(g), past = g.past_q || [], n = past.length, all = n + g.dates.length;
    const rl = !S.rain && g.real ? g.real : null;          // real measured flow (IRSA) and the AI forecast of it
    const vals = [...past, ...s.lstm, ...s.tcn, ...s.ai, ...(g.glofas || []).filter((x) => x != null), g.thresholds.T2 * 0.5,
      ...(rl ? [...rl.past_q, ...rl.forecast] : [])].filter((x) => x != null);
    const ymax = Math.max(...vals) * 1.15;
    const X = (i) => P.l + (W - P.l - P.r) * i / (all - 1), Y = (v) => P.t + (H - P.t - P.b) * (1 - v / ymax);
    const path = (arr, off) => arr.map((v, i) => (v == null ? "" : `${i && arr[i - 1] != null ? "L" : "M"}${X(i + off).toFixed(1)},${Y(v).toFixed(1)}`)).join("");
    const last = past[n - 1], link = (a) => (last != null ? [last, ...a] : a);
    const thr = [["T2", "#f5c542", "2-year flood"], ["T5", "#f28c28", "5-year"], ["T10", "#e5383b", "10-year"]].filter(([k]) => g.thresholds[k] < ymax)
      .map(([k, c, lab]) => `<line x1="${P.l}" x2="${W - P.r}" y1="${Y(g.thresholds[k])}" y2="${Y(g.thresholds[k])}" stroke="${c}" stroke-dasharray="5 4"/><text x="${W - P.r - 4}" y="${Y(g.thresholds[k]) - 4}" fill="${c}" font-size="11" text-anchor="end">${lab}</text>`).join("");
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => `<line x1="${P.l}" x2="${W - P.r}" y1="${Y(ymax * f)}" y2="${Y(ymax * f)}" stroke="#1d3554"/><text x="${P.l - 6}" y="${Y(ymax * f) + 4}" fill="#9fb1c6" font-size="11" text-anchor="end">${fmt(ymax * f)}</text>`).join("");
    const days = g.dates.map((d, i) => `<text x="${X(n - 1 + i + 1)}" y="${H - 8}" fill="#9fb1c6" font-size="10" text-anchor="middle">${d.slice(8)}</text>`).join("");
    $("fcChart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="River flow forecast for ${esc(g.name)}">
      <rect x="${X(n - 1)}" y="${P.t}" width="${X(all - 1) - X(n - 1)}" height="${H - P.t - P.b}" fill="#13305e" opacity=".5"/>
      ${ticks}${thr}
      <text x="${X(n - 1) + 6}" y="${P.t + 14}" fill="#cfe1ff" font-size="12">next 7 days${S.rain ? ` · +${RAIN[S.rain]} mm rain` : ""}</text>
      <text x="${P.l}" y="${H - 8}" fill="#9fb1c6" font-size="10">${g.past_dates[0]}</text>${days}
      <path d="${path(past, 0)}" fill="none" stroke="#c9d6e5" stroke-width="2"/>
      ${S.rain ? "" : `<path d="${path(link(g.glofas || []), n - 1)}" fill="none" stroke="#2bb673" stroke-width="1.8" stroke-dasharray="3 4"/>`}
      <path d="${path(link(s.lstm), n - 1)}" fill="none" stroke="#7fb2ff" stroke-width="2"/>
      <path d="${path(link(s.tcn), n - 1)}" fill="none" stroke="#f0592a" stroke-width="2"/>
      <path d="${path(link(s.ai), n - 1)}" fill="none" stroke="#fff" stroke-width="3"/>
      ${rl ? `<path d="${path([rl.past_q[rl.past_q.length - 1], ...rl.forecast], n - 1)}" fill="none" stroke="#ff7b9c" stroke-width="2.4" stroke-dasharray="7 3"/>
        ${rl.past_q.map((v, i) => (v == null ? "" : `<circle cx="${X(i).toFixed(1)}" cy="${Y(v).toFixed(1)}" r="3.6" fill="#ff7b9c" stroke="#0b1726"/>`)).join("")}` : ""}
      <text x="14" y="${P.t + (H - P.t - P.b) / 2}" fill="#9fb1c6" font-size="11" transform="rotate(-90 14 ${P.t + (H - P.t - P.b) / 2})" text-anchor="middle">river flow (m³/s)</text>
    </svg>
    <div class="legend-line"><span style="color:#c9d6e5">━ past 30 days</span><span style="color:#fff">━ AI forecast</span><span style="color:#7fb2ff">━ LSTM</span><span style="color:#f0592a">━ TCN</span>${S.rain ? "" : '<span style="color:#2bb673">┅ GloFAS forecast</span>'}${rl ? `<span style="color:#ff7b9c">● ${esc(rl.station)} measured &nbsp;╍ AI forecast of the real flow</span>` : ""}</div>`;
    const peak = Math.max(...s.ai), k = s.ai.indexOf(peak), t = g.thresholds;
    const lvl = peak >= t.T10 ? "evacuate" : peak >= t.T5 ? "warning" : peak >= t.T2 ? "watch" : "normal";
    const rp = peak >= t.T25 ? 25 : peak >= t.T10 ? 10 : peak >= t.T5 ? 5 : peak >= t.T2 ? 2 : 0;
    $("fcKpi").innerHTML = `<b>${esc(g.name)}</b> (${esc(g.river)} river)<br>
      AI forecast peak: <b>${fmt(peak)} m³/s</b> on ${g.dates[k]} · <span class="lvl ${lvl}">${LEVEL[lvl]}</span>
      ${rp ? `· about a ${rp}-year flood` : `· below the 2-year flood level (${fmt(t.T2)} m³/s)`}<br>
      <span class="muted small">Today's flow ${fmt(past[n - 1])} m³/s (GloFAS) · flood levels: 2-year ${fmt(t.T2)}, 5-year ${fmt(t.T5)}, 10-year ${fmt(t.T10)} m³/s</span>
      ${g.real ? `<br><span class="small" style="color:#ffb3c4">Real measured flow, ${esc(g.real.station)}: ${g.real.latest ? `<b>${fmt(g.real.latest.q)} m³/s</b> on ${g.real.latest.date}` : "no report for today or yesterday"} · AI forecast of the real flow in 7 days: <b>${fmt(g.real.forecast[6])} m³/s</b></span>` : ""}`;
    $("fcTable").innerHTML = `<tr><th>Day</th><th>LSTM</th><th>TCN</th><th>AI forecast</th>${S.rain ? "" : "<th>GloFAS</th>"}${rl ? '<th style="color:#ffb3c4">Real flow (AI)</th>' : ""}</tr>` +
      g.dates.map((d, i) => `<tr><td>${d}</td><td>${fmt(s.lstm[i])}</td><td>${fmt(s.tcn[i])}</td><td><b>${fmt(s.ai[i])}</b></td>${S.rain ? "" : `<td>${fmt(g.glofas[i])}</td>`}${rl ? `<td>${fmt(rl.forecast[i])}</td>` : ""}</tr>`).join("");
    $("rainVal").textContent = `${RAIN[S.rain]} mm`;
    $("whatifNote").textContent = S.rain ? `Both models were run again with ${RAIN[S.rain]} mm of extra rain spread over the next 3 days across the catchment. GloFAS is hidden because it was not re-run.`
      : "Runs the real models with extra rain added to their input. Move the slider to see how each model reacts.";
  }
  function skill(m, gid) {
    const sk = m.gauges[gid].skill, models = [["lstm", "LSTM"], ["tcn", "TCN"], ["ensemble_corrected", "AI forecast"], ["persistence", "No change"]].filter(([k]) => sk[k]);
    let h = `<tr><th>Days ahead</th>${models.map(([, l]) => `<th>${l}</th>`).join("")}</tr>`;
    for (let L = 0; L < 7; L++) {
      const v = models.map(([k]) => sk[k][L].NSE), best = Math.max(...v);
      h += `<tr><td>${L + 1}</td>${v.map((x) => `<td class="${x === best ? "best" : ""}">${x}</td>`).join("")}</tr>`;
    }
    const c = models.map(([k]) => sk[k][2].CSI ?? "–");
    h += `<tr><td>Flood detection (CSI, 3 days)</td>${c.map((x) => `<td>${x}</td>`).join("")}</tr>`;
    $("skillTable").innerHTML = `<caption class="muted small" style="text-align:left">${esc(m.gauges[gid].name)}: NSE by days ahead (best in green)</caption>` + h;
    const sm = m.summary_mean_NSE;
    $("allSkill").innerHTML = `<caption class="muted small" style="text-align:left">All 6 gauges: average NSE</caption><tr><th>Model</th><th>1 day</th><th>3 days</th><th>7 days</th></tr>` +
      [["lstm", "LSTM"], ["tcn", "TCN"], ["ensemble_corrected", "AI forecast"], ["persistence", "No change"], ["climatology", "Calendar average"]].filter(([k]) => sm[k])
        .map(([k, l]) => `<tr><td>${l}</td><td>${sm[k].lead1}</td><td>${sm[k].lead3}</td><td>${sm[k].lead7}</td></tr>`).join("") +
      `<tr><td colspan="4" class="muted small">Gauge by gauge (3 days ahead, NSE): ${Object.entries(m.gauges).map(([g, v]) => `${esc(v.name)} ${v.skill.ensemble_corrected ? v.skill.ensemble_corrected[2].NSE : v.skill.ensemble[2].NSE}`).join(" · ")}</td></tr>`;
  }

  // ------------------------------------------------------------------ 2. flood model
  let fmap, overlay, villLayer, src = null, srcW = 0, srcH = 0;
  const PAL = [[0.5, [190, 225, 255]], [1, [110, 175, 245]], [2, [45, 120, 220]], [4, [20, 70, 175]], [99, [60, 20, 130]]];
  function colour(d) { for (const [lim, c] of PAL) if (d < lim) return c; return PAL[PAL.length - 1][1]; }
  function loadAnim(anim, name) {
    const meta = anim.scenarios.find((x) => x.scenario === name);
    return new Promise((res) => {
      const img = new Image();
      img.onload = () => {
        const c = document.createElement("canvas"); c.width = srcW = img.width; c.height = srcH = img.height;
        const g = c.getContext("2d", { willReadFrequently: true }); g.drawImage(img, 0, 0);
        src = g.getImageData(0, 0, srcW, srcH).data; res(meta);
      };
      img.src = "data/model/swat/" + meta.png;
    });
  }
  const out = document.createElement("canvas");
  function drawFrame() {
    if (!src) return;
    out.width = srcW; out.height = srcH;
    const g = out.getContext("2d"), im = g.createImageData(srcW, srcH), d = im.data, lim = S.t * 4;
    for (let i = 0; i < d.length; i += 4) {
      if (src[i + 3] === 255 && src[i] <= lim) {
        const c = colour(src[i + 1] / 40);
        d[i] = c[0]; d[i + 1] = c[1]; d[i + 2] = c[2]; d[i + 3] = 235;
      }
    }
    g.putImageData(im, 0, 0);
    overlay.setUrl(out.toDataURL());
    $("tlabel").textContent = `${S.t} h`;
  }
  async function showScenario(impacts, anim) {
    const s = impacts.scenarios.find((x) => x.scenario === S.scen);
    document.querySelectorAll("#scenBtns button").forEach((b) => b.classList.toggle("on", b.dataset.s === S.scen));
    const meta = await loadAnim(anim, S.scen);
    const maxT = Math.ceil(Math.max(6, meta.max_arrival_h));
    $("tslider").max = maxT; S.t = maxT; $("tslider").value = maxT;
    drawFrame();
    villLayer.clearLayers();
    for (const v of s.villages) {
      const c = colour(v.depth_m);
      L.circleMarker([v.lat, v.lon], { radius: 6, color: "#0b1726", weight: 1.5, fillColor: `rgb(${c})`, fillOpacity: 1 })
        .bindTooltip(`<b>${esc(v.name)}</b> (${esc(v.kind)})<br>water up to ${v.depth_m} m · arrives ${v.arrival_h == null ? "–" : "≈ " + v.arrival_h + " h"} · lasts ≈ ${v.duration_h} h<br>${v.buildings_flooded} of ${v.buildings_total} buildings flooded`).addTo(villLayer);
    }
    $("floodKpis").innerHTML = [
      [s.flooded_km2 + " km²", "land flooded"], [fmt(s.buildings.total), "buildings flooded"], [fmt(s.people), "people (estimate)"],
      [s.roads_km + " km", "roads under water"], [s.bridge_count, "bridges affected"], [fmt(s.cropland_ha) + " ha", "farmland flooded"],
      [s.villages.length, "villages / towns"], [fmt(s.max_distance_m) + " m", "farthest from river"], [fmt(s.typical_distance_m) + " m", "90% of flooding within"]]
      .map(([v, l]) => `<div><b>${v}</b><span>${l}</span></div>`).join("");
    $("villTable").innerHTML = `<tr><th>Place</th><th>Depth</th><th>Arrives</th><th>Lasts</th><th>Buildings</th></tr>` +
      s.villages.map((v) => `<tr><td><b>${esc(v.name)}</b> <span class="muted small">${esc(v.kind)}</span></td><td>${v.depth_m} m</td><td>${v.arrival_h == null ? "–" : "≈ " + v.arrival_h + " h"}</td><td>≈ ${v.duration_h} h</td><td>${v.buildings_flooded} / ${v.buildings_total}</td></tr>`).join("");
    $("bridges").textContent = s.bridges.length ? s.bridges.join(" · ") : "none";
  }
  function rating(impacts) {
    const r = impacts.rating_curve, pts = r.q_m3s.map((q, i) => [q, r.level_m[i]]).filter((p) => p[0] != null);
    const W = 420, H = 190, P = { l: 48, r: 8, t: 10, b: 28 };
    const qx = Math.max(...pts.map((p) => p[0])), lmin = Math.min(...pts.map((p) => p[1])), lmax = Math.max(...pts.map((p) => p[1]));
    const X = (q) => P.l + (W - P.l - P.r) * q / qx, Y = (l) => P.t + (H - P.t - P.b) * (1 - (l - lmin) / (lmax - lmin || 1));
    $("ratingChart").innerHTML = `<svg viewBox="0 0 ${W} ${H}">
      ${[0, 0.5, 1].map((f) => `<text x="${P.l - 5}" y="${Y(lmin + f * (lmax - lmin)) + 4}" fill="#9fb1c6" font-size="10" text-anchor="end">+${fmt((lmax - lmin) * f)} m</text>`).join("")}
      ${[0, 0.5, 1].map((f) => `<text x="${X(qx * f)}" y="${H - 8}" fill="#9fb1c6" font-size="10" text-anchor="middle">${fmt(qx * f)}</text>`).join("")}
      ${pts.map((p) => `<circle cx="${X(p[0]).toFixed(1)}" cy="${Y(p[1]).toFixed(1)}" r="2" fill="#7fb2ff"/>`).join("")}
      <text x="${W / 2}" y="${H - 0}" fill="#9fb1c6" font-size="10" text-anchor="middle">river flow entering the valley (m³/s)</text></svg>
      <div class="muted small">Water level above low flow, from the 2D model during the 2010-type flood (rising and falling). This is how the AI's flow forecast can be turned into a water level.</div>`;
  }

  // ------------------------------------------------------------------ 2b. HAND flood maps for the big rivers
  function handMaps(hd) {
    const H = { area: Object.keys(hd.areas)[0], scen: null };
    $("sec-hand").hidden = false;          // show first: Leaflet needs the map's real size
    const map = L.map("handMap", { scrollWheelZoom: false });
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap contributors" }).addTo(map);
    let depth = null, radar = null; const vl = L.layerGroup().addTo(map);
    const pct = (x) => (x == null ? "–" : Math.round(x * 100) + "%");
    const showScen = () => {
      const a = hd.areas[H.area], s = a.scenarios.find((x) => x.scenario === H.scen) || a.scenarios[0]; H.scen = s.scenario;
      document.querySelectorAll("#handScen button").forEach((b) => b.classList.toggle("on", b.dataset.s === H.scen));
      if (depth) map.removeLayer(depth);
      depth = L.imageOverlay("data/model/hand/" + s.png, s.bounds, { opacity: 0.95, interactive: false }).addTo(map);
      if (radar) radar.bringToFront();
      vl.clearLayers();
      for (const v of s.villages) {
        const c = colour(v.depth_m);
        L.circleMarker([v.lat, v.lon], { radius: 6, color: "#0b1726", weight: 1.5, fillColor: `rgb(${c})`, fillOpacity: 1 })
          .bindTooltip(`<b>${esc(v.name)}</b> (${esc(v.kind)})<br>water up to ${v.depth_m} m<br>${v.buildings_flooded} of ${v.buildings_total} buildings flooded`).addTo(vl);
      }
      $("handKpis").innerHTML = [[fmt(s.flow_m3s) + " m³/s", "river flow"], ["+" + s.level_m + " m", "water level above normal"], [s.flooded_km2 + " km²", "land flooded"],
        [fmt(s.buildings), "buildings flooded"], [fmt(s.people), "people (estimate)"], [s.roads_km + " km", "main roads under water"],
        [s.bridge_count, "bridges affected"], [fmt(s.cropland_ha) + " ha", "farmland flooded"], [s.village_count, "villages / towns"]]
        .map(([v, l]) => `<div><b>${v}</b><span>${l}</span></div>`).join("");
      $("handVill").innerHTML = `<tr><th>Place</th><th>Depth</th><th>Buildings</th></tr>` + (s.villages.length
        ? s.villages.map((v) => `<tr><td><b>${esc(v.name)}</b> <span class="muted small">${esc(v.kind)}</span></td><td>${v.depth_m} m</td><td>${v.buildings_flooded} / ${v.buildings_total}</td></tr>`).join("")
        : `<tr><td colspan="3" class="muted">none</td></tr>`);
      $("handBridges").textContent = s.bridge_count ? (s.bridges.join(" · ") || "") + (s.bridges_unnamed ? `${s.bridges.length ? " · plus " : ""}${s.bridges_unnamed} unnamed` : "") + ` (${s.bridge_count} OSM bridge sections; a dual carriageway counts twice)` : "none";
    };
    const showArea = () => {
      const a = hd.areas[H.area];
      document.querySelectorAll("#handAreas button").forEach((b) => b.classList.toggle("on", b.dataset.a === H.area));
      if (radar) { map.removeLayer(radar); radar = null; }
      $("handRadarBox").hidden = !a.radar; $("handRadar").checked = false;
      $("handScen").innerHTML = a.scenarios.map((s) => `<button data-s="${esc(s.scenario)}">${esc(s.scenario)} · ${fmt(s.flow_m3s)} m³/s</button>`).join("");
      if (!a.scenarios.some((s) => s.scenario === H.scen)) H.scen = a.scenarios[Math.min(2, a.scenarios.length - 1)].scenario;
      map.fitBounds(a.scenarios[0].bounds);
      showScen();
      $("handTable").innerHTML = `<tr><th>${esc(a.title)}</th><th>Flow</th><th>Level</th><th>Flooded</th><th>Buildings</th><th>People (est.)</th><th>Main roads</th><th>Bridges</th><th>Farmland</th><th>Villages</th></tr>` +
        a.scenarios.map((s) => `<tr><td><b>${esc(s.scenario)}</b></td><td>${fmt(s.flow_m3s)} m³/s</td><td>+${s.level_m} m</td><td>${s.flooded_km2} km²</td><td>${fmt(s.buildings)}</td><td>${fmt(s.people)}</td><td>${s.roads_km} km</td><td>${s.bridge_count}</td><td>${fmt(s.cropland_ha)} ha</td><td>${s.village_count}</td></tr>`).join("");
      $("handNote").textContent = `Flows are on the GloFAS scale, the same scale as the app's forecast for ${a.gauge_name}; 2- to 25-year floods from the 1996–2026 GloFAS record (Gumbel fit). Roughness factor ${a.factor} (${a.factor_source}). ${a.caveat ? a.caveat + " " : ""} Reach about ${a.reach_km} km long, river slope ${(a.slope * 1000).toFixed(2)} m per km. People = ${a.people_method === "WorldPop 2020 in the flooded cells" ? "WorldPop 2020 estimate in the flooded cells" : `flooded buildings × ${a.people_per_building} people per building (WorldPop 2020 ÷ Microsoft buildings in the area)`}. ${a.buildings_note ? a.buildings_note + ". " : ""}${hd.method}.`;
    };
    $("handAreas").innerHTML = Object.entries(hd.areas).map(([k, a]) => `<button data-a="${k}">${esc(a.title.split(":")[0])}</button>`).join("");
    $("handAreas").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { H.area = b.dataset.a; showArea(); } });
    $("handScen").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { H.scen = b.dataset.s; showScen(); } });
    $("handRadar").addEventListener("change", (e) => {
      const a = hd.areas[H.area];
      if (radar) { map.removeLayer(radar); radar = null; }
      if (e.target.checked && a.radar) {
        radar = L.imageOverlay("data/model/hand/" + a.radar.png, a.radar.bounds, { opacity: 0.75, interactive: false }).addTo(map);
        const rs = a.scenarios.find((s) => /radar date/.test(s.scenario)); if (rs) { H.scen = rs.scenario; showScen(); }
      }
    });
    const cal = Object.entries(hd.areas).filter(([, a]) => a.radar);
    $("handCal").innerHTML = cal.length ? `<tr><th>River · radar image</th><th>Flow that day</th><th>Radar flood on land</th><th>HAND map, tuned</th><th>Flat height, best case</th><th>Check: another day</th></tr>` +
      cal.map(([k, a]) => { const r = a.radar, ck = r.check;
        const tuned = r.used ? `<td class="best">${pct(r.csi)}</td>` : `<td>${pct(r.csi)} <span class="muted small">not used: the water had drained</span></td>`;
        const chk = ck ? `${pct(ck.csi)} <span class="muted small">(${esc(ck.dates.join(", "))}, ${fmt(ck.flow_m3s)} m³/s; flat height: ${pct(ck.csi_fixed_height_from_calibration)})</span>` : "–";
        return `<tr><td><b>${esc(a.title.split(":")[0])}</b> <span class="muted small">${esc(r.dates.join(", "))}</span></td><td>${fmt(r.flow_m3s)} m³/s</td><td>${fmt(r.radar_water_land_km2)} km²</td>${tuned}<td>${pct(r.best_fixed_height_csi)} <span class="muted small">(below ${r.best_fixed_height_m} m)</span></td><td>${chk}</td></tr>`; }).join("") +
      `<tr><td colspan="6" class="muted small">Score = critical success index on land: area flooded in both ÷ area flooded in either (the river itself is left out; 100% = perfect, 30–60% is usual for this kind of map). Radar water: ${esc(hd.radar_water || "")}; radar misses water under trees and in towns, and sees some wet fields as water. "Flat height" floods everything below one height above the river, picked with hindsight on the same image, as a yardstick. "Check" scores the tuned map on a radar image of another day, at that day's flow, which it was not tuned on.</td></tr>` : "";
    const nm = Object.values(hd.not_mapped || {});
    if (nm.length) $("handCal").innerHTML += `<tr><td colspan="6" class="muted small">${nm.map((x) => `<b>Not mapped: ${esc(x.title)}.</b> ${esc(x.why_not)}.`).join(" ")}</td></tr>`;
    map.invalidateSize();
    showArea();
  }

  // ------------------------------------------------------------------ 1b. checked against real flows (IRSA)
  const STN = { tarbela_inflow: "Indus: Tarbela inflow", kabul_nowshera: "Kabul at Nowshera", mangla_inflow: "Jhelum: Mangla inflow", marala: "Chenab at Marala" };
  const RM = [["AI forecast (trained on GloFAS)", "AI trained on GloFAS only"], ["Fine-tuned on real flows", "AI fine-tuned on IRSA"],
    ["Fine-tuned change applied to today's real flow", "AI fine-tuned + today's IRSA flow (used in the app)"], ["No change (today's real flow)", "No change (today's IRSA flow)"]];
  function realCheck(rc) {
    const n = Object.values(rc.days)[0];
    $("realLead").innerHTML = `IRSA (Indus River System Authority) publishes the <b>real measured flow</b> at the rim stations once a day but keeps only about 8 days online. We collected <b>${n} daily reports</b> (${rc.first} to ${rc.last}) from copies saved by the Internet Archive and from IRSA's site; each one is kept only if its four stations add up to the total printed on the report. The daily update now saves every new report, so the real record grows each day. The models were fine-tuned on real flows up to 2023, stopped using 2024, and tested on 2025–2026 only.`;
    $("realSame").innerHTML = `<tr><th rowspan="2">Station</th><th rowspan="2">Days</th><th rowspan="2">GloFAS vs real (average)</th><th colspan="2">Typical error, 2025–2026</th></tr><tr><th>GloFAS</th><th>converted*</th></tr>` +
      Object.entries(rc.same_day).map(([st, v]) => { const g = v.test_days_glofas.typical_error_pct, c = v.test_days_glofas_mapped.typical_error_pct;
        return `<tr><td>${esc(STN[st] || st)}</td><td>${v.all_days.n}</td><td>${v.all_days.bias_pct > 0 ? "+" : ""}${v.all_days.bias_pct}%</td><td class="${g <= c ? "best" : ""}">${g}%</td><td class="${c < g ? "best" : ""}">${c}%</td></tr>`; }).join("");
    const cols = [["lead1", "1 day"], ["lead3", "3 days"], ["lead7", "7 days"], ["lead3_flood_season", "Jun–Sep, 3 days"]];
    const best = {};
    cols.forEach(([c]) => { best[c] = Math.min(...RM.map(([k]) => (rc.forecast_summary[c][k] || {}).mean_typical_error_pct ?? 1e9)); });
    $("realFc").innerHTML = `<tr><th>Typical error · NSE</th>${cols.map(([, l]) => `<th>${l}</th>`).join("")}</tr>` +
      RM.map(([k, lab]) => `<tr><td>${esc(lab)}</td>${cols.map(([c]) => { const v = rc.forecast_summary[c][k] || {};
        return `<td class="${v.mean_typical_error_pct === best[c] ? "best" : ""}">${v.mean_typical_error_pct ?? "–"}% · ${v.mean_NSE ?? "–"}</td>`; }).join("")}</tr>`).join("") +
      `<tr><td class="muted small">Test days (4 stations)</td>${cols.map(([c]) => `<td class="muted small">${rc.forecast_summary[c][RM[0][0]].days}</td>`).join("")}</tr>`;
    $("realNote").innerHTML = `GloFAS reads lower than the real flow at all four stations. *Converted with a simple fit learned on reports up to 2023, scored on 2025–2026. Typical error = median of |forecast − real| ÷ real (lowest in green); NSE: 1 = perfect. Forecasts are scored on the same test days for every method, days on which today's real flow was also known. The archive is patchy (about 40 days a year, fewer in the flood season), so these scores are indicative and will firm up as the daily record grows.`;
    $("sec-real").hidden = false;
  }

  // ------------------------------------------------------------------ init
  (async () => {
    const [fc, m, impacts, anim, unet, ex, yolo, rc] = await Promise.all([get("data/model/river_forecast.json"), get("data/model/river_metrics.json"),
      get("data/model/swat/impacts.json"), get("data/model/swat/anim.json"), get("data/model/unet/flood_maps.json"), get("data/model/unet/examples.json"), get("data/model/yolo/smoke.json"), get("data/model/irsa_check.json")]);
    if (rc) realCheck(rc);
    get("data/model/hand/impacts.json").then((hd) => { if (hd && Object.keys(hd.areas || {}).length) handMaps(hd); });
    $("issued").textContent = fc ? `forecast issued ${fc.issued}` : "forecast not available";

    if (fc && m) {
      $("gaugeTabs").innerHTML = Object.entries(fc.gauges).map(([gid, g]) => `<button data-g="${gid}">${esc(g.name)}</button>`).join("");
      const sel = () => { document.querySelectorAll("#gaugeTabs button").forEach((b) => b.classList.toggle("on", b.dataset.g === S.gauge)); chart(fc.gauges[S.gauge]); skill(m, S.gauge); };
      $("gaugeTabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { S.gauge = b.dataset.g; sel(); } });
      $("rain").addEventListener("input", (e) => { S.rain = +e.target.value; chart(fc.gauges[S.gauge]); });
      sel();
      $("placesTable").innerHTML = `<tr><th>Gauge</th><th>Places</th></tr>` + Object.values(fc.gauges).map((g) => `<tr><td>${esc(g.name)}</td><td>${g.places.map(title).join(", ")}</td></tr>`).join("");
    }
    document.querySelectorAll(".evt .seg button").forEach((b) => b.addEventListener("click", () => {
      document.querySelectorAll(".evt .seg button").forEach((x) => x.classList.toggle("on", x === b)); $("evtImg").src = `data/model/events_lead${b.dataset.l}.png`;
    }));
    $("reasonEn").textContent = "FLOOD WARNING · Mingora — AI river forecast (LSTM + TCN): 450 m³/s expected by Tue 8 Dec, about a 5-year flood";
    $("reasonUr").textContent = "سیلاب کا انتباہ · مینگورہ — اے آئی دریا کی پیشگوئی: Tue 8 Dec تک 450 مکعب میٹر فی سیکنڈ متوقع، تقریباً 5 سالہ سیلاب";

    if (impacts && anim) {
      fmap = L.map("floodMap", { scrollWheelZoom: false }).setView([34.735, 72.25], 12);   // Mingora - Barikot; zoom out for the whole valley
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap contributors" }).addTo(fmap);
      overlay = L.imageOverlay(out.toDataURL(), anim.bounds, { opacity: 1, interactive: false }).addTo(fmap);
      villLayer = L.layerGroup().addTo(fmap);
      $("scenBtns").innerHTML = impacts.scenarios.map((s) => `<button data-s="${esc(s.scenario)}">${esc(s.scenario)} · ${fmt(s.peak_m3s)} m³/s</button>`).join("");
      $("scenBtns").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; S.scen = b.dataset.s; stop(); showScenario(impacts, anim); });
      $("tslider").addEventListener("input", (e) => { S.t = +e.target.value; drawFrame(); });
      const stop = () => { clearInterval(S.playing); S.playing = null; $("play").textContent = "▶ Play"; };
      $("play").addEventListener("click", () => {
        if (S.playing) return stop();
        if (S.t >= +$("tslider").max) S.t = 0;
        $("play").textContent = "❚❚ Pause";
        S.playing = setInterval(() => { S.t = Math.min(+$("tslider").max, S.t + 0.5); $("tslider").value = S.t; drawFrame(); if (S.t >= +$("tslider").max) stop(); }, 110);
      });
      await showScenario(impacts, anim);
      rating(impacts);
      $("scenTable").innerHTML = `<tr><th>Flood</th><th>Peak (m³/s)</th><th>Flooded</th><th>Buildings</th><th>People (est.)</th><th>Roads</th><th>Bridges</th><th>Farmland</th><th>Villages</th></tr>` +
        impacts.scenarios.map((s) => `<tr><td><b>${esc(s.scenario)}</b></td><td>${fmt(s.peak_m3s)}</td><td>${s.flooded_km2} km²</td><td>${fmt(s.buildings.total)}</td><td>${fmt(s.people)}</td><td>${s.roads_km} km</td><td>${s.bridge_count}</td><td>${fmt(s.cropland_ha)} ha</td><td>${s.villages.length}</td></tr>`).join("");
      $("floodNote").textContent = `${impacts.model}. ${impacts.scenario_source}. ${impacts.people_note}.`;
    }

    if (unet) {
      const t = unet.test, b = unet.baseline;
      $("unetTable").innerHTML = `<tr><th>Test images (90)</th><th>IoU</th><th>F1</th><th>Precision</th><th>Recall</th></tr>
        <tr><td><b>U-Net</b></td><td class="best">${t.iou}</td><td class="best">${t.f1}</td><td class="best">${t.precision}</td><td class="best">${t.recall}</td></tr>
        <tr><td>Classic threshold (VV below −15 dB)</td><td>${b.iou}</td><td>${b.f1}</td><td>${b.precision}</td><td>${b.recall}</td></tr>`;
      $("unetKpi").innerHTML = `The U-Net's overlap with the true water (IoU) is <b>${Math.round((t.iou / b.iou - 1) * 100)}% better</b> than the classic radar threshold. <span class="muted small">IoU = overlap ÷ union of predicted and true water; F1 balances missed water and false water.</span>`;
      const um = L.map("unetMap", { scrollWheelZoom: false }); L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap contributors" }).addTo(um);
      let ov = null;
      const showU = (i) => {
        const mp = unet.maps[i]; if (ov) um.removeLayer(ov);
        ov = L.imageOverlay("data/model/unet/" + mp.png, mp.bounds, { opacity: 0.9 }).addTo(um); um.fitBounds(mp.bounds);
        document.querySelectorAll("#unetBtns button").forEach((b2, k) => b2.classList.toggle("on", k === i));
        $("unetNote").textContent = `${mp.area}: Sentinel-1 radar of ${mp.date}. Light blue = water found by the U-Net (${mp.water_km2} km², rivers and lakes included). ${unet.note}`;
      };
      $("unetBtns").innerHTML = unet.maps.map((mp, i) => `<button data-i="${i}">${esc(mp.area)} · ${esc(mp.date)}</button>`).join("");
      $("unetBtns").addEventListener("click", (e) => { const b2 = e.target.closest("button"); if (b2) showU(+b2.dataset.i); });
      showU(0);
    }
    if (yolo) $("yoloObjs").textContent = `${yolo.objects.length} objects: ${[...new Set(yolo.objects)].join(", ")}`;
    get("data/model/yolo/metrics.json").then((ym) => {
      if (!ym || !ym.test) return;
      const ch = ym.chips, ob = ym.objects;
      $("yoloLead").innerHTML = `YOLO26-Seg was fine-tuned to outline <b>buildings</b> on free high-resolution satellite images of the 2022 floods (Maxar Open Data, 30–50 cm per pixel), with Microsoft's AI building outlines as the labels. The split is by place: it learned from Swat, Mardan and Charsadda (${fmt(ch.train)} image chips, ${fmt(ob.train)} buildings), was tuned on another Swat image (${fmt(ch.val)} chips), and was tested on <b>Nowshera</b>, which it never saw (${fmt(ch.test)} chips, ${fmt(ob.test)} buildings). Its job in Khabardar: count buildings in new images after a flood or new construction, so the exposure numbers stay current.`;
      const px = (v) => (v == null ? "–" : v);
      const row = (k, l) => `<tr><td>${l}</td><td>${px(ym[k].pixel_iou)}</td><td>${px(ym[k].pixel_precision)} / ${px(ym[k].pixel_recall)}</td><td>${ym[k].buildings_found != null ? fmt(ym[k].buildings_found) + " / " + fmt(ym[k].buildings_labelled) : "–"}</td><td>${ym[k].mask_map50}</td><td>${ym[k].mask_map50_95}</td></tr>`;
      $("yoloTable").innerHTML = `<tr><th>Building outlines</th><th>Building area overlap (IoU)</th><th>Area precision / recall</th><th>Outlines found / labelled</th><th>mAP50 (per building)</th><th>mAP50–95</th></tr>` + row("val", "Validation (Swat)") + row("test", "<b>Test (Nowshera, never seen)</b>");
      $("yoloNote").textContent = `Building area overlap = the building area both YOLO and the labels mark, divided by the area either marks (1 = perfect). mAP50 = average precision when each outline must match one labelled building by at least half; mAP50–95 asks for tighter overlaps. ${ym.label_note || "The labels are Microsoft's own AI outlines, so the score measures agreement with them, not with a ground survey."}${ym.conf ? ` Outlines are shown and counted at confidence ${ym.conf} or more, a cut-off chosen on the Swat validation images, never on Nowshera (the best building-area match among cut-offs that draw at most 25% more outlines than there are buildings).` : ""} ${ym.epochs} training passes on GitHub's free computers (4 CPUs, no graphics card), ${ym.imgsz}-pixel chips. Bridges and roads need labelled images and are the next step. Licence: Ultralytics YOLO26 is AGPL-3.0 (fine while Khabardar's code is public); Maxar images CC BY-NC 4.0; Microsoft outlines ODbL.`;
      $("yoloTrained").hidden = false; $("yoloSmoke").hidden = true;
    });
  })();
})();
