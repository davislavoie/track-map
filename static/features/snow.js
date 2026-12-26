// Snow: map layers (depth, snowfall, wind, radar, stations), the Ski tab, and a snow report for any spot.
// Other features can open a report with ctx.snowReport(lat, lon, elevMeters, name).
import * as T from './_snow_text.js';

const DEPTH = ['depth_est', 'snodas_depth', 'snodas_swe'];
const FALL = ['obs_24h', 'obs_48h', 'obs_72h', 'obs_season', 'fc_24h', 'fc_48h', 'fc_72h', 'hrrr_24h', 'hrrr_48h'];
const LAYERS = ['snow-depth', 'snow-fall', 'snow-wind', 'snow-radar'];   // only one picture at a time

export function init(ctx) {
  const { map, state, esc, $ } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/snow.css' }));
  const U = () => state.units;
  const el = html => Object.assign(document.createElement('div'), { innerHTML: html });

  // ---------------------------------------------------------- map pictures
  let info = null, infoUnits = null;                       // /api/snow/layers
  const pick = { 'snow-depth': 'depth_est', 'snow-fall': 'obs_24h', 'snow-wind': 'wind_sfc_00' };
  const active = () => LAYERS.find(ctx.isLayerOn);
  const layerInfo = id => info?.layers.find(l => l.id === id);
  const ready = () => !!map.getSource('tracks');

  async function loadInfo(force) {
    if (info && infoUnits === U() && !force) return;
    const units = U();
    info = await ctx.json(`api/snow/layers?units=${units}`);
    infoUnits = units;
  }

  function picture(url, corners, resampling, attribution) {
    const src = map.getSource('snow-img');
    if (src) src.updateImage({ url, coordinates: corners });
    else map.addSource('snow-img', { type: 'image', url, coordinates: corners });
    if (!map.getLayer('snow-img')) {
      map.addLayer({ id: 'snow-img', type: 'raster', source: 'snow-img', paint: { 'raster-opacity': 0.62, 'raster-fade-duration': 0 } }, ctx.belowTracks());
    }
    map.setPaintProperty('snow-img', 'raster-resampling', resampling);
  }
  function clearPicture() {
    for (const id of ['snow-arrows', 'snow-img']) {
      if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource(id)) map.removeSource(id);
    }
  }

  const layerUrl = l => `api/snow/layer/${l.id}.png?units=${U()}&v=${encodeURIComponent(l.issued + l.valid_to)}`;
  const arrowsUrl = l => `api/snow/wind/${l.id}?v=${encodeURIComponent(l.issued)}`;
  const ahead = new Set();   // asked for before anybody needs it; the browser keeps it for ten minutes
  function fetchAhead(l) {
    for (const url of [layerUrl(l), ...(l.kind === 'wind' ? [arrowsUrl(l)] : [])]) if (!ahead.has(url)) { ahead.add(url); fetch(url, { priority: 'low' }).then(r => r.blob()).catch(() => ahead.delete(url)); }
  }
  /** Opening Map settings: get the weather layers ready while the user is still choosing. */
  async function getReady() {
    try {
      await loadInfo();
      Object.values(pick).map(layerInfo).filter(l => l && !l.missing).forEach(fetchAhead);
      if (!radar.data || Date.now() - radar.at > 120e3) await radar.load();
    } catch (e) { console.warn('snow layers ahead of time', e); }
  }
  document.getElementById('layers-btn')?.addEventListener('click', getReady);
  setTimeout(() => loadInfo().catch(() => {}), 2500);

  let drawing = 0;
  async function draw() {
    if (!ready()) return;
    const mine = ++drawing, on = active();
    if (on !== 'snow-wind' && map.getLayer('snow-arrows')) { map.removeLayer('snow-arrows'); map.removeSource('snow-arrows'); }
    if (!on) return clearPicture();
    if (on === 'snow-radar') return radar.show();
    try {
      await loadInfo();
      const l = layerInfo(pick[on]);
      if (mine !== drawing || active() !== on || !ready()) return;
      ctx.refreshLegend();
      if (!l || l.missing) return clearPicture();
      picture(layerUrl(l), info.corners, l.id.startsWith('snodas') ? 'nearest' : 'linear');
      if (on === 'snow-wind') {
        const data = await ctx.json(arrowsUrl(l));
        if (mine === drawing && active() === on && ready()) arrows(data);
        info.layers.filter(x => x.kind === 'wind' && !x.missing).forEach(fetchAhead);   // the other hours: picking one is then instant
      }
    } catch (e) { failed = e.message; ctx.refreshLegend(); console.error('snow layer', e); }
  }
  let failed = null;

  function arrows(data) {
    if (!map.hasImage('snow-arrow')) {
      const c = document.createElement('canvas'), s = 48;
      c.width = c.height = s;
      const g = c.getContext('2d', { willReadFrequently: true });
      g.lineCap = g.lineJoin = 'round';
      for (const [color, w] of [['rgba(255,255,255,.9)', 9], ['#191919', 4]]) {
        g.strokeStyle = color; g.lineWidth = w;
        g.beginPath(); g.moveTo(24, 6); g.lineTo(24, 41); g.moveTo(14, 31); g.lineTo(24, 41); g.lineTo(34, 31); g.stroke();
      }
      map.addImage('snow-arrow', g.getImageData(0, 0, s, s), { pixelRatio: 2 });   // points south: where a north wind blows to
    }
    if (map.getSource('snow-arrows')) return map.getSource('snow-arrows').setData(data);
    map.addSource('snow-arrows', { type: 'geojson', data });
    map.addLayer({
      id: 'snow-arrows', type: 'symbol', source: 'snow-arrows',
      layout: { 'icon-image': 'snow-arrow', 'icon-rotate': ['get', 'from'], 'icon-rotation-alignment': 'map', 'icon-padding': 14,
        'icon-size': ['interpolate', ['linear'], ['get', 'ms'], 2, 0.45, 25, 1.25] },
    }, ctx.belowTracks());
  }

  // ---------------------------------------------------------- legends
  const scaleHtml = (scale, unit) => `<div class="snow-scale">${scale.map(s => `<span><i style="background:${s.color}"></i>${s.from}</span>`).join('')}</div>${esc(unit)} or more`;
  function legend(key) {
    if (failed && !info) return `Not available: ${esc(failed)}`;
    const l = layerInfo(pick[key]);
    if (!l) return 'Loading…';
    if (l.missing) return `${esc(l.label)}: no data${l.error ? ` (${esc(l.error)})` : ' yet'}`;
    const span = l.valid_from === l.valid_to ? `At ${T.dayHour(l.valid_to)}` : `${T.dayHour(l.valid_from)} – ${T.dayHour(l.valid_to)}`;
    return `${esc(l.label)}<br>${span}${l.old ? `<br><span class="snow-old">Old data: ${T.ago(l.id.startsWith('wind') ? l.issued : l.valid_to)}</span>` : ''}
      ${scaleHtml(l.scale, l.unit)}<br>Most in the region: ${l.max} ${esc(l.unit)}${l.max < l.scale[0].from ? ', so the map stays empty' : ''}
      <br><small>${esc(l.source)}</small>`;
  }
  const NAMES = { depth_est: 'Best estimate (model + stations)', snodas_depth: 'SNODAS model', snodas_swe: 'Water in the snow (SNODAS)', obs_24h: 'Last 24 hours', obs_48h: 'Last 48 hours',
    obs_72h: 'Last 72 hours', obs_season: 'Season so far', fc_24h: 'Forecast: next 24 hours', fc_48h: 'Forecast: next 48 hours', fc_72h: 'Forecast: next 72 hours',
    hrrr_24h: 'HRRR forecast: 24 hours', hrrr_48h: 'HRRR forecast: to 48 hours' };
  function chooser(key, ids, names) {
    const box = el(`<select aria-label="What to show">${ids.map(i => `<option value="${i}">${esc(names(i))}</option>`).join('')}</select>`);
    box.firstChild.addEventListener('change', e => { pick[key] = e.target.value; ctx.refreshLegend(); draw(); });
    return box;
  }
  const add = (id, label, desc, controls, extra = {}) => ctx.addLayerToggle({ id, group: 'Snow and weather', label, desc, controls, exclusive: 'snow-picture', show: draw, hide: draw, legend: () => legend(id), ...extra });
  const windIds = [['sfc', [0, 6, 12, 24, 36, 48]], ['ridge', [0, 6, 12, 24, 36]]].flatMap(([l, hs]) => hs.map(h => `wind_${l}_${String(h).padStart(2, '0')}`));
  add('snow-depth', 'Snow depth', 'What is on the ground', chooser('snow-depth', DEPTH, i => NAMES[i]));
  add('snow-fall', 'Snowfall', 'Measured and forecast', chooser('snow-fall', FALL, i => NAMES[i]));
  add('snow-wind', 'Wind', 'Arrows point where it blows to', chooser('snow-wind', windIds, i => {
    const [, l, h] = i.split('_');
    return `${l === 'sfc' ? 'Ground: gusts' : 'Ridge height (~1,450 m)'}, ${+h ? `in ${+h} h` : 'now'}`;
  }));

  // ---------------------------------------------------------- radar loop
  const radar = {
    data: null, i: 0, timer: null, playing: true,
    box: el('<div class="snow-radar"><button type="button">Pause</button><input type="range" min="0" value="0" aria-label="Radar time"><output></output></div>'),
    async load() {
      this.data = await ctx.json('api/snow/radar');
      this.at = Date.now();
      this.data.frames.forEach(f => { new Image().src = this.url(f); });   // so the loop doesn't blink
      this.box.querySelector('input').max = this.data.frames.length - 1;
    },
    url: f => `api/snow/radar/${f.id}.png`,
    async show() {
      const mine = drawing;
      try { if (!this.data || Date.now() - this.at > 120e3) await this.load(); } catch (e) { this.error = e.message; ctx.refreshLegend(); return; }
      this.error = null;
      if (mine !== drawing || active() !== 'snow-radar' || !ready()) return;
      this.i = this.data.frames.length - 1;
      ctx.refreshLegend();
      this.frame();
      this.run();
    },
    frame() {
      const f = this.data?.frames[this.i];
      if (!f || active() !== 'snow-radar' || !ready()) return;
      picture(this.url(f), this.data.corners, 'nearest');
      this.box.querySelector('input').value = this.i;
      this.box.querySelector('output').textContent = new Date(f.time).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
      const t = document.getElementById('snow-radar-time');
      if (t) t.textContent = this.box.querySelector('output').textContent;
    },
    run() {
      clearTimeout(this.timer);
      if (active() !== 'snow-radar') return;
      const last = this.i === this.data.frames.length - 1;
      this.timer = setTimeout(() => {
        if (document.visibilityState === 'visible' && this.playing) {
          if (last && Date.now() - this.at > 120e3) return draw();   // newer frames
          this.i = (this.i + 1) % this.data.frames.length;
          this.frame();
        }
        this.run();
      }, last ? 1600 : 450);
    },
    legend() {
      if (this.error) return `No radar: ${esc(this.error)}`;
      if (!this.data) return 'Loading…';
      const d = this.data, imp = T.imp(U()), r = d.rates_mm_h.map(x => (imp ? +(x / 25.4).toFixed(x < 1 ? 3 : 2) : x));
      const bar = c => scaleHtml(c.map((color, i) => ({ color, from: r[i] })), '').replace(/<\/div>.*$/, '</div>');
      const f = d.frames[d.frames.length - 1], dry = d.latest.snow_pct + d.latest.rain_pct === 0;
      return `<span id="snow-radar-time"></span><br>Snow${bar(d.snow)}Rain${bar(d.rain)}${imp ? 'in' : 'mm'} of water per hour
        ${dry ? '<br>Nothing falling in the region in the latest frame.' : ''}${Date.now() - new Date(f.time) > 30 * 6e4 ? `<br><span class="snow-old">Latest frame ${T.ago(f.time)}</span>` : ''}
        <br><small>${esc(d.source)}. Snow or rain is worked out from temperature near the ground. Mountains block the beam: low snow showers can be missed.</small>`;
    },
  };
  radar.box.querySelector('button').addEventListener('click', e => { radar.playing = !radar.playing; e.target.textContent = radar.playing ? 'Pause' : 'Play'; });
  radar.box.querySelector('input').addEventListener('input', e => {
    radar.playing = false; radar.box.querySelector('button').textContent = 'Play';
    radar.i = +e.target.value; radar.frame();
  });
  add('snow-radar', 'Radar: snow and rain', 'The last 2 hours', radar.box, { legend: () => radar.legend(), hide: () => { clearTimeout(radar.timer); draw(); } });

  // ---------------------------------------------------------- stations (drawn labels: raster base maps have no fonts)
  let stations = null;
  function label(text, bare) {
    const id = `snow-st-${text}-${bare ? 0 : 1}`;
    if (map.hasImage(id)) return id;
    const c = document.createElement('canvas'), g = c.getContext('2d', { willReadFrequently: true }), font = '600 24px system-ui, sans-serif';
    g.font = font;
    c.width = Math.ceil(g.measureText(text).width) + 22; c.height = 38;
    g.font = font; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.beginPath(); g.roundRect(2, 2, c.width - 4, 34, 10);
    g.fillStyle = bare ? '#ffffff' : '#2453a8'; g.fill();
    g.strokeStyle = bare ? '#8a8a8a' : '#ffffff'; g.lineWidth = 2; g.stroke();
    g.fillStyle = bare ? '#666666' : '#ffffff'; g.fillText(text, c.width / 2, 20);
    map.addImage(id, g.getImageData(0, 0, c.width, c.height), { pixelRatio: 2 });
    return id;
  }
  async function drawStations() {
    if (!ready()) return;
    if (!ctx.isLayerOn('snow-stations')) {
      if (map.getLayer('snow-stations')) { map.removeLayer('snow-stations'); map.removeSource('snow-stations'); }
      return;
    }
    try { stations ??= (await ctx.json('api/snow/stations')).stations; } catch (e) { stations = null; console.error('stations', e); return; }
    if (!ready() || !ctx.isLayerOn('snow-stations')) return;
    const data = { type: 'FeatureCollection', features: stations.map((s, i) => [s, i]).filter(([s]) => s.depth_cm != null).map(([s, i]) => ({
      type: 'Feature', geometry: { type: 'Point', coordinates: [s.lon, s.lat] },
      properties: { i, depth: s.depth_cm, icon: label(s.depth_cm ? T.snow(s.depth_cm, U(), false) : s.trace ? 'T' : '0', !s.depth_cm) } })) };
    if (map.getSource('snow-stations')) return map.getSource('snow-stations').setData(data);
    map.addSource('snow-stations', { type: 'geojson', data });
    map.addLayer({ id: 'snow-stations', type: 'symbol', source: 'snow-stations', layout: { 'icon-image': ['get', 'icon'], 'symbol-sort-key': ['-', 0, ['get', 'depth']], 'icon-padding': 1 } });
  }
  ctx.addLayerToggle({ id: 'snow-stations', group: 'Snow and weather', label: 'Measured snow depth', desc: 'Stations and volunteers; tap one', show: drawStations, hide: drawStations,
    legend: () => `Latest reading, ${T.imp(U()) ? 'inches' : 'cm'}. T = trace.<br><small>NWS co-op, airports, CoCoRaHS via ACIS</small>` });

  ctx.onStyle(() => { draw(); drawStations(); });
  setInterval(() => { if (document.visibilityState !== 'visible') return; stations = null; loadInfo(true).then(() => { if (active() !== 'snow-radar') draw(); drawStations(); }, () => {}); }, 20 * 6e4);

  // ---------------------------------------------------------- taps
  let armed = false, marker = null;
  ctx.onMapClick(e => {
    if (armed) { arm(false); report(e.lngLat.lat, e.lngLat.lng); return true; }
    const f = map.getLayer('snow-stations') && map.queryRenderedFeatures(e.point, { layers: ['snow-stations'] })[0];
    if (!f) return false;
    const s = stations[f.properties.i];
    new ctx.maplibregl.Popup({ closeButton: false }).setLngLat(f.geometry.coordinates).setHTML(
      `<b>${esc(title(s.name))}</b>, ${T.height(s.elev, U())}<br>${s.trace && !s.depth_cm ? 'Trace' : T.snow(s.depth_cm, U())} on the ground, ${T.day(s.depth_date)}
       <br>${s.snow_cm == null ? 'Snowfall not reported' : `${T.snow(s.snow_cm, U())} fell in the last 10 days${s.missing_days ? ` (${s.missing_days} days not reported)` : ''}`}`).addTo(map);
    return true;
  });
  const title = s => s.toLowerCase().replace(/(^|[\s.-])\w/g, c => c.toUpperCase()).replace(/\b([NSEW]{1,3})\b/gi, c => (/^[nsew]+$/i.test(c) && c.length < 4 && !/^(see|new)$/i.test(c) ? c.toUpperCase() : c));
  function arm(on) {
    armed = on;
    map.getCanvas().style.cursor = on ? 'crosshair' : '';
    const b = tabEl.querySelector('#snow-pick');
    b.setAttribute('aria-pressed', on);
    b.textContent = on ? 'Now tap the map (or tap here to cancel)' : 'Snow report for a spot on the map';
    if (on && ctx.PHONE.matches) ctx.setSheet('peek');
  }

  // ---------------------------------------------------------- Ski tab
  const tabEl = ctx.addTab({ id: 'ski', label: 'Ski', onShow: () => loadSki(), onHide: () => arm(false) });
  tabEl.innerHTML = `<div id="ski-spots"></div><div class="snow">
    <button id="snow-pick" class="action" type="button" aria-pressed="false">Snow report for a spot on the map</button>
    <div id="snow-report"></div><div id="snow-now"><p class="note">Loading conditions…</p></div></div>`;
  tabEl.querySelector('#snow-pick').addEventListener('click', () => arm(!armed));

  let skiData = null, skiAt = 0;
  async function loadSki() {
    if (skiData && Date.now() - skiAt < 10 * 6e4) return;
    try { skiData = await ctx.json('api/snow/ski'); skiAt = Date.now(); renderSki(); }
    catch (e) { tabEl.querySelector('#snow-now').innerHTML = `<p class="note">Conditions could not be loaded (${esc(e.message)}).</p>`; }
  }

  function renderSki() {
    const d = skiData, u = U(), s = d.stake;
    const open = new Set([...tabEl.querySelectorAll('details[open][data-k]')].map(x => x.dataset.k));
    tabEl.querySelector('#snow-now').innerHTML = [cover(d, u), alerts(d), outlook(d, u), `<h2>Mountains</h2>${d.mountains.map(m => mountain(m, u)).join('')}`,
      s ? stakeHtml(s, u) : '', avalanche(d.avalanche), `<p class="note" style="margin-top:22px">Depths come from a model corrected with stations, and the hourly weather from forecast models; only the stake and station
        readings are measured. Nothing here replaces looking at the snow.</p>
      <p class="note">Data: NOAA SNODAS (NSIDC), NOHRSC snowfall analysis, NBM, HRRR and MRMS; National Weather Service; ACIS and CoCoRaHS stations;
        <a href="https://open-meteo.com/">Weather data by Open-Meteo.com</a> (CC BY 4.0); Mount Washington Avalanche Center / avalanche.org. Updated ${T.ago(d.updated)}.</p>
      ${d.errors.length ? `<details class="more"><summary>${d.errors.length} source${d.errors.length > 1 ? 's' : ''} missing right now</summary><p class="note">${d.errors.map(esc).join('<br>')}</p></details>` : ''}`].join('');
    tabEl.querySelectorAll('details[data-k]').forEach(x => { x.open = open.has(x.dataset.k); });
    tabEl.querySelectorAll('[data-report]').forEach(b => b.addEventListener('click', () => {
      const m = d.mountains[+b.dataset.report];
      report(m.lat, m.lon, m.elev, m.name);
    }));
  }

  function cover(d, u) {
    const s = d.stake, lines = [];
    let head = 'Snow cover is unknown: no recent measurements';
    if (s && s.age_days <= 4) {
      const c = s.depth_cm;
      head = c < 8 ? 'Almost no snow, even up high' : c < 30 ? 'Snow is very thin, even up high' : c < 60 ? 'Early-season cover' : c < 100 ? 'Building: fair cover up high' : 'Good cover up high';
      lines.push(`${T.snow(c, u)} at the Mansfield stake (${T.height(s.elev, u)}) on ${T.day(s.date)}. Normal for the date: ${T.snow(s.median_cm, u)}.
        ${c < 100 ? `A common local rule of thumb is to wait for about ${T.imp(u) ? '40 in' : '100 cm'} there before skiing the woods.` : ''}`);
    } else if (s) lines.push(`The last Mansfield stake reading is ${s.age_days} days old (${T.snow(s.depth_cm, u)} on ${T.day(s.date)}).`);
    if (d.stations_reporting) lines.push(`${d.stations_bare} of ${d.stations_reporting} stations in the region report bare ground.`);
    return `<div class="snow-cover"><b>${head}</b><p>${lines.join('</p><p>')}</p></div>`;
  }

  function alerts(d) {
    if (!d.alerts) return '<p class="note">Weather warnings could not be checked.</p>';
    if (!d.alerts.length) return '<p class="note">No winter weather alerts from NWS Burlington or Gray right now.</p>';
    return d.alerts.map((a, i) => `<details class="snow-alert ${/Severe|Extreme/.test(a.severity) ? 'severe' : ''}" data-k="a${i}"><summary><b>${esc(a.event)}</b> until ${T.hour(a.ends)}
      <br><small>${esc(a.areas)}</small></summary><pre>${esc(a.text)}</pre></details>`).join('');
  }

  const SOURCES = ['NWS', 'NBM', 'HRRR', 'Open-Meteo'];
  // A forecast that ends early (HRRR) still counts with what it has by then: totals never go down.
  const soFar = (f, h) => f && [72, 48, 24].filter(k => k <= h).map(k => f[k]).find(v => v != null);
  function outlook(d, u) {
    const rows = d.mountains.map(m => `<tr><td>${esc(m.name)}</td>${[24, 48, 72].map(h => `<td>${T.range(SOURCES.map(s => soFar(m.forecast[s], h)), u)}</td>`).join('')}</tr>`);
    return `<h2>Storm outlook</h2><p class="note">Snow expected from ${T.dayHour(d.window_start)}: lowest and highest of four forecasts (NWS office, NBM, HRRR, Open-Meteo at summit height). HRRR stops before 48 h; its total so far is kept.</p>
      <div class="scroll"><table><tr><th>Summit</th><th>24 h</th><th>48 h</th><th>72 h</th></tr>${rows.join('')}</table></div>`;
  }

  function mountain(m, u) {
    const s = m.summit, a = s?.analysis;
    const word = a && { none: 'Little or no base', thin: 'Thin base', shallow: 'Shallow base', fair: 'Fair base', deep: 'Deep base', unknown: 'Base unknown' }[a.summary.base];
    const sub = s ? `${word}. ${a.summary.surface[0].toUpperCase()}${a.summary.surface.slice(1)} on top. Now ${T.temp(s.now.temp, u)}, wind ${T.compass(s.now.dir)} ${T.wind(s.now.wind, u)} at the summit.` : 'No hourly weather right now.';
    const fc = SOURCES.map(k => `<tr><td>${k}</td>${[24, 48, 72].map(h => `<td>${T.snow(m.forecast[k]?.[h], u)}</td>`).join('')}</tr>`).join('');
    const part = (p, name, e) => (p ? `<p><b>${name}, ${T.height(e, u)}.</b> ${T.describe(p.analysis, u).join(' ')}</p>` : '');
    return `<details class="snow-card" data-k="${esc(m.name)}"><summary><b>${esc(m.name)}</b><span class="depth">~${T.snow(m.depth_est_cm, u)}</span><small>${sub}</small></summary><div class="body">
      ${part(s, 'Summit', m.elev)}${part(m.mid, 'Lower slopes', m.mid_elev)}
      <p>Measured nearby: ${m.stations.length ? m.stations.map(x => `${esc(title(x.name))} (${T.height(x.elev, u)}) ${x.trace && !x.depth_cm ? 'trace' : T.snow(x.depth_cm, u)}, ${T.day(x.depth_date)}`).join('; ') : 'no stations within 12 km'}.
        The SNODAS model alone says ${T.snow(m.snodas_cm, u)} at the summit.</p>
      <p>Fell there (snowfall analysis): ${T.snow(m.obs['24'], u)} in 24 h, ${T.snow(m.obs['72'], u)} in 72 h, ${T.snow(m.obs.season, u)} this season.</p>
      <table><tr><th>Forecast snow</th><th>24 h</th><th>48 h</th><th>72 h</th></tr>${fc}</table>
      ${s ? `<table><tr><th>Summit, next days</th><th>Snow</th><th>Rain</th><th>Low / high</th><th>Gust</th></tr>${s.days.map(x => dayRow(x, u)).join('')}</table>` : ''}
      <button class="action" type="button" data-report="${skiData.mountains.indexOf(m)}">Hour by hour</button></div></details>`;
  }
  const dayRow = (x, u, obs) => `<tr class="${x.forecast ? 'future' : ''}"><td>${T.day(x.date)}</td>${obs === undefined ? '' : `<td>${T.snow(obs, u)}</td>`}<td>${T.snow(x.snow_cm, u)}</td><td>${x.rain_mm ? T.water(x.rain_mm, u) : '0'}</td>
    <td>${T.temp(x.tmin, u)} / ${T.temp(x.tmax, u)}</td><td>${T.wind(x.gust_max, u)}</td></tr>`;

  function stakeHtml(s, u) {
    const r = s.recent.filter(x => x.depth_cm != null), W = 340, H = 90, P = { l: 30, r: 8, t: 8, b: 16 };
    const conv = v => (T.imp(u) ? v / 2.54 : v), t0 = +T.when(s.recent[0].date), t1 = +T.when(s.recent[s.recent.length - 1].date);
    const ticks = ctx.niceTicks(0, Math.max(...r.map(x => conv(x.depth_cm)), 1), 3), top = ticks[ticks.length - 1];
    const x = d => P.l + (W - P.l - P.r) * (+T.when(d) - t0) / (t1 - t0 || 1), y = v => H - P.b - (H - P.t - P.b) * conv(v) / top;
    return `<h2>Mount Mansfield stake</h2><p>${T.snow(s.depth_cm, u)} on ${T.day(s.date)} (${s.age_days === 0 ? 'today' : s.age_days === 1 ? 'yesterday' : `${s.age_days} days ago`}), measured at ${T.height(s.elev, u)}.
        Of ${s.years} other winters since 1954, ${s.lower_years} had less on this date. Median ${T.snow(s.median_cm, u)}, most on this date ${T.snow(s.max_cm, u)}.</p>
      <div class="snow-chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Snow depth at the stake, last 45 days">
        ${ticks.map(v => `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${H - P.b - (H - P.t - P.b) * v / top}" y2="${H - P.b - (H - P.t - P.b) * v / top}"/><text x="${P.l - 5}" y="${H - P.b - (H - P.t - P.b) * v / top + 3.5}" text-anchor="end">${v}</text>`).join('')}
        <polyline points="${r.map(p => `${x(p.date).toFixed(1)},${y(p.depth_cm).toFixed(1)}`).join(' ')}" fill="none" stroke="var(--snow)" stroke-width="2" stroke-linejoin="round"/>
        ${r.map(p => `<circle cx="${x(p.date).toFixed(1)}" cy="${y(p.depth_cm).toFixed(1)}" r="2.5" fill="var(--snow)"><title>${T.day(p.date)}: ${T.snow(p.depth_cm, u)}</title></circle>`).join('')}
        <text x="${P.l}" y="${H - 3}">${T.day(s.recent[0].date)}</text><text x="${W - P.r}" y="${H - 3}" text-anchor="end">${T.day(s.recent[s.recent.length - 1].date)}</text></svg></div>
      <p class="note">${T.imp(u) ? 'Inches' : 'Centimetres'} on the ground. Lines bridge days without a reading.</p>
      ${s.rose_cm > 2 * s.analysis_cm + 2 ? `<p>The map misses snow up here: since ${T.day(s.since)} the stake rose ${T.snow(s.rose_cm, u)} in all, while the snowfall analysis has only ${T.snow(s.analysis_cm, u)} falling there. Expect summits to have had more than the snowfall layers show.</p>` : ''}`;
  }

  function avalanche(a) {
    if (!a) return '<h2>Avalanche danger</h2><p>The Mount Washington forecast could not be loaded. Check <a href="https://www.mountwashingtonavalanchecenter.org/" target="_blank" rel="noopener">their site</a>.</p>';
    const rated = a.level > 0;
    return `<h2>Avalanche danger</h2><p><b>${esc(a.zone)}</b>: <span class="danger" style="background:${esc(a.color)};color:${a.level >= 1 && a.level <= 3 ? '#191919' : '#fff'}">${rated ? `${a.level} ${esc(a.danger)}` : 'No rating'}</span>
        ${a.expired ? '<span class="snow-old">This forecast has expired.</span>' : ''}</p>
      ${a.warning ? '<p class="snow-old">An avalanche warning or special product is in effect.</p>' : ''}
      ${rated ? '' : `<p>No rating does not mean no danger: the center is ${a.off_season ? 'out of season' : 'not issuing daily ratings yet'}.</p>`}
      ${a.bottom_line ? `<p>${esc(a.bottom_line)}</p>` : `<p>${esc(a.advice)}</p>`}
      <p class="note">Issued ${T.dayHour(a.issued)}${a.expires ? `, valid to ${T.dayHour(a.expires)}` : ''}. <a href="${esc(/^https:\/\//.test(a.link) ? a.link : 'https://www.mountwashingtonavalanchecenter.org/')}" target="_blank" rel="noopener">${esc(a.center)}</a></p>
      <p class="note">It covers only the Presidential Range. No avalanche danger rating is shown for Vermont, but avalanches do happen there, for example in Smugglers' Notch. NWS Burlington has an <a href="https://www.weather.gov/btv/AvalancheWeather" target="_blank" rel="noopener">avalanche weather page</a>: weather for judging it yourself, not a rating.</p>`;
  }

  // ---------------------------------------------------------- report for one spot
  let shown = null, request = 0;
  async function report(lat, lon, elev, name) {
    const mine = ++request, box = tabEl.querySelector('#snow-report');
    ctx.showTab('ski');
    if (lat < 43.6 || lat > 45.02 || lon < -73.5 || lon > -71) {
      shown = null;
      box.innerHTML = '<div class="snow-report"><p>That spot is outside the area with snow data (northern Vermont and New Hampshire).</p></div>';
      return;
    }
    if (ctx.PHONE.matches) ctx.setSheet('half');
    marker?.remove();
    marker = new ctx.maplibregl.Marker({ color: '#2453a8' }).setLngLat([lon, lat]).addTo(map);
    box.innerHTML = '<div class="snow-report"><p class="note">Loading the snow report…</p></div>';
    box.scrollIntoView({ block: 'start' });
    try {
      const q = new URLSearchParams({ lat: lat.toFixed(5), lon: lon.toFixed(5), ...(elev != null && { elev: Math.round(elev) }) });
      const d = await ctx.json(`api/snow/point?${q}`);
      if (mine !== request) return;
      shown = { d, name };
      renderReport();
      for (let i = 0; i < 4 && shown.d.weather?.near; i++) {   // drawn from the next cell's weather; this one's own is on its way
        await new Promise(r => setTimeout(r, 2500));
        if (mine !== request) return;
        const own = await ctx.json(`api/snow/point?${q}`).catch(() => null);
        if (mine !== request) return;
        if (own?.weather && !own.weather.near) { shown = { d: own, name }; renderReport(); }
      }
    } catch (e) {
      if (mine !== request) return;
      shown = null;
      box.innerHTML = `<div class="snow-report"><p>No snow report here: ${esc(e.message)}.</p></div>`;
    }
  }
  ctx.snowReport = report;

  function renderReport() {
    const { d, name } = shown, u = U(), w = d.weather, a = d.analysis, box = tabEl.querySelector('#snow-report');
    const seen = new Map(d.observed_days.map(x => [x.date, x.snow_cm])), i = d.info;
    const t = (x, k) => (x ? `${T.dayHour(x[k])}${x.old ? ' (old)' : ''}` : 'never loaded');
    box.innerHTML = `<div class="snow-report"><div class="top"><div><h2>${esc(name || 'Snow report')}</h2><small>${T.height(d.elev, u)} · ${d.lat.toFixed(4)}, ${d.lon.toFixed(4)}</small></div>
        <button class="close" type="button" aria-label="Close report">✕</button></div>
      ${a ? `<p>${T.describe(a, u).join(' ')}</p>` : '<p>Hourly weather is not available right now, so there is no analysis.</p>'}
      <dl class="stats" style="margin:12px 0">
        <div><dt>On the ground</dt><dd>${T.snow(d.now.depth_est_cm, u)}</dd></div><div><dt>Fell in 72 h</dt><dd>${T.snow(d.now.snow72_cm, u)}</dd></div><div><dt>Next 48 h</dt><dd>${T.range([d.now.fc48_cm, d.now.hrrr48_cm], u)}</dd></div></dl>
      <p class="note">Depth as of ${t(i.depth_est_cm, 'valid_to')}; the SNODAS model alone says ${T.snow(d.now.depth_cm, u)}. Snowfall to ${t(i.snow72_cm, 'valid_to')}.</p>
      ${w ? `<div class="snow-chart" id="snow-hours"></div><div class="scroll"><table><tr><th>Day</th><th>Fell (analysis)</th><th>Snow (model)</th><th>Rain</th><th>Low / high</th><th>Gust</th></tr>
        ${w.daily.map(x => dayRow(x, u, seen.get(x.date) ?? null)).join('')}</table></div>
      ${a.crusts.length ? `<p style="margin-top:8px"><b>Layers, newest first</b></p>${[...a.crusts].reverse().map(c => `<p>${c.kind[0].toUpperCase()}${c.kind.slice(1)} from ${T.dayHour(c.formed)}, now under ${T.snow(c.buried_cm, u)} of later snow (before settling).</p>`).join('')}` : ''}
      <p class="note">This is a model, not a snow pit: the weather is for a cell about 3 to 5 km wide, moved from ${T.height(w.model_elev, u)} to this height. Trees, sun, and small terrain change everything.
        Wind is for open ground at this height; woods see far less. "Analysis" days end at 7 am. Weather fetched ${T.ago(w.fetched)}${w.near ? ', for a place nearby: updating' : ''}. <a href="https://open-meteo.com/">Weather data by Open-Meteo.com</a></p>` : ''}</div>`;
    box.querySelector('.close').addEventListener('click', () => { shown = null; request++; box.innerHTML = ''; marker?.remove(); marker = null; });
    if (w) drawHours(box.querySelector('#snow-hours'), w, u);
  }

  /** Four small charts with one time axis: temperature, snow, rain, wind. */
  function drawHours(box, w, u) {
    const h = w.hourly, N = h.time.length, W = Math.max(280, box.clientWidth || 340), P = { l: 34, r: 6 }, RH = 58, GAP = 24, F = T.imp(u);
    const c3 = k => { const o = []; for (let i = 0; i < N; i += 3) { const s = h[k].slice(i, i + 3).filter(v => v != null); o.push(s.length ? s.reduce((p, q) => p + q, 0) : null); } return o; };
    const rows = [
      { name: `Temperature, °${F ? 'F' : 'C'}`, lines: [{ v: h.temp.map(x => (x == null ? null : F ? x * 1.8 + 32 : x)), c: 'var(--temp)' }], ref: F ? 32 : 0 },
      { name: `Snow, ${F ? 'in' : 'cm'} per 3 h`, bars: c3('snow').map(x => x && x / (F ? 2.54 : 1)), c: 'var(--snow)' },
      { name: `Rain, ${F ? 'in' : 'mm'} per 3 h`, bars: c3('rain').map(x => x && x / (F ? 25.4 : 1)), c: 'var(--rain)' },
      { name: `Wind (solid) and gusts (faint), ${F ? 'mph' : 'km/h'}`, zero: true, lines: [{ v: h.gust.map(x => x && x * (F ? 2.23694 : 3.6)), c: 'var(--wind)', o: .4 }, { v: h.wind.map(x => x && x * (F ? 2.23694 : 3.6)), c: 'var(--wind)' }] },
    ];
    const X = i => P.l + (W - P.l - P.r) * i / (N - 1), H = rows.length * (RH + GAP) + 18;
    let svg = `<rect class="future" x="${X(w.now_index)}" y="0" width="${W - P.r - X(w.now_index)}" height="${H - 18}"/>`;
    rows.forEach((r, k) => {
      const y0 = k * (RH + GAP) + GAP, vals = (r.bars || r.lines.flatMap(l => l.v)).filter(v => v != null);
      const ticks = ctx.niceTicks(r.bars || r.zero ? 0 : Math.min(...vals), Math.max(...vals, r.bars ? (F ? .1 : 1) : -99), 2), lo = ticks[0], hi = ticks[ticks.length - 1];
      const Y = v => y0 + RH - RH * (v - lo) / (hi - lo || 1);
      svg += `<text class="title" x="${P.l}" y="${y0 - 8}">${r.name}</text>` + ticks.map(v => `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${P.l - 5}" y="${Y(v) + 3.5}" text-anchor="end">${+v.toFixed(2)}</text>`).join('');
      if (r.ref != null && r.ref > lo && r.ref < hi) svg += `<line class="now" x1="${P.l}" x2="${W - P.r}" y1="${Y(r.ref)}" y2="${Y(r.ref)}"/><text x="${W - P.r}" y="${Y(r.ref) - 3}" text-anchor="end">freezing</text>`;
      if (r.bars) {
        const bw = Math.max(1.2, X(3) - X(0) - 1);
        svg += r.bars.map((v, i) => (v > 0 ? `<rect x="${X(i * 3)}" y="${Y(v)}" width="${bw}" height="${Math.max(.5, Y(0) - Y(v))}" fill="${r.c}"/>` : '')).join('');
      } else for (const l of r.lines) {
        let path = '', pen = false;
        l.v.forEach((v, i) => { if (v == null) { pen = false; return; } path += `${pen ? 'L' : 'M'}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`; pen = true; });
        svg += `<path d="${path}" fill="none" stroke="${l.c}" stroke-opacity="${l.o || 1}" stroke-width="${l.o ? 1.5 : 2}" stroke-linejoin="round"/>`;
      }
    });
    const step = Math.ceil(N / 24 / Math.floor(W / 62)) * 24;
    let first = h.time.findIndex(t => new Date(t * 1000).getHours() === 0);
    for (let i = first; i < N; i += step) svg += `<text x="${X(i)}" y="${H - 4}">${new Date(h.time[i] * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}</text>`;
    svg += `<line class="now" x1="${X(w.now_index)}" x2="${X(w.now_index)}" y1="0" y2="${H - 18}"/><text x="${X(w.now_index) + 3}" y="9">forecast</text><line class="cross" y1="0" y2="${H - 18}" visibility="hidden"/>`;
    box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Hourly temperature, snow, rain and wind; the table below has daily values">${svg}</svg><div class="tip" hidden></div>`;
    const tip = box.querySelector('.tip'), cross = box.querySelector('.cross');
    const move = e => {
      const b = box.getBoundingClientRect(), i = Math.max(0, Math.min(N - 1, Math.round(((e.clientX - b.left) * W / b.width - P.l) / (W - P.l - P.r) * (N - 1))));
      const k = Math.floor(i / 3) * 3, sum = key => h[key].slice(k, k + 3).reduce((p, q) => p + (q || 0), 0);
      cross.setAttribute('x1', X(i)); cross.setAttribute('x2', X(i)); cross.setAttribute('visibility', 'visible');
      tip.hidden = false;
      tip.style.left = `${Math.max(90, Math.min(b.width - 90, X(i) * b.width / W))}px`;
      tip.innerHTML = `<b>${T.dayHour(h.time[i])}</b>${i >= w.now_index ? ' (forecast)' : ''}<br>${T.temp(h.temp[i], u)}, wind ${h.dir[i] == null ? '' : T.compass(h.dir[i])} ${T.wind(h.wind[i], u, false)}, gust ${T.wind(h.gust[i], u)}<br>3 h: snow ${T.snow(sum('snow'), u)}, rain ${T.water(sum('rain'), u)}`;
    };
    const out = () => { tip.hidden = true; cross.setAttribute('visibility', 'hidden'); };
    box.addEventListener('pointermove', move); box.addEventListener('pointerdown', move); box.addEventListener('pointerleave', out);
  }

  // the units button belongs to the app; redraw after it has changed state.units
  $('units').addEventListener('click', () => setTimeout(() => {
    ctx.refreshLegend(); draw(); drawStations();
    if (skiData) renderSki();
    if (shown) renderReport();
  }));
  let wide = innerWidth;
  addEventListener('resize', () => { if (innerWidth !== wide && shown?.d.weather) { wide = innerWidth; renderReport(); } });
}
