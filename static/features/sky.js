// Sun & Moon: drop a pin, see which way the sun and moon rise and set from there, and scrub through the day.
// Lines start at the pin: thick for rise and set, thin for where each one is at the chosen time. All worked out in the browser
// (_sky_math.js), so the time bar moves the lines at once. Times are Vermont time.
// Views: colours the map where the skyline toward the sunrise, sunset, moonrise or moonset is low, trees included (api/terrain/view),
// and finds the best of those spots in the map you can see.
import { sun, moon, phase, dayAt, destination, crossings, RISE } from './_sky_math.js';

const TZ = 'America/New_York';
const COLORS = { sunrise: '#f6c445', sunset: '#ef6a2c', sun: '#ffb020', moonrise: '#8fc5ff', moonset: '#5a7fd6', moon: '#dbe9ff', spot: '#c2185b' };
// view: [event that sets the bearing (none: the chosen time), body, menu label]
const VIEWS = { sunrise: ['Sunrise', sun, 'Sunrise views'], sunset: ['Sunset', sun, 'Sunset views'], moonrise: ['Moonrise', moon, 'Moonrise views'],
  moonset: ['Moonset', moon, 'Moonset views'], sun: [null, sun, 'Sun at the chosen time'], moon: [null, moon, 'Moon at the chosen time'] };
const VIEW_KEY = [['#c2185b', 'to the horizon (½° or less)'], ['#ef5a28', '1½°'], ['#f79c33', '3°'], ['#f8d64e', '5°']];   // app/features/terrain.py VIEW_CLASSES
const ICON = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="9" cy="12" r="3.5"/><path d="M9 4.5v1.5M9 18v1.5M2.5 12H4M3.9 6.9l1 1M3.9 17.1l1-1M14.100 6.9l-1 1"/><path d="M15 9.200a4.500 4.500 0 1 0 6 6 5 5 0 0 1-6-6z"/></svg>';
const COMPASS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
const dir = az => COMPASS[Math.round(az / 45) % 8];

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

export async function init(ctx) {
  const { map, maplibregl, esc, PHONE, $, fmt } = ctx;
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = 'features/sky.css';
  document.head.append(link);

  const saved = JSON.parse(localStorage.getItem('sky-pin') || 'null');
  const s = { hz: null, on: false, curve3d: localStorage.getItem('sky-curve') === '1', trees: localStorage.getItem('sky-trees') !== '0', pin: saved || null,
    day: isoDay(new Date()), t: new Date(), from: null, to: null, events: [], curve: null, view: null, viewUrl: null, spots: [] };
  let marker = null, timer = null;

  // ---------------------------------------------------------- the bar
  const bar = document.createElement('div');
  bar.className = 'skybar';
  bar.innerHTML = `<div class="sky-row">
      <input type="date" aria-label="Date" min="1900-01-01" max="2100-12-31">
      <button type="button" data-now>Now</button>
      <button type="button" data-play aria-label="Play the day">▶</button>
      <output aria-live="polite"></output>
      <button type="button" class="sky-x" data-close aria-label="Close Sun & Moon">✕</button>
    </div>
    <canvas height="70" aria-hidden="true"></canvas>
    <input type="range" min="0" max="1439" step="1" aria-label="Time of day">
    <div class="sky-times"></div>
    <label class="sky-opt"><input type="checkbox" data-curve> Follow Earth's curve <small>(lines bend on the flat map; matters over long distances)</small></label>
    <label class="sky-opt"><input type="checkbox" data-trees> Count trees <small>(lidar tree heights; ridge times then mean over the trees)</small></label>
    <div class="sky-view" hidden>
      <div class="sky-row"><b data-vtitle></b><span data-vaz></span><button type="button" data-find>Find the best spots</button><button type="button" class="sky-x" data-voff aria-label="Hide views">✕</button></div>
      <div class="sky-key"><b>Skyline that way</b>${VIEW_KEY.map(([c, t]) => `<span><i style="background:${c}"></i>${t}</span>`).join('')}</div>
      <ol class="sky-spots"></ol>
      <p>From 10 m terrain and leaf-off lidar tree heights: you may see through bare hardwoods, and gaps under about 10 m may not show. Tap a spot for its times.</p>
    </div>
    <p data-note></p>`;
  const [dateEl, range] = bar.querySelectorAll('input'), out = bar.querySelector('output'), canvas = bar.querySelector('canvas');
  const timesEl = bar.querySelector('.sky-times'), playBtn = bar.querySelector('[data-play]'), note = bar.querySelector('[data-note]');
  const viewBox = bar.querySelector('.sky-view'), vaz = bar.querySelector('[data-vaz]'), spotsEl = bar.querySelector('.sky-spots');

  // ---------------------------------------------------------- the skyline around the pin (api/terrain/horizon), when the terrain model covers it
  let hzFor = null;
  async function loadHorizon() {
    const key = s.pin.join();
    if (hzFor === key) return;
    hzFor = key; s.hz = null;
    try {
      const [lon, lat] = s.pin, hz = await ctx.json(`api/terrain/horizon?lat=${lat}&lon=${lon}`);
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
      for (const c of crossings(clear, 0, s.from, s.to, 300000)) out.push({ t: c.t, name: `${Name} ${c.up ? 'over' : 'behind'} ridge`, body: Name.toLowerCase(), up: c.up, ridge: true });
    }
    return out;
  }

  // ---------------------------------------------------------- the day: events, curves for the graph
  function computeDay() {
    const [lon, lat] = s.pin;
    s.from = midnight(s.day); s.to = midnight(nextDay(s.day));
    s.events = [...dayAt(lat, lon, s.from, s.to), ...ridgeEvents(lat, lon)].sort((a, b) => a.t - b.t);
    const n = 144, span = s.to - s.from;
    s.curve = Array.from({ length: n + 1 }, (_, i) => { const t = new Date(+s.from + span * i / n), p = sun(t, lat, lon); return [p.alt, moon(t, lat, lon).alt, skyline(p.az)]; });
    note.textContent = s.hz ? `Ridge times use the skyline from a 10 m terrain model${s.trees && s.hz.trees ? ' and lidar tree heights' : ': bare ground, no trees'}. Drag the pin, or tap the map to move it.`
      : 'Flat horizon here (no terrain model): behind a ridge the sun rises later and sets earlier. Drag the pin, or tap the map to move it.';
    loadHorizon();
    range.max = Math.round(span / 60000) - 1;
    renderTimes();
  }
  const at = name => s.events.find(e => e.name === name), last = name => s.events.findLast(e => e.name === name);
  function renderTimes() {
    const p = phase(new Date(+s.from + 12 * 3600e3));
    const item = (label, e, cls = '', none = '—') => `<span class="${cls}"><b>${esc(label)}</b>${e ? clock(e.t) : none}</span>`;
    const sunUp = s.curve?.some(c => c[0] + .27 > c[2]), never = sunUp ? '—' : 'no direct sun';
    timesEl.innerHTML = [
      item('First light', at('Astronomical dawn'), 'x'), item('Blue hour', at('Civil dawn'), 'blue x'), item('Sunrise', at('Sunrise'), 'rise'), ...(s.hz ? [item('Over the ridge', at('Sun over ridge'), 'rise', never)] : []),
      item('Golden until', at('Golden hour ends'), 'gold'), item('Golden from', at('Golden hour begins'), 'gold'), ...(s.hz ? [item('Behind the ridge', last('Sun behind ridge'), 'set', never)] : []), item('Sunset', at('Sunset'), 'set'),
      item('Blue until', at('Civil dusk'), 'blue x'), item('Dark', at('Astronomical dusk'), 'x'),
      item('Moonrise', at('Moonrise'), 'mrise'), ...(s.hz ? [item('Moon over ridge', at('Moon over ridge'), 'mrise x')] : []),
      item('Moonset', at('Moonset'), 'mset'), ...(s.hz ? [item('Moon behind ridge', last('Moon behind ridge'), 'mset x')] : []),
      `<span class="moon"><b>${esc(p.name)}</b>${Math.round(p.lit * 100)}% lit</span>`,
      `<button type="button" class="sky-more">${bar.classList.contains('all') ? 'Fewer' : 'More'} times</button>`,   // phones show the main times only
    ].join('');
  }

  // ---------------------------------------------------------- the graph: sky colour by time of day, sun and moon heights
  function drawGraph() {
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = devicePixelRatio || 1;
    if (!w || !s.curve) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    const g = canvas.getContext('2d'), n = s.curve.length - 1, x = i => i / n * w, y = a => h / 2 - a / 90 * (h / 2 - 4);
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
    const sky = a => a >= 6 ? '#cfe3f5' : a >= RISE ? '#f8d58a' : a >= -4 ? '#f3b17a' : a >= -6 ? '#6f8fd0' : a >= -12 ? '#38508c' : a >= -18 ? '#22325e' : '#141c33';
    s.curve.forEach(([a], i) => { g.fillStyle = sky(a); g.fillRect(x(i), 0, w / n + 1, h); });
    g.strokeStyle = 'rgba(255,255,255,.7)'; g.lineWidth = 1; g.beginPath(); g.moveTo(0, y(0)); g.lineTo(w, y(0)); g.stroke();   // horizon
    if (s.hz) {   // the skyline in the sun's direction: where the sun curve dips into it, the sun is behind the ridge
      g.fillStyle = 'rgba(28,34,42,.6)'; g.beginPath(); g.moveTo(0, h);
      s.curve.forEach((c, i) => g.lineTo(x(i), y(Math.max(c[2], 0)))); g.lineTo(w, h); g.closePath(); g.fill();
    }
    const line = (k, color, dash) => { g.strokeStyle = color; g.lineWidth = 2.5; g.setLineDash(dash); g.beginPath(); s.curve.forEach((c, i) => (i ? g.lineTo : g.moveTo).call(g, x(i), y(c[k]))); g.stroke(); g.setLineDash([]); };
    line(1, '#e9f2ff', [4, 3]); line(0, '#ff9a1f', []);
    const tx = (s.t - s.from) / (s.to - s.from) * w;
    g.fillStyle = '#ffffff'; g.fillRect(tx - 1, 0, 2, h);
  }

  // ---------------------------------------------------------- the map: lines from the pin
  const EMPTY = { type: 'FeatureCollection', features: [] };
  const style = () => {
    if (!s.on || map.getSource('sky')) return;
    map.addSource('sky', { type: 'geojson', data: EMPTY });
    const color = ['match', ['get', 'kind'], ...Object.entries(COLORS).flat(), '#ffffff'];
    map.addLayer({ id: 'sky-casing', type: 'line', source: 'sky', filter: ['==', ['geometry-type'], 'LineString'], layout: { 'line-cap': 'round' },
      paint: { 'line-color': 'rgba(20,24,28,.55)', 'line-width': ['case', ['get', 'thick'], 7, 4.5] } });
    map.addLayer({ id: 'sky-lines', type: 'line', source: 'sky', filter: ['==', ['geometry-type'], 'LineString'], layout: { 'line-cap': 'round' },
      paint: { 'line-color': color, 'line-width': ['case', ['get', 'thick'], 4.5, 2.2], 'line-opacity': ['case', ['get', 'below'], .45, 1] } });
    map.addLayer({ id: 'sky-ends', type: 'circle', source: 'sky', filter: ['==', ['geometry-type'], 'Point'],
      paint: { 'circle-radius': ['case', ['get', 'thick'], 4, 7], 'circle-color': color, 'circle-stroke-color': 'rgba(20,24,28,.6)', 'circle-stroke-width': 1.5, 'circle-opacity': ['case', ['get', 'below'], .45, 1] } });
    map.addLayer({ id: 'sky-labels', type: 'symbol', source: 'sky', filter: ['==', ['geometry-type'], 'Point'],
      layout: { 'text-field': ['get', 'label'], 'text-font': ['Noto Sans Bold'], 'text-size': 12, 'text-offset': [0, 1.2], 'text-anchor': 'top', 'text-allow-overlap': true },
      paint: { 'text-color': '#ffffff', 'text-halo-color': 'rgba(20,24,28,.85)', 'text-halo-width': 1.6 } });
    s.viewUrl = null; showView();
    drawLines();
  };
  ctx.onStyle(style);

  // ---------------------------------------------------------- views: where the skyline toward the sun or moon is low (api/terrain/view)
  let info = null, viewTimer = null;
  function viewAz() {
    const [lon, lat] = s.pin, [event, body] = VIEWS[s.view], e = event ? at(event) : { t: s.t };
    return e ? body(e.t, lat, lon).az : null;
  }
  function dropView() {
    if (map.getLayer('sky-view')) map.removeLayer('sky-view');
    if (map.getSource('sky-view')) map.removeSource('sky-view');
    s.viewUrl = null;
  }
  async function showView() {
    viewBox.hidden = !s.view;
    menu.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', `${b.dataset.view === s.view}`));
    if (!s.on || !s.view) return dropView();
    info ??= await ctx.json('api/terrain/info').catch(() => null);
    if (!s.on || !s.view) return;
    const az = viewAz(), [event] = VIEWS[s.view];
    bar.querySelector('[data-vtitle]').textContent = VIEWS[s.view][2];
    if (!info?.version || az == null) { vaz.textContent = info?.version ? `no ${event.toLowerCase()} this day` : 'the terrain model is not built'; return dropView(); }
    const a = Math.round(az / 2) * 2 % 360;   // tiles are cached per bearing: 2 degrees is finer than the skyline model
    vaz.textContent = `toward ${a}° ${dir(a)}`;
    const url = `${new URL('api/terrain/view/', document.baseURI).href}${a}/{z}/{x}/{y}.png?v=${info.version}`;
    if (url === s.viewUrl && map.getSource('sky-view')) return;
    if (map.getSource('sky-view')) map.getSource('sky-view').setTiles([url]);
    else {
      map.addSource('sky-view', { type: 'raster', tiles: [url], tileSize: 256, minzoom: 10, maxzoom: 15, bounds: info.bounds, attribution: esc(info.attribution) });
      map.addLayer({ id: 'sky-view', type: 'raster', source: 'sky-view', paint: { 'raster-opacity': .8, 'raster-fade-duration': 0, 'raster-resampling': 'nearest' } }, ctx.belowTracks());
    }
    s.viewUrl = url;
  }
  const queueView = () => { if (s.view) { clearTimeout(viewTimer); viewTimer = setTimeout(showView, 200); } };
  function setView(v) {
    s.view = v; s.spots = []; spotsEl.innerHTML = '';
    if (v && !s.on) toggle(true);
    showView(); drawLines();
  }
  async function findSpots() {
    const az = viewAz(), b = map.getBounds();
    if (az == null) return;
    spotsEl.innerHTML = '<li>Looking…</li>';
    try {
      const r = await ctx.json(`api/terrain/viewpoints?az=${az.toFixed(1)}&w=${b.getWest()}&s=${b.getSouth()}&e=${b.getEast()}&n=${b.getNorth()}`);
      s.spots = r.spots;
      spotsEl.innerHTML = r.spots.length ? r.spots.map((p, i) => `<li><button type="button" data-spot="${i}" title="Skyline ${p.skyline_deg}° that way${p.parking_m != null ? `; ${esc(fmt.dist(p.parking_m))} from likely parking, straight line` : ''}"><b>${i + 1}</b>${esc(fmt.elev(p.elevation_m))} · ${p.skyline_deg}°${p.parking_m != null ? ` · <small>P ${esc(fmt.dist(p.parking_m))}</small>` : ''}</button></li>`).join('')
        : '<li>No clear view that way in the map you can see. Zoom out or move the map.</li>';
    } catch (e) { s.spots = []; spotsEl.innerHTML = `<li>${esc(e.message)}</li>`; }
    drawLines();
  }

  function drawLines() {
    const src = map.getSource('sky');
    if (!src || !s.pin) return;
    const [lon, lat] = s.pin, c = map.getContainer();
    const metresPerPx = 40075016.686 * Math.cos(lat * Math.PI / 180) / (512 * 2 ** map.getZoom());
    const len = metresPerPx * .3 * Math.min(c.clientWidth, c.clientHeight);   // short enough that labels clear the panel and the bar
    const features = [];
    const ray = (kind, az, label, thick, below = false, k = 1) => {
      // the line runs off the screen and the label stays in view. Curved: the great circle that starts at this bearing, which bends on a flat map
      const end = destination(lon, lat, az, len * k), n = s.curve3d ? 64 : 1;
      const line = [s.pin, ...Array.from({ length: n }, (_, i) => destination(lon, lat, az, len * 12 * (i + 1) / n))];
      features.push({ type: 'Feature', properties: { kind, thick, below }, geometry: { type: 'LineString', coordinates: line } },
        { type: 'Feature', properties: { kind, thick, below, label }, geometry: { type: 'Point', coordinates: end } });
    };
    for (const [name, kind, body] of [['Sunrise', 'sunrise', sun], ['Sunset', 'sunset', sun], ['Moonrise', 'moonrise', moon], ['Moonset', 'moonset', moon]]) {
      const e = at(name);
      if (e) ray(kind, body(e.t, lat, lon).az, `${name} ${clock(e.t)}`, true, false, .9);
    }
    // over and behind the ridge: thin, in the same colours, labels a little further out so they don't sit on the flat ones
    for (const [name, kind, body, pick] of [['Sun over ridge', 'sunrise', sun, at], ['Sun behind ridge', 'sunset', sun, last], ['Moon over ridge', 'moonrise', moon, at], ['Moon behind ridge', 'moonset', moon, last]]) {
      const e = pick(name);
      if (e) ray(kind, body(e.t, lat, lon).az, PHONE.matches ? '' : `${name} ${clock(e.t)}`, false, false, .68);   // phones: the line only, the time is in the bar
    }
    const sn = sun(s.t, lat, lon), mn = moon(s.t, lat, lon);
    ray('sun', sn.az, `Sun ${Math.round(sn.alt)}°`, false, sn.alt < RISE, 1.08);
    ray('moon', mn.az, `Moon ${Math.round(mn.alt)}°`, false, mn.alt < RISE, 1.08);
    s.spots.forEach((p, i) => features.push({ type: 'Feature', properties: { kind: 'spot', thick: false, below: false, label: `${i + 1}` }, geometry: { type: 'Point', coordinates: [p.lon, p.lat] } }));
    src.setData({ type: 'FeatureCollection', features });
  }

  // ---------------------------------------------------------- the chosen time
  function readout() {
    const [lon, lat] = s.pin, sn = sun(s.t, lat, lon), mn = moon(s.t, lat, lon);
    const shadow = sn.alt > .5 ? ` · shadows ${(1 / Math.tan(sn.alt * Math.PI / 180)).toFixed(1)}× height` : '';
    const va = s.view && s.hz ? viewAz() : null, sky = va != null ? ` · skyline ${dir(va)} ${skyline(va).toFixed(1)}°` : '';
    out.textContent = `${clock(s.t)} · sun ${Math.round(sn.alt)}° ${dir(sn.az)}${shadow} · moon ${Math.round(mn.alt)}° ${dir(mn.az)}${sky}`;
    range.setAttribute('aria-valuetext', out.textContent);
  }
  function setTime(t) {
    s.t = new Date(Math.min(Math.max(+t, +s.from), +s.to - 60000));
    range.value = Math.round((s.t - s.from) / 60000);
    readout(); drawGraph(); drawLines(); queueView();
  }
  function setDay(day, keepClock = true) {
    const mins = (s.t - s.from) / 60000;
    s.day = day; dateEl.value = day;
    computeDay();
    setTime(keepClock && Number.isFinite(mins) ? +s.from + mins * 60000 : s.t);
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
  bar.querySelector('[data-now]').addEventListener('click', () => { play(false); const now = new Date(); setDay(isoDay(now), false); setTime(now); });
  playBtn.addEventListener('click', () => play(!timer));
  const curveEl = bar.querySelector('[data-curve]');
  curveEl.checked = s.curve3d;
  curveEl.addEventListener('change', () => { s.curve3d = curveEl.checked; localStorage.setItem('sky-curve', s.curve3d ? '1' : '0'); drawLines(); });
  const treesEl = bar.querySelector('[data-trees]');
  treesEl.checked = s.trees;
  treesEl.addEventListener('change', () => { s.trees = treesEl.checked; localStorage.setItem('sky-trees', s.trees ? '1' : '0'); computeDay(); setTime(s.t); });
  bar.querySelector('[data-find]').addEventListener('click', findSpots);
  timesEl.addEventListener('click', e => { if (e.target.closest('.sky-more')) { bar.classList.toggle('all'); renderTimes(); } });
  bar.querySelector('[data-voff]').addEventListener('click', () => setView(null));
  spotsEl.addEventListener('click', e => {
    const p = s.spots[e.target.closest('[data-spot]')?.dataset.spot];
    if (!p) return;
    movePin({ lng: p.lon, lat: p.lat });
    map.easeTo({ center: [p.lon, p.lat], zoom: Math.max(map.getZoom(), 14) });
  });
  bar.querySelector('[data-close]').addEventListener('click', () => toggle(false));
  addEventListener('resize', () => s.on && drawGraph());
  map.on('zoom', () => s.on && drawLines());
  ctx.onMapClick(e => { if (!s.on) return false; movePin(e.lngLat); return true; });

  // ---------------------------------------------------------- on and off
  function toggle(on) {
    s.on = on;
    pill?.set('Sun & Moon', on);
    menu.querySelector('[data-lines]').setAttribute('aria-pressed', `${on}`);
    play(false);
    if (on) {
      if (!s.pin) { const c = map.getCenter(); s.pin = [+c.lng.toFixed(5), +c.lat.toFixed(5)]; }
      marker = new maplibregl.Marker({ color: '#e0533d', draggable: true }).setLngLat(s.pin).addTo(map);
      marker.on('dragend', () => movePin(marker.getLngLat()));
      ctx.setDock(bar);
      if (PHONE.matches) ctx.setSheet?.('down');   // the bar needs the room; the panel comes back on close
      const now = new Date();
      s.day = isoDay(now); dateEl.value = s.day; computeDay(); setTime(now);
      style();
      // put the pin in the middle of the map you can see: above the bar (and the sheet on a phone), right of the panel
      const box = map.getContainer().getBoundingClientRect(), top = Math.min(bar.getBoundingClientRect().top, box.bottom);
      const left = PHONE.matches ? box.left : Math.max(box.left, $('panel')?.getBoundingClientRect().right ?? box.left);
      map.easeTo({ center: s.pin, offset: [(left - box.left) / 2, (top - box.bottom) / 2], duration: 600 });
    } else {
      marker?.remove(); marker = null;
      ctx.setDock(null);
      if (PHONE.matches) ctx.setSheet?.('peek');
      s.view = null; s.spots = []; spotsEl.innerHTML = ''; dropView();
      for (const id of ['sky-labels', 'sky-ends', 'sky-lines', 'sky-casing']) if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource('sky')) map.removeSource('sky');
    }
  }
  const menu = document.createElement('div');
  menu.id = 'menu-sky';
  menu.innerHTML = `<button type="button" data-lines aria-pressed="false">Rise and set lines</button><hr>
    ${Object.entries(VIEWS).map(([k, v]) => `<button type="button" data-view="${k}" aria-pressed="false">${v[2]}</button>`).join('')}
    <p>Views colour the places with a low skyline that way, trees included.</p>`;
  menu.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    ctx.closeMenu?.();
    if (b.dataset.view) setView(b.dataset.view === s.view ? null : b.dataset.view);
    else toggle(!s.on);
  });
  const pill = ctx.addPill?.({ id: 'sky', label: 'Sun & Moon', icon: ICON, menu });
}
