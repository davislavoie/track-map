// Sun & Moon: a tab in the panel. Pick sunrise, sunset, moonrise or moonset; see its times at the pin, a line toward it, and the best
// places in the map view to watch it (api/terrain/viewpoints: a low skyline that way, trees included, ledges count). All the sky maths
// is in the browser (_sky_math.js), so the time bar moves the lines at once. Times are Vermont time.
import { sun, moon, phase, dayAt, destination, crossings, RISE } from './_sky_math.js';

const TZ = 'America/New_York';
const ICON = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="9" cy="12" r="3.5"/><path d="M9 4.5v1.5M9 18v1.5M2.5 12H4M3.9 6.9l1 1M3.9 17.1l1-1M14.100 6.9l-1 1"/><path d="M15 9.200a4.500 4.500 0 1 0 6 6 5 5 0 0 1-6-6z"/></svg>';
// event: [button, the almanac event, body, the ridge event and which one of the day, colour]
const EVENTS = {
  sunrise: ['Sunrise', 'Sunrise', sun, 'Sun over ridge', 'first', '#f6c445'],
  sunset: ['Sunset', 'Sunset', sun, 'Sun behind ridge', 'last', '#ef6a2c'],
  moonrise: ['Moonrise', 'Moonrise', moon, 'Moon over ridge', 'first', '#8fc5ff'],
  moonset: ['Moonset', 'Moonset', moon, 'Moon behind ridge', 'last', '#5a7fd6'],
};
const VIEW_KEY = [['#c2185b', 'to the horizon'], ['#ef5a28', '1½°'], ['#f79c33', '3°'], ['#f8d64e', '5°']];   // terrain.py VIEW_CLASSES
const KIND = { ledge: 'Ledge', open: 'Open', trees: 'In the trees' };
const COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
const dir = az => COMPASS[Math.round(az / 22.5) % 16];

const fields = new Intl.DateTimeFormat('en-US', { timeZone: TZ, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric' });
const hour24 = new Intl.DateTimeFormat('en-US', { timeZone: TZ, hour: 'numeric', hourCycle: 'h23' });
const clock = t => t.toLocaleTimeString([], { timeZone: TZ, hour: 'numeric', minute: '2-digit' });
const isoDay = t => { const p = Object.fromEntries(fields.formatToParts(t).map(x => [x.type, x.value])); return `${p.year}-${p.month.padStart(2, '0')}-${p.day.padStart(2, '0')}`; };
/** Midnight in Vermont at the start of `day` (YYYY-MM-DD), as a Date. Daylight saving moves it, so ask the time zone. */
function midnight(day) {
  const [y, m, d] = day.split('-').map(Number), want = Date.UTC(y, m - 1, d);
  let t = want + 5 * 3600e3;
  for (let i = 0; i < 2; i++) {
    const p = Object.fromEntries(fields.formatToParts(new Date(t)).map(x => [x.type, +x.value]));
    t += want - Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute);
  }
  return new Date(t);
}
const nextDay = day => isoDay(new Date(+midnight(day) + 30 * 3600e3));
/** Leaves on in Vermont, roughly 20 May to 10 October: then every tree blocks; otherwise you see through nearby bare hardwoods. */
const leafOn = day => { const md = day.slice(5); return md >= '05-20' && md <= '10-10'; };
const leaf = () => `leaf=${leafOn(sDay()) ? 'on' : 'off'}`;
let sDay = () => isoDay(new Date());

export async function init(ctx) {
  const { map, maplibregl, esc, fmt, $ } = ctx;
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = 'features/sky.css';
  document.head.append(link);

  const opt = (k, d) => (localStorage.getItem(k) ?? d) === '1';
  const s = { hz: null, on: false, pin: null, event: localStorage.getItem('sky-event') || 'sunset',
    curve3d: opt('sky-curve', '0'), trees: opt('sky-trees', '1'), shade: opt('sky-shade', '0'),
    day: isoDay(new Date()), t: new Date(), from: null, to: null, events: [], curve: null, spots: [] };
  let marker = null, timer = null;
  sDay = () => s.day;

  // ---------------------------------------------------------- the tab
  const tab = ctx.addTab({ id: 'sky', label: 'Sun & Moon', hidden: true, onShow: () => toggle(true), onHide: () => toggle(false) });
  tab.classList.add('sky-tab');
  tab.innerHTML = `<h2>Sun &amp; Moon</h2>
    <p class="sub">Sun and moon at the pin. Tap the map or drag the pin to move it; drag the graph at the bottom to change the time, ⌃ makes it bigger.</p>
    <h3>Best places to watch the <select data-watch aria-label="Watch what">${Object.entries(EVENTS).map(([k, v]) => `<option value="${k}">${v[0].toLowerCase()}</option>`).join('')}</select></h3>
    <ol class="sky-spots"></ol>
    <details class="sky-opts"><summary>Options</summary>
      <label><input type="checkbox" data-o="shade"> Shade the map where it is in view</label>
      <div class="sky-key" hidden><b>Skyline that way</b>${VIEW_KEY.map(([c, t]) => `<span><i style="background:${c}"></i>${t}</span>`).join('')}</div>
      <label><input type="checkbox" data-o="trees"> Count trees in the pin's times</label>
      <label><input type="checkbox" data-o="curve3d"> Lines follow Earth's curve</label>
      <p data-note></p>
    </details>`;
  const $t = q => tab.querySelector(q);
  // the strip along the bottom of the map: the day, the time, and a graph you drag under a fixed line (like a photo planner)
  const dock = Object.assign(document.createElement('div'), { className: 'sky-dock' });
  dock.innerHTML = `<div class="sky-row"><input type="date" aria-label="Date" min="1900-01-01" max="2100-12-31"><button type="button" data-now>Now</button>
      <button type="button" data-play aria-label="Play the day">▶</button><output aria-live="polite"></output>
      <button type="button" class="sky-more" data-more aria-label="Bigger graph" aria-expanded="false">⌃</button></div>
    <canvas tabindex="0" aria-label="Time of day: drag left or right, or use the arrow keys"></canvas>`;
  const dateEl = dock.querySelector('input[type=date]'), out = dock.querySelector('output'), canvas = dock.querySelector('canvas');
  const playBtn = dock.querySelector('[data-play]'), spotsEl = $t('.sky-spots'), note = $t('[data-note]'), watchEl = $t('[data-watch]');
  for (const el of tab.querySelectorAll('[data-o]')) el.checked = s[el.dataset.o];

  // ---------------------------------------------------------- the skyline around the pin (api/terrain/horizon), when the terrain model covers it
  let hzFor = null;
  async function loadHorizon() {
    const key = `${s.pin.join()} ${leaf()}`;
    if (hzFor === key) return;
    hzFor = key; s.hz = null;
    try {
      const [lon, lat] = s.pin, hz = await ctx.json(`api/terrain/horizon?lat=${lat}&lon=${lon}&${leaf()}`);
      if (hzFor === key) { s.hz = hz; computeDay(); setTime(s.t); }
    } catch { /* outside the terrain data, or not built: flat horizon */ }
  }
  /** Skyline height in degrees toward compass az, or 0 (flat) where the model has no answer (it covers the sun's directions, 50-310). */
  function skyline(az) {
    const h = s.hz, deg = h && ((s.trees && h.trees) || h.deg), f = h && (az - h.az0) / h.step;
    if (!h || f < 0 || f > deg.length - 1) return 0;
    const i = Math.min(Math.floor(f), deg.length - 2), u = f - i;
    return deg[i] * (1 - u) + deg[i + 1] * u;
  }
  /** When the top edge of the sun or moon comes over the skyline, and goes behind it. */
  function ridgeEvents(lat, lon) {
    if (!s.hz) return [];
    const out = [];
    for (const [body, Name] of [[sun, 'Sun'], [moon, 'Moon']]) {
      const clear = t => { const p = body(t, lat, lon); return p.alt + .27 - skyline(p.az); };   // .27: half the disc
      for (const c of crossings(clear, 0, s.from, s.to, 300000)) out.push({ t: c.t, name: `${Name} ${c.up ? 'over' : 'behind'} ridge`, up: c.up });
    }
    return out;
  }

  // ---------------------------------------------------------- the day
  function computeDay() {
    const [lon, lat] = s.pin;
    s.from = midnight(s.day); s.to = midnight(nextDay(s.day));
    s.events = [...dayAt(lat, lon, s.from, s.to), ...ridgeEvents(lat, lon)].sort((a, b) => a.t - b.t);
    const season = leafOn(s.day) ? 'Leaves on: every tree blocks the view.' : 'Leaves off: you see through bare hardwoods within about ${ctx.state.units === 'imperial' ? '300 ft' : '100 m'}; conifers and mixed woods block.';
    note.textContent = s.hz ? `${season} Pin times use the skyline from ${ctx.state.units === 'imperial' ? '33 ft' : '10 m'} terrain${s.trees && s.hz.trees ? ' and lidar tree heights' : ''}. Places are ranked by how low the skyline is that way, trees included (a ledge sees over the trees below it), and a long walk from likely parking costs a little.`
      : `${season} No terrain model at the pin: its times are for a flat horizon.`;
    loadHorizon();
  }
  const at = name => s.events.find(e => e.name === name), last = name => s.events.findLast(e => e.name === name);
  const main = () => at(EVENTS[s.event][1]);
  const ridge = () => (EVENTS[s.event][4] === 'first' ? at : last)(EVENTS[s.event][3]);
  // ---------------------------------------------------------- the graph: 24 hours around the chosen time, which stays in the middle
  const SPAN = 24 * 3600e3, SUN = '#f6c445', MOON = '#8fd3ff';
  function drawGraph() {
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = devicePixelRatio || 1;
    if (!w || !s.pin) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    const [lon, lat] = s.pin, t0 = +s.t - SPAN / 2, n = 192, g = canvas.getContext('2d');
    const x = t => (t - t0) / SPAN * w, top = 4, base = h - 16, y = a => top + (base - top) * (1 - (Math.max(-60, Math.min(60, a)) + 60) / 120);
    const pts = Array.from({ length: n + 1 }, (_, i) => { const t = t0 + SPAN * i / n, sp = sun(t, lat, lon); return [t, sp.alt, moon(t, lat, lon).alt, sp.az]; });
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
    const sky = a => a >= 6 ? '#bfe3f7' : a >= RISE ? '#f8d58a' : a >= -4 ? '#f08a4b' : a >= -6 ? '#4f73d6' : a >= -12 ? '#2c47a6' : a >= -18 ? '#1d2f78' : '#141c4a';
    pts.forEach(([t, a]) => { g.fillStyle = sky(a); g.fillRect(x(t), 0, w / n + 1, base); });
    if (s.hz) {   // the skyline toward the sun
      g.fillStyle = 'rgba(20,26,34,.45)'; g.beginPath(); g.moveTo(0, base);
      pts.forEach(([t, , , az]) => g.lineTo(x(t), y(Math.max(skyline(az), 0)))); g.lineTo(w, base); g.closePath(); g.fill();
    }
    g.strokeStyle = 'rgba(255,255,255,.75)'; g.lineWidth = 1; g.beginPath(); g.moveTo(0, y(0)); g.lineTo(w, y(0)); g.stroke();   // horizon
    for (const [k, c] of [[2, MOON], [1, SUN]]) {
      g.strokeStyle = 'rgba(0,0,0,.35)'; g.lineWidth = 4.5; g.beginPath(); pts.forEach((p, i) => (i ? g.lineTo : g.moveTo).call(g, x(p[0]), y(p[k]))); g.stroke();
      g.strokeStyle = c; g.lineWidth = 2.5; g.beginPath(); pts.forEach((p, i) => (i ? g.lineTo : g.moveTo).call(g, x(p[0]), y(p[k]))); g.stroke();
    }
    g.fillStyle = 'rgba(10,14,22,.82)'; g.fillRect(0, base, w, h - base);   // the hour scale
    g.fillStyle = '#e8edf5'; g.font = '600 10px system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
    for (let t = Math.ceil(t0 / 3600e3) * 3600e3; t < t0 + SPAN; t += 3600e3) {   // every 3 hours of Vermont's clock
      if (+hour24.format(t) % 3) continue;
      g.fillRect(x(t), base - 3, 1, 3);
      g.fillText(new Date(t).toLocaleTimeString([], { timeZone: TZ, hour: 'numeric' }).replace(' ', '').toLowerCase(), x(t), base + 8);
    }
    const big = dock.classList.contains('big');
    if (big) {   // altitude marks
      g.textAlign = 'left'; g.font = '600 10px system-ui, sans-serif';
      for (const a of [45, -45]) { g.fillStyle = 'rgba(255,255,255,.35)'; g.fillRect(0, y(a), w, .5); g.fillStyle = '#fff'; g.fillText(`${a}°`, 4, y(a) - 6); }
    }
    // where each comes up and goes down in this window: a dot on the horizon; on the big graph its time, sun above, moon below
    const placed = [];
    for (const [b, c, name] of [[sun, SUN, 'Sun'], [moon, MOON, 'Moon']]) {
      for (const k of crossings(t => b(t, lat, lon, true).alt, RISE, t0, t0 + SPAN)) {
        const px = x(+k.t), py = y(0);
        g.fillStyle = c; g.strokeStyle = 'rgba(0,0,0,.6)'; g.lineWidth = 1.5; g.beginPath(); g.arc(px, py, big ? 5 : 3.5, 0, 7); g.fill(); g.stroke();
        if (big) {
          g.font = '700 11px system-ui, sans-serif'; g.textAlign = 'center'; g.lineWidth = 3; g.lineJoin = 'round'; g.strokeStyle = 'rgba(10,14,22,.8)';
          const label = `${name}${k.up ? 'rise' : 'set'} ${clock(k.t)}`, tw = g.measureText(label).width, up = b === sun;
          const lx = Math.min(Math.max(px, tw / 2 + 4), w - tw / 2 - 4);
          let ly = py + (up ? -14 : 18);
          while (placed.some(q => Math.abs(q.x - lx) < (q.w + tw) / 2 + 6 && Math.abs(q.y - ly) < 14)) ly += up ? -15 : 15;   // step away from a neighbour
          placed.push({ x: lx, y: ly, w: tw });
          g.strokeText(label, lx, ly); g.fillStyle = '#fff'; g.fillText(label, lx, ly);
        }
      }
    }
    const mid = w / 2;
    g.fillStyle = '#ffffff'; g.fillRect(mid - 1, 0, 2, base);
    const sNow = sun(s.t, lat, lon).alt, mNow = moon(s.t, lat, lon).alt;
    for (const [a, c] of [[mNow, MOON], [sNow, SUN]]) { g.fillStyle = c; g.strokeStyle = '#fff'; g.lineWidth = 2; g.beginPath(); g.arc(mid, y(a), 6, 0, 7); g.fill(); g.stroke(); }
  }

  // ---------------------------------------------------------- the map: the pin's line toward the event, the body now, the best places
  const EMPTY = { type: 'FeatureCollection', features: [] };
  const style = () => {
    if (!s.on || map.getSource('sky')) return;
    map.addSource('sky', { type: 'geojson', data: EMPTY });
    map.addLayer({ id: 'sky-casing', type: 'line', source: 'sky', filter: ['==', ['geometry-type'], 'LineString'], layout: { 'line-cap': 'round' },
      paint: { 'line-color': 'rgba(20,24,28,.55)', 'line-width': ['case', ['to-boolean', ['get', 'thick']], 7, 4.5] } });
    map.addLayer({ id: 'sky-lines', type: 'line', source: 'sky', filter: ['==', ['geometry-type'], 'LineString'], layout: { 'line-cap': 'round' },
      paint: { 'line-color': ['get', 'color'], 'line-width': ['case', ['to-boolean', ['get', 'thick']], 4.5, 2.2], 'line-opacity': ['case', ['to-boolean', ['get', 'below']], .45, 1] } });
    map.addLayer({ id: 'sky-ends', type: 'circle', source: 'sky', filter: ['==', ['geometry-type'], 'Point'],
      paint: { 'circle-radius': ['case', ['to-boolean', ['get', 'spot']], 10, ['to-boolean', ['get', 'thick']], 4, 7], 'circle-color': ['get', 'color'], 'circle-stroke-color': '#fff', 'circle-stroke-width': ['case', ['to-boolean', ['get', 'spot']], 2, 1.5], 'circle-opacity': ['case', ['to-boolean', ['get', 'below']], .45, 1] } });
    map.addLayer({ id: 'sky-labels', type: 'symbol', source: 'sky', filter: ['==', ['geometry-type'], 'Point'],
      layout: { 'text-field': ['get', 'label'], 'text-font': ['Noto Sans Bold'], 'text-size': 12, 'text-offset': ['case', ['to-boolean', ['get', 'spot']], ['literal', [0, 0]], ['literal', [0, 1.2]]], 'text-anchor': ['case', ['to-boolean', ['get', 'spot']], 'center', 'top'], 'text-allow-overlap': true },
      paint: { 'text-color': '#ffffff', 'text-halo-color': ['case', ['to-boolean', ['get', 'spot']], 'rgba(0,0,0,0)', 'rgba(20,24,28,.85)'], 'text-halo-width': 1.6 } });
    viewUrl = null; showView();
    drawLines();
  };
  ctx.onStyle(style);

  function drawLines() {
    const src = map.getSource('sky');
    if (!src || !s.pin) return;
    const [lon, lat] = s.pin, c = map.getContainer();
    const metresPerPx = 40075016.686 * Math.cos(lat * Math.PI / 180) / (512 * 2 ** map.getZoom());
    const len = metresPerPx * .3 * Math.min(c.clientWidth, c.clientHeight);
    const features = [];
    const ray = (az, label, thick, below, k, color) => {
      // runs off the screen; the label stays in view. Curved: the great circle that starts at this bearing
      const end = destination(lon, lat, az, len * k), n = s.curve3d ? 64 : 1;
      const line = [s.pin, ...Array.from({ length: n }, (_, i) => destination(lon, lat, az, len * 12 * (i + 1) / n))];
      features.push({ type: 'Feature', properties: { color, thick, below }, geometry: { type: 'LineString', coordinates: line } },
        { type: 'Feature', properties: { color, thick, below, label }, geometry: { type: 'Point', coordinates: end } });
    };
    // every rise and set as a thin line; the sun and the moon now as thick ones (faded when below the horizon)
    Object.values(EVENTS).forEach(([name, almanac, b, , , col], i) => {
      const ev = at(almanac);
      if (ev) ray(b(ev.t, lat, lon).az, `${name} ${clock(ev.t)}`, false, false, .62 + i * .05, col);
    });
    for (const [b, name, col, k] of [[moon, 'Moon', MOON, 1.02], [sun, 'Sun', SUN, 1.12]]) {
      const now = b(s.t, lat, lon);
      ray(now.az, `${name} ${Math.round(now.alt)}°`, true, now.alt < RISE, k, col);
    }
    s.spots.forEach((p, i) => features.push({ type: 'Feature', properties: { color: '#c2185b', spot: true, thick: false, below: false, label: `${i + 1}` }, geometry: { type: 'Point', coordinates: [p.lon, p.lat] } }));
    src.setData({ type: 'FeatureCollection', features });
  }

  // ---------------------------------------------------------- where it is in view: shading (optional) and the best places (api/terrain/*)
  let info = null, viewUrl = null, asked = 0, moved = null;
  const eventAz = () => { const e = main(), [lon, lat] = s.pin; return e ? EVENTS[s.event][2](e.t, lat, lon).az : null; };
  function dropView() {
    if (map.getLayer('sky-view')) map.removeLayer('sky-view');
    if (map.getSource('sky-view')) map.removeSource('sky-view');
    viewUrl = null;
  }
  async function showView() {
    $t('.sky-key').hidden = !s.shade;
    if (!s.on || !s.shade) return dropView();
    info ??= await ctx.json('api/terrain/info').catch(() => null);
    const az = eventAz();
    if (!s.on || !s.shade || !info?.version || az == null) return dropView();
    const url = `${new URL('api/terrain/view/', document.baseURI).href}${Math.round(az / 2) * 2 % 360}/{z}/{x}/{y}.png?v=${info.version}&${leaf()}`;   // tiles are cached per 2 degrees and season
    if (url === viewUrl && map.getSource('sky-view')) return;
    if (map.getSource('sky-view')) map.getSource('sky-view').setTiles([url]);
    else {
      map.addSource('sky-view', { type: 'raster', tiles: [url], tileSize: 256, minzoom: 10, maxzoom: 15, bounds: info.bounds, attribution: esc(info.attribution) });
      map.addLayer({ id: 'sky-view', type: 'raster', source: 'sky-view', paint: { 'raster-opacity': .75, 'raster-fade-duration': 0, 'raster-resampling': 'nearest' } }, ctx.belowTracks());
    }
    viewUrl = url;
  }
  async function findSpots() {
    if (!s.on) return;
    const az = eventAz(), b = map.getBounds(), me = ++asked;
    if (az == null) { s.spots = []; spotsEl.innerHTML = `<li class="sky-msg">No ${EVENTS[s.event][0].toLowerCase()} this day.</li>`; return drawLines(); }
    if (map.getZoom() < 9.5) { s.spots = []; spotsEl.innerHTML = '<li class="sky-msg">Zoom in to an area about 30 miles across to find places.</li>'; return drawLines(); }
    spotsEl.innerHTML = '<li class="sky-msg">Looking…</li>';
    try {
      const r = await ctx.json(`api/terrain/viewpoints?az=${az.toFixed(1)}&w=${b.getWest()}&s=${b.getSouth()}&e=${b.getEast()}&n=${b.getNorth()}&limit=10&${leaf()}`);
      if (me !== asked) return;
      s.spots = r.spots;
      spotsEl.innerHTML = r.spots.length ? r.spots.map((p, i) => `<li><button type="button" data-spot="${i}"><b>${i + 1}</b>
          <span>${esc(KIND[p.kind] || 'Spot')} · ${esc(fmt.elev(p.elevation_m))}<small>skyline ${p.skyline_deg}°${p.kind === 'ledge' ? ` · ${esc(fmt.elev(p.drop_m))} drop in front` : ''}${p.parking_m != null ? ` · ${esc(fmt.dist(p.parking_m))} from parking` : ''}</small></span></button></li>`).join('')
        : '<li class="sky-msg">No clear view that way in this map view. Zoom out or move the map.</li>';
    } catch (e) { if (me === asked) { s.spots = []; spotsEl.innerHTML = `<li class="sky-msg">${esc(e.message)}</li>`; } }
    drawLines();
  }
  map.on('moveend', () => { if (s.on) { clearTimeout(moved); moved = setTimeout(findSpots, 600); } });

  // ---------------------------------------------------------- the chosen time
  function readout() {
    const [lon, lat] = s.pin, sn = sun(s.t, lat, lon), mn = moon(s.t, lat, lon);
    out.innerHTML = `<b>${clock(s.t)}</b> <span>sun ${Math.round(sn.alt)}° ${dir(sn.az)} · moon ${Math.round(mn.alt)}° ${dir(mn.az)}</span>`;
    canvas.setAttribute('aria-valuetext', out.textContent);
  }
  let dayMoved = null;
  function setTime(t) {
    s.t = new Date(+t);
    const day = isoDay(s.t);
    if (day !== s.day) {   // dragged past midnight: that day's times, and its places a moment later
      s.day = day; dateEl.value = day; computeDay();
      clearTimeout(dayMoved); dayMoved = setTimeout(() => { showView(); findSpots(); }, 500);
    }
    readout(); drawGraph(); drawLines();
  }
  /** The day, the event or the pin changed: times, lines, shading and the list follow. */
  function refresh(t = s.t) { computeDay(); setTime(t); showView(); findSpots(); }
  function setDay(day) {
    const mins = (s.t - s.from) / 60000;
    s.day = day; dateEl.value = day;
    refresh(+midnight(day) + (Number.isFinite(mins) ? mins : 720) * 60000);
  }
  function setEvent(k) {   // what the shading and the best places are for
    s.event = k; localStorage.setItem('sky-event', k); watchEl.value = k;
    showView(); findSpots();
  }
  function movePin(lngLat) {
    s.pin = [+lngLat.lng.toFixed(5), +lngLat.lat.toFixed(5)];
    marker?.setLngLat(s.pin);
    computeDay(); setTime(s.t);
  }
  function play(go) {
    clearInterval(timer); timer = null;
    playBtn.textContent = go ? '❚❚' : '▶';
    playBtn.setAttribute('aria-label', go ? 'Pause' : 'Play the day');
    if (go) timer = setInterval(() => setTime(+s.t + 60000 * 6), 60);
  }

  let drag = null;
  canvas.addEventListener('pointerdown', e => { canvas.setPointerCapture(e.pointerId); play(false); drag = { x: e.clientX, t: +s.t }; });
  canvas.addEventListener('pointermove', e => { if (drag && canvas.hasPointerCapture(e.pointerId)) setTime(drag.t - (e.clientX - drag.x) / canvas.clientWidth * SPAN); });
  canvas.addEventListener('pointerup', () => { drag = null; });
  canvas.addEventListener('keydown', e => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (step) { e.preventDefault(); play(false); setTime(+s.t + step * (e.shiftKey ? 3600e3 : 600e3)); }
  });
  dock.querySelector('[data-more]').addEventListener('click', e => {   // a taller graph: altitude marks and the rise and set times on it
    e.currentTarget.setAttribute('aria-expanded', `${dock.classList.toggle('big')}`);
    requestAnimationFrame(drawGraph);
  });
  dateEl.addEventListener('change', () => dateEl.value && dateEl.checkValidity() && setDay(dateEl.value));
  dock.querySelector('[data-now]').addEventListener('click', () => { play(false); s.day = isoDay(new Date()); dateEl.value = s.day; refresh(new Date()); });
  playBtn.addEventListener('click', () => play(!timer));
  watchEl.addEventListener('change', () => setEvent(watchEl.value));
  tab.addEventListener('change', e => {
    const k = e.target.dataset?.o;
    if (!k || e.target === watchEl) return;
    s[k] = e.target.checked;
    localStorage.setItem({ curve3d: 'sky-curve', trees: 'sky-trees', shade: 'sky-shade' }[k], s[k] ? '1' : '0');
    if (k === 'shade') showView(); else if (k === 'trees') { computeDay(); setTime(s.t); } else drawLines();
  });
  spotsEl.addEventListener('click', e => {
    const p = s.spots[e.target.closest('[data-spot]')?.dataset.spot];
    if (!p) return;
    movePin({ lng: p.lon, lat: p.lat });
    map.easeTo({ center: [p.lon, p.lat], zoom: Math.max(map.getZoom(), 14) });
  });
  addEventListener('resize', () => s.on && drawGraph());
  map.on('zoom', () => s.on && drawLines());
  ctx.onMapClick(e => { if (!s.on) return false; movePin(e.lngLat); return true; });

  // ---------------------------------------------------------- on while the tab is open
  // Computer: the strip along the bottom of the map. Phone: the top of the bottom panel, under its grab bar, so the two are one card;
  // the panel's down height follows the strip, and pulling it up shows the best places.
  const root = document.documentElement, fit = new ResizeObserver(() => root.style.setProperty('--down-h', `${$('handle').offsetHeight + dock.offsetHeight}px`));
  function dockGraph(on) {
    const phone = ctx.PHONE.matches;
    ctx.setDock(on && !phone ? dock : null, 'sky');
    document.body.classList.toggle('sky-card', on && phone);
    if (on && phone) { $('handle').after(dock); fit.observe(dock); ctx.setSheet?.('down'); }
    else { fit.disconnect(); root.style.removeProperty('--down-h'); if (dock.parentNode === $('panel')) { dock.remove(); ctx.setSheet?.('peek'); } }
    if (on) requestAnimationFrame(drawGraph);
    dock.querySelector('[data-more]').setAttribute('aria-expanded', `${dock.classList.contains('big')}`);
  }
  function toggle(on) {
    if (on === s.on) return;
    s.on = on;
    dockGraph(on);
    pill?.set('Sun & Moon', on);
    play(false);
    if (on) {
      const c = map.getCenter().wrap(); s.pin = [+c.lng.toFixed(5), +c.lat.toFixed(5)];   // always where you are looking
      marker = new maplibregl.Marker({ color: '#e0533d', draggable: true }).setLngLat(s.pin).addTo(map);
      marker.on('dragend', () => movePin(marker.getLngLat()));
      style();
      s.day = isoDay(new Date()); dateEl.value = s.day;
      watchEl.value = s.event;
      refresh(new Date());
    } else {
      marker?.remove(); marker = null;
      s.spots = []; dropView();
      for (const id of ['sky-labels', 'sky-ends', 'sky-lines', 'sky-casing']) if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource('sky')) map.removeSource('sky');
    }
  }
  // Escape closes it, as it does Map settings; not while typing a date, nor when Escape is closing something on top (a menu, settings, a card)
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || !s.on || e.target.closest?.('input, select, textarea') || document.querySelector('.maplibregl-popup, .pill-menu:not([hidden])')
      || document.getElementById('settings')?.hidden === false) return;
    ctx.showTab(ctx.HOME);
  });
  const pill = ctx.addPill?.({ id: 'sky', label: 'Sun & Moon', icon: ICON, onClick: () => { if (ctx.currentTab() === 'sky') ctx.showTab(ctx.HOME); else { ctx.showTab('sky'); ctx.reveal?.(); } } });
}
