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
  const { map, maplibregl, esc, fmt } = ctx;
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = 'features/sky.css';
  document.head.append(link);

  const opt = (k, d) => (localStorage.getItem(k) ?? d) === '1';
  const s = { hz: null, on: false, pin: JSON.parse(localStorage.getItem('sky-pin') || 'null'), event: localStorage.getItem('sky-event') || 'sunset',
    curve3d: opt('sky-curve', '0'), trees: opt('sky-trees', '1'), shade: opt('sky-shade', '0'),
    day: isoDay(new Date()), t: new Date(), from: null, to: null, events: [], curve: null, spots: [] };
  let marker = null, timer = null;
  sDay = () => s.day;

  // ---------------------------------------------------------- the tab
  const tab = ctx.addTab({ id: 'sky', label: 'Sun & Moon', hidden: true, onShow: () => toggle(true), onHide: () => toggle(false) });
  tab.classList.add('sky-tab');
  tab.innerHTML = `<h2>Sun &amp; Moon</h2>
    <p class="sub">Pick what you want to watch. Tap the map or drag the pin to check a place; the best places in this map view are listed below.</p>
    <div class="sky-events">${Object.entries(EVENTS).map(([k, v]) => `<button type="button" data-event="${k}">${v[0]}</button>`).join('')}</div>
    <div class="sky-row"><input type="date" aria-label="Date" min="1900-01-01" max="2100-12-31"><button type="button" data-now>Today</button>
      <button type="button" data-play aria-label="Play the day">▶</button></div>
    <dl class="sky-key-times"></dl>
    <div class="sky-graph"><canvas aria-hidden="true"></canvas>
      <input type="range" min="0" max="1439" step="1" aria-label="Time of day">
      <output aria-live="polite"></output></div>
    <h3>Best places to watch it</h3>
    <ol class="sky-spots"></ol>
    <details class="sky-opts"><summary>Options</summary>
      <label><input type="checkbox" data-o="shade"> Shade the map where it is in view</label>
      <div class="sky-key" hidden><b>Skyline that way</b>${VIEW_KEY.map(([c, t]) => `<span><i style="background:${c}"></i>${t}</span>`).join('')}</div>
      <label><input type="checkbox" data-o="trees"> Count trees in the pin's times</label>
      <label><input type="checkbox" data-o="curve3d"> Lines follow Earth's curve</label>
      <p data-note></p>
    </details>`;
  const $t = q => tab.querySelector(q);
  const dateEl = $t('input[type=date]'), range = $t('input[type=range]'), out = $t('output'), canvas = $t('canvas'), timesEl = $t('.sky-key-times');
  const playBtn = $t('[data-play]'), spotsEl = $t('.sky-spots'), note = $t('[data-note]');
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
    const n = 144, span = s.to - s.from, body = EVENTS[s.event][2];
    s.curve = Array.from({ length: n + 1 }, (_, i) => { const t = new Date(+s.from + span * i / n), p = body(t, lat, lon); return [sun(t, lat, lon).alt, p.alt, skyline(p.az)]; });
    const season = leafOn(s.day) ? 'Leaves on: every tree blocks the view.' : 'Leaves off: you see through bare hardwoods within about 100 m; conifers and mixed woods block.';
    note.textContent = s.hz ? `${season} Pin times use the skyline from 10 m terrain${s.trees && s.hz.trees ? ' and lidar tree heights' : ''}. Places are ranked by how low the skyline is that way, trees included (a ledge sees over the trees below it), and a long walk from likely parking costs a little.`
      : `${season} No terrain model at the pin: its times are for a flat horizon.`;
    loadHorizon();
    range.max = Math.round(span / 60000) - 1;
    renderTimes();
  }
  const at = name => s.events.find(e => e.name === name), last = name => s.events.findLast(e => e.name === name);
  const main = () => at(EVENTS[s.event][1]);
  const ridge = () => (EVENTS[s.event][4] === 'first' ? at : last)(EVENTS[s.event][3]);
  /** Only what matters for the chosen event. */
  function renderTimes() {
    const p = phase(new Date(+s.from + 12 * 3600e3)), [lon, lat] = s.pin, e = main(), body = EVENTS[s.event][2];
    const row = (label, ev, why = '') => ev ? `<div><dt>${esc(label)}</dt><dd>${clock(ev.t)}${why ? ` <small>${esc(why)}</small>` : ''}</dd></div>` : '';
    const ridgeRow = label => s.hz ? (ridge() ? row(label, ridge(), 'from the pin') : `<div><dt>${esc(label)}</dt><dd><small>${s.event.startsWith('sun') ? 'no direct sun at the pin' : 'not in sight from the pin'}</small></dd></div>`) : '';
    const way = e ? `<div><dt>Toward</dt><dd>${Math.round(body(e.t, lat, lon).az)}° ${dir(body(e.t, lat, lon).az)}</dd></div>` : '';
    const moonRow = `<div><dt>Moon</dt><dd>${Math.round(p.lit * 100)}% lit <small>${esc(p.name.toLowerCase())}</small></dd></div>`;
    timesEl.innerHTML = {
      sunrise: () => row('Blue hour from', at('Civil dawn')) + row('Sunrise', e) + ridgeRow('Over the ridge') + row('Golden hour until', at('Golden hour ends')) + way,
      sunset: () => row('Golden hour from', at('Golden hour begins')) + ridgeRow('Behind the ridge') + row('Sunset', e) + row('Blue hour until', at('Civil dusk')) + way,
      moonrise: () => (e ? row('Moonrise', e) : '<div><dt>Moonrise</dt><dd><small>none this day</small></dd></div>') + ridgeRow('Over the ridge') + moonRow + way,
      moonset: () => (e ? row('Moonset', e) : '<div><dt>Moonset</dt><dd><small>none this day</small></dd></div>') + ridgeRow('Behind the ridge') + moonRow + way,
    }[s.event]();
  }

  // ---------------------------------------------------------- the graph: sky colour by time of day, the chosen body's height, the skyline that way
  function drawGraph() {
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = devicePixelRatio || 1;
    if (!w || !s.curve) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    const g = canvas.getContext('2d'), n = s.curve.length - 1, x = i => i / n * w, y = a => h / 2 - a / 90 * (h / 2 - 4);
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
    const sky = a => a >= 6 ? '#cfe3f5' : a >= RISE ? '#f8d58a' : a >= -4 ? '#f3b17a' : a >= -6 ? '#6f8fd0' : a >= -12 ? '#38508c' : a >= -18 ? '#22325e' : '#141c33';
    s.curve.forEach(([a], i) => { g.fillStyle = sky(a); g.fillRect(x(i), 0, w / n + 1, h); });
    if (s.hz) {
      g.fillStyle = 'rgba(28,34,42,.6)'; g.beginPath(); g.moveTo(0, h);
      s.curve.forEach((c, i) => g.lineTo(x(i), y(Math.max(c[2], 0)))); g.lineTo(w, h); g.closePath(); g.fill();
    }
    g.strokeStyle = EVENTS[s.event][5]; g.lineWidth = 2.5; g.beginPath();
    s.curve.forEach((c, i) => (i ? g.lineTo : g.moveTo).call(g, x(i), y(c[1]))); g.stroke();
    const tx = (s.t - s.from) / (s.to - s.from) * w;
    g.fillStyle = '#ffffff'; g.fillRect(tx - 1, 0, 2, h);
  }

  // ---------------------------------------------------------- the map: the pin's line toward the event, the body now, the best places
  const EMPTY = { type: 'FeatureCollection', features: [] };
  const style = () => {
    if (!s.on || map.getSource('sky')) return;
    map.addSource('sky', { type: 'geojson', data: EMPTY });
    map.addLayer({ id: 'sky-casing', type: 'line', source: 'sky', filter: ['==', ['geometry-type'], 'LineString'], layout: { 'line-cap': 'round' },
      paint: { 'line-color': 'rgba(20,24,28,.55)', 'line-width': ['case', ['get', 'thick'], 7, 4.5] } });
    map.addLayer({ id: 'sky-lines', type: 'line', source: 'sky', filter: ['==', ['geometry-type'], 'LineString'], layout: { 'line-cap': 'round' },
      paint: { 'line-color': ['get', 'color'], 'line-width': ['case', ['get', 'thick'], 4.5, 2.2], 'line-opacity': ['case', ['get', 'below'], .45, 1] } });
    map.addLayer({ id: 'sky-ends', type: 'circle', source: 'sky', filter: ['==', ['geometry-type'], 'Point'],
      paint: { 'circle-radius': ['case', ['get', 'spot'], 10, ['get', 'thick'], 4, 7], 'circle-color': ['get', 'color'], 'circle-stroke-color': '#fff', 'circle-stroke-width': ['case', ['get', 'spot'], 2, 1.5], 'circle-opacity': ['case', ['get', 'below'], .45, 1] } });
    map.addLayer({ id: 'sky-labels', type: 'symbol', source: 'sky', filter: ['==', ['geometry-type'], 'Point'],
      layout: { 'text-field': ['get', 'label'], 'text-font': ['Noto Sans Bold'], 'text-size': 12, 'text-offset': ['case', ['get', 'spot'], ['literal', [0, 0]], ['literal', [0, 1.2]]], 'text-anchor': ['case', ['get', 'spot'], 'center', 'top'], 'text-allow-overlap': true },
      paint: { 'text-color': '#ffffff', 'text-halo-color': ['case', ['get', 'spot'], 'rgba(0,0,0,0)', 'rgba(20,24,28,.85)'], 'text-halo-width': 1.6 } });
    viewUrl = null; showView();
    drawLines();
  };
  ctx.onStyle(style);

  function drawLines() {
    const src = map.getSource('sky');
    if (!src || !s.pin) return;
    const [lon, lat] = s.pin, c = map.getContainer(), [, , body, , , color] = EVENTS[s.event];   // body, colour: the chosen event's
    const metresPerPx = 40075016.686 * Math.cos(lat * Math.PI / 180) / (512 * 2 ** map.getZoom());
    const len = metresPerPx * .3 * Math.min(c.clientWidth, c.clientHeight);
    const features = [];
    const ray = (az, label, thick, below = false, k = 1, color = EVENTS[s.event][5]) => {
      // runs off the screen; the label stays in view. Curved: the great circle that starts at this bearing
      const end = destination(lon, lat, az, len * k), n = s.curve3d ? 64 : 1;
      const line = [s.pin, ...Array.from({ length: n }, (_, i) => destination(lon, lat, az, len * 12 * (i + 1) / n))];
      features.push({ type: 'Feature', properties: { color, thick, below }, geometry: { type: 'LineString', coordinates: line } },
        { type: 'Feature', properties: { color, thick, below, label }, geometry: { type: 'Point', coordinates: end } });
    };
    const e = main(), r = ridge();
    // all four on the pin, the chosen one thicker; labels at different lengths so they don't sit on each other
    Object.entries(EVENTS).forEach(([k, [name, almanac, b, , , col]], i) => {
      const ev = at(almanac);
      if (ev) ray(b(ev.t, lat, lon).az, `${name} ${clock(ev.t)}`, k === s.event, false, k === s.event ? .9 : .62 + i * .04, col);
    });
    if (r) ray(body(r.t, lat, lon).az, `${EVENTS[s.event][3].split(' ').slice(1).join(' ')} ${clock(r.t)}`, false, false, .68);
    const now = body(s.t, lat, lon), onTop = e && Math.abs(((now.az - body(e.t, lat, lon).az + 540) % 360) - 180) < 4;   // same way as the event: one label is enough
    ray(now.az, onTop ? '' : `${clock(s.t)} ${Math.round(now.alt)}°`, false, now.alt < RISE, 1.08);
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
    out.textContent = `${clock(s.t)} · sun ${Math.round(sn.alt)}° ${dir(sn.az)} · moon ${Math.round(mn.alt)}° ${dir(mn.az)}`;
    range.setAttribute('aria-valuetext', out.textContent);
  }
  function setTime(t) {
    s.t = new Date(Math.min(Math.max(+t, +s.from), +s.to - 60000));
    range.value = Math.round((s.t - s.from) / 60000);
    readout(); drawGraph(); drawLines();
  }
  /** The day, the event or the pin changed: times, lines, shading and the list follow. */
  function refresh(t = s.t) { computeDay(); setTime(t); showView(); findSpots(); }
  function setDay(day) {
    const mins = (s.t - s.from) / 60000;
    s.day = day; dateEl.value = day;
    refresh(+midnight(day) + (Number.isFinite(mins) ? mins : 720) * 60000);
  }
  function setEvent(k) {
    s.event = k; localStorage.setItem('sky-event', k);
    tab.querySelectorAll('[data-event]').forEach(b => b.setAttribute('aria-pressed', `${b.dataset.event === k}`));
    computeDay();
    const e = main();
    refresh(e ? e.t : s.t);   // jump to the moment itself
  }
  function movePin(lngLat) {
    s.pin = [+lngLat.lng.toFixed(5), +lngLat.lat.toFixed(5)];
    localStorage.setItem('sky-pin', JSON.stringify(s.pin));
    marker?.setLngLat(s.pin);
    computeDay(); setTime(s.t);
  }
  function play(go) {
    clearInterval(timer); timer = null;
    playBtn.textContent = go ? '❚❚' : '▶';
    playBtn.setAttribute('aria-label', go ? 'Pause' : 'Play the day');
    if (go) timer = setInterval(() => setTime(+s.t + 60000 * 6 >= +s.to ? s.from : +s.t + 60000 * 6), 60);
  }

  range.addEventListener('input', () => { play(false); setTime(+s.from + range.value * 60000); });
  const scrub = e => { const r = canvas.getBoundingClientRect(); play(false); setTime(+s.from + (e.clientX - r.left) / r.width * (s.to - s.from)); };
  canvas.addEventListener('pointerdown', e => { canvas.setPointerCapture(e.pointerId); scrub(e); });
  canvas.addEventListener('pointermove', e => canvas.hasPointerCapture(e.pointerId) && scrub(e));
  dateEl.addEventListener('change', () => dateEl.value && dateEl.checkValidity() && setDay(dateEl.value));
  $t('[data-now]').addEventListener('click', () => { play(false); s.day = isoDay(new Date()); dateEl.value = s.day; refresh(new Date()); });
  playBtn.addEventListener('click', () => play(!timer));
  tab.addEventListener('click', e => { const k = e.target.closest('[data-event]')?.dataset.event; if (k) setEvent(k); });
  tab.addEventListener('change', e => {
    const k = e.target.dataset?.o;
    if (!k) return;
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
  const graph = $t('.sky-graph'), dock = Object.assign(document.createElement('div'), { className: 'sky-dock' });
  function dockGraph(on) {   // on a computer the graph and time slider sit along the bottom of the map; on a phone they stay in the tab
    if (on && !ctx.PHONE.matches) { dock.append(graph); ctx.setDock(dock); requestAnimationFrame(drawGraph); }
    else if (dock.contains(graph)) { timesEl.after(graph); ctx.setDock(null); }
  }
  function toggle(on) {
    if (on === s.on) return;
    s.on = on;
    dockGraph(on);
    pill?.set('Sun & Moon', on);
    play(false);
    if (on) {
      if (!s.pin) { const c = map.getCenter(); s.pin = [+c.lng.toFixed(5), +c.lat.toFixed(5)]; }
      marker = new maplibregl.Marker({ color: '#e0533d', draggable: true }).setLngLat(s.pin).addTo(map);
      marker.on('dragend', () => movePin(marker.getLngLat()));
      style();
      s.day = isoDay(new Date()); dateEl.value = s.day;
      setEvent(s.event);
      if (!map.getBounds().contains(s.pin)) map.easeTo({ center: s.pin, duration: 600 });
    } else {
      marker?.remove(); marker = null;
      s.spots = []; dropView();
      for (const id of ['sky-labels', 'sky-ends', 'sky-lines', 'sky-casing']) if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource('sky')) map.removeSource('sky');
    }
  }
  const pill = ctx.addPill?.({ id: 'sky', label: 'Sun & Moon', icon: ICON, onClick: () => { if (ctx.currentTab() === 'sky') ctx.showTab('activities'); else { ctx.showTab('sky'); ctx.reveal?.(); } } });
}
