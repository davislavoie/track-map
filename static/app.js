import * as maplibregl from './vendor/maplibre-gl.mjs';

// ------------------------------------------------------------ constants
const CATS = [ // fixed order = fixed color slot (validated palette, see style.css)
  { key: 'ride', label: 'Ride' },
  { key: 'run', label: 'Run' },
  { key: 'hike', label: 'Hike & walk' },
  { key: 'ski', label: 'Ski' },
  { key: 'water', label: 'Water' },
  { key: 'other', label: 'Other' },
];
const FOOT = new Set(['run', 'hike']); // show pace instead of speed
const TYPE_LABEL = {
  cycling: 'Ride', road_biking: 'Road ride', mountain_biking: 'Mountain bike', gravel_cycling: 'Gravel ride',
  running: 'Run', trail_running: 'Trail run', hiking: 'Hike', walking: 'Walk',
  backcountryski: 'Backcountry ski', backcountry_skiing: 'Backcountry ski', resort_skiing: 'Resort ski',
  cross_country_skiing: 'XC ski', snowshoeing: 'Snowshoe', snorkeling: 'Snorkel', kayaking: 'Kayak',
  open_water_swimming: 'Open water swim', swimming: 'Swim', multi_sport: 'Multisport', other: 'Other',
};
const typeLabel = t => TYPE_LABEL[t] || (t || 'Activity').replace(/_/g, ' ').replace(/^\w/, c => c.toUpperCase());

const DARK = matchMedia('(prefers-color-scheme: dark)');
const PHONE = matchMedia('(max-width: 720px)');
const ATTR_OSM = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';
const raster = (tiles, attribution, maxzoom) => ({
  version: 8,
  sources: { base: { type: 'raster', tiles, tileSize: 256, attribution, maxzoom } },
  layers: [{ id: 'base', type: 'raster', source: 'base' }],
});
const BASES = {
  topo: () => raster(['a', 'b', 'c'].map(s => `https://${s}.tile.opentopomap.org/{z}/{x}/{y}.png`),
    `${ATTR_OSM}, SRTM · © <a href="https://opentopomap.org">OpenTopoMap</a> (CC-BY-SA)`, 17),
  satellite: () => raster(['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],
    'Imagery © Esri, Maxar, Earthstar Geographics', 19),
  streets: () => `https://tiles.openfreemap.org/styles/${DARK.matches ? 'dark' : 'positron'}`,
};

// ------------------------------------------------------------ state
const state = {
  acts: [], byId: new Map(), tracks: null,
  cats: new Set(CATS.map(c => c.key)), year: '', q: '',
  units: localStorage.getItem('units') || 'imperial',
  base: localStorage.getItem('base') || 'topo',
  terrain: localStorage.getItem('terrain') === '1',
  selected: null, detail: null, metric: 'e',
  details: new Map(), hoverFid: null, visible: [],
};

const $ = id => document.getElementById(id);
const css = () => getComputedStyle(document.documentElement);
const color = cat => css().getPropertyValue(`--c-${cat}`).trim() || '#888';
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

// ------------------------------------------------------------ formatting
const imperial = () => state.units === 'imperial';
const num = (x, d = 0) => x.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });
const fmt = {
  dist(m, withUnit = true) {
    if (m == null) return '–';
    const v = imperial() ? m / 1609.344 : m / 1000;
    const s = num(v, v < 100 ? 1 : 0);
    return withUnit ? `${s} ${imperial() ? 'mi' : 'km'}` : s;
  },
  distUnit: () => (imperial() ? 'mi' : 'km'),
  elev(m, withUnit = true) {
    if (m == null) return '–';
    const s = num(imperial() ? m * 3.28084 : m);
    return withUnit ? `${s} ${imperial() ? 'ft' : 'm'}` : s;
  },
  elevUnit: () => (imperial() ? 'ft' : 'm'),
  speed(mps) { return mps == null ? '–' : num(imperial() ? mps * 2.23694 : mps * 3.6, 1); },
  speedUnit: () => (imperial() ? 'mph' : 'km/h'),
  pace(mps) {
    if (!mps || mps < 0.2) return '–';
    const sec = (imperial() ? 1609.344 : 1000) / mps;
    return `${Math.floor(sec / 60)}:${String(Math.round(sec % 60)).padStart(2, '0')}`;
  },
  paceUnit: () => (imperial() ? '/mi' : '/km'),
  dur(s) {
    if (s == null) return '–';
    s = Math.round(s);
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
    return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m ${String(s % 60).padStart(2, '0')}s`;
  },
  clock(s) {
    s = Math.round(s);
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}` : `${m}:${String(sec).padStart(2, '0')}`;
  },
  date: t => new Date(t * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }),
  longDate: t => new Date(t * 1000).toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' }),
};

// ------------------------------------------------------------ map
const map = new maplibregl.Map({
  container: 'map',
  style: BASES[state.base](),
  center: [-72.75, 44.4], zoom: 8,
  maxPitch: 78,
  attributionControl: { compact: true },
});
map.addControl(new maplibregl.NavigationControl({ showCompass: true, visualizePitch: true }), 'top-right');
const scale = new maplibregl.ScaleControl({ unit: state.units });
map.addControl(scale, 'bottom-left');
map.addControl(new maplibregl.GeolocateControl({ positionOptions: { enableHighAccuracy: true } }), 'top-right');

const darkBase = () => state.base === 'satellite' || (state.base === 'streets' && DARK.matches);
const casing = () => (darkBase() ? 'rgba(0,0,0,0.6)' : 'rgba(255,255,255,0.95)');
const colorExpr = () => ['match', ['get', 'category'], ...CATS.flatMap(c => [c.key, color(c.key)]), color('other')];
const EMPTY = { type: 'FeatureCollection', features: [] };
const hovered = ['boolean', ['feature-state', 'hover'], false];

function addOverlay() {
  if (map.getSource('tracks')) return;
  map.addSource('tracks', { type: 'geojson', data: state.tracks || EMPTY });
  map.addSource('sel', { type: 'geojson', data: EMPTY });
  map.addSource('ends', { type: 'geojson', data: EMPTY });
  map.addSource('cursor', { type: 'geojson', data: EMPTY });
  map.addSource('dem', {
    type: 'raster-dem', encoding: 'terrarium', tileSize: 256, maxzoom: 15,
    tiles: ['https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'],
    attribution: 'Terrain: <a href="https://registry.opendata.aws/terrain-tiles/">AWS Terrain Tiles</a>',
  });
  map.addLayer({
    id: 'tracks-casing', type: 'line', source: 'tracks',
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: {
      'line-color': casing(),
      'line-width': ['interpolate', ['linear'], ['zoom'], 5, ['case', hovered, 6, 3], 12, ['case', hovered, 8, 5], 16, ['case', hovered, 10, 7]],
    },
  });
  map.addLayer({
    id: 'tracks', type: 'line', source: 'tracks',
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: {
      'line-color': colorExpr(),
      'line-width': ['interpolate', ['linear'], ['zoom'], 5, ['case', hovered, 3.5, 1.5], 12, ['case', hovered, 5, 2.5], 16, ['case', hovered, 7, 4]],
    },
  });
  map.addLayer({ // wide invisible line: easy to tap
    id: 'tracks-hit', type: 'line', source: 'tracks',
    paint: { 'line-color': '#000', 'line-opacity': 0.01, 'line-width': 18 },
  });
  map.addLayer({
    id: 'sel-casing', type: 'line', source: 'sel',
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': darkBase() ? '#0b0b0b' : '#ffffff', 'line-width': ['interpolate', ['linear'], ['zoom'], 8, 7, 16, 11] },
  });
  map.addLayer({
    id: 'sel-line', type: 'line', source: 'sel',
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': colorExpr(), 'line-width': ['interpolate', ['linear'], ['zoom'], 8, 4, 16, 7] },
  });
  map.addLayer({
    id: 'ends', type: 'circle', source: 'ends',
    paint: {
      'circle-radius': 6,
      'circle-color': ['case', ['==', ['get', 'kind'], 'start'], colorExpr(), '#191919'],
      'circle-stroke-color': '#ffffff', 'circle-stroke-width': 2.5,
    },
  });
  map.addLayer({
    id: 'cursor', type: 'circle', source: 'cursor',
    paint: { 'circle-radius': 7, 'circle-color': colorExpr(), 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 3 },
  });
  applyFilter();
  if (state.detail) drawSelected(state.detail);
  applyTerrain(false);
}

function recolor() {
  if (!map.getLayer('tracks')) return;
  for (const id of ['tracks', 'sel-line', 'cursor']) {
    map.setPaintProperty(id, id === 'cursor' ? 'circle-color' : 'line-color', colorExpr());
  }
  map.setPaintProperty('ends', 'circle-color', ['case', ['==', ['get', 'kind'], 'start'], colorExpr(), '#191919']);
  map.setPaintProperty('tracks-casing', 'line-color', casing());
  map.setPaintProperty('sel-casing', 'line-color', darkBase() ? '#0b0b0b' : '#ffffff');
}

map.on('style.load', addOverlay);

function setBase(base) {
  state.base = base;
  localStorage.setItem('base', base);
  document.querySelectorAll('.basemaps button[data-base]').forEach(b => b.setAttribute('aria-checked', b.dataset.base === base));
  map.setStyle(BASES[base]()); // overlay is re-added on style.load
}
document.querySelectorAll('.basemaps button[data-base]').forEach(b => b.addEventListener('click', () => setBase(b.dataset.base)));
document.querySelectorAll('.basemaps button[data-base]').forEach(b => b.setAttribute('aria-checked', b.dataset.base === state.base));
DARK.addEventListener('change', () => (state.base === 'streets' ? setBase('streets') : recolor()));

// ------------------------------------------------------------ 3D terrain
const EXAGGERATION = 1.3;
function skyFor() {
  return darkBase() && state.base !== 'satellite'
    ? { 'sky-color': '#0d1726', 'horizon-color': '#24324a', 'fog-color': '#1a2333', 'sky-horizon-blend': 0.6, 'horizon-fog-blend': 0.6, 'fog-ground-blend': 0.4, 'atmosphere-blend': 0.6 }
    : { 'sky-color': '#7fb4e6', 'horizon-color': '#e7eef5', 'fog-color': '#eef2f6', 'sky-horizon-blend': 0.5, 'horizon-fog-blend': 0.6, 'fog-ground-blend': 0.3, 'atmosphere-blend': 0.7 };
}
function setInteraction3D(on) {
  // 2D: no accidental rotating. 3D: right-drag / ctrl-drag / two fingers tilt and rotate.
  [map.dragRotate, map.touchPitch].forEach(h => (on ? h.enable() : h.disable()));
  on ? map.touchZoomRotate.enableRotation() : map.touchZoomRotate.disableRotation();
}
function applyTerrain(animate = true) {
  if (!map.getSource('dem')) return;
  document.getElementById('terrain').setAttribute('aria-pressed', state.terrain);
  setInteraction3D(state.terrain);
  if (state.terrain) {
    map.setTerrain({ source: 'dem', exaggeration: EXAGGERATION });
    try { map.setSky(skyFor()); } catch { /* older styles */ }
    if (animate && map.getPitch() < 30) map.easeTo({ pitch: 62, bearing: map.getBearing() || -15, duration: 900 });
  } else {
    stopFlight();
    map.setTerrain(null);
    if (animate) map.easeTo({ pitch: 0, bearing: 0, duration: 700 });
  }
}
document.getElementById('terrain').addEventListener('click', () => {
  state.terrain = !state.terrain;
  localStorage.setItem('terrain', state.terrain ? '1' : '0');
  applyTerrain(true);
  if (state.detail) renderFlyButton();
});
setInteraction3D(state.terrain);

// Fly-through: camera follows the selected track in 3D.
let flight = null;
function stopFlight() {
  if (!flight) return;
  cancelAnimationFrame(flight.raf);
  flight = null;
  map.getSource('cursor')?.setData(EMPTY);
  renderFlyButton();
}
function bearingBetween(a, b) {
  const toR = Math.PI / 180, y = Math.sin((b[0] - a[0]) * toR) * Math.cos(b[1] * toR);
  const x = Math.cos(a[1] * toR) * Math.sin(b[1] * toR) - Math.sin(a[1] * toR) * Math.cos(b[1] * toR) * Math.cos((b[0] - a[0]) * toR);
  return (Math.atan2(y, x) / toR + 360) % 360;
}
function startFlight() {
  const d = state.detail;
  if (!d) return;
  if (!state.terrain) { state.terrain = true; localStorage.setItem('terrain', '1'); applyTerrain(false); }
  const t = d.track, coords = t.lon.map((x, i) => [x, t.lat[i]]), dist = t.d;
  const total = dist.at(-1) || 1;
  const seconds = Math.min(45, Math.max(14, total / 600)); // ~600 m of track per second, 14-45 s
  let i = 0, heading = bearingBetween(coords[0], coords[Math.min(coords.length - 1, 15)]);
  const t0 = performance.now();
  flight = { raf: 0 };
  renderFlyButton();
  const step = now => {
    if (!flight) return;
    const target = Math.min(1, (now - t0) / (seconds * 1000)) * total;
    while (i < coords.length - 2 && dist[i + 1] < target) i++;
    const f = dist[i + 1] > dist[i] ? (target - dist[i]) / (dist[i + 1] - dist[i]) : 0;
    const p = [coords[i][0] + (coords[i + 1][0] - coords[i][0]) * f, coords[i][1] + (coords[i + 1][1] - coords[i][1]) * f];
    // look ahead ~250 m for a steady heading, then ease toward it
    let j = i;
    while (j < coords.length - 1 && dist[j] - dist[i] < 250) j++;
    const want = bearingBetween(p, coords[j]);
    const diff = ((want - heading + 540) % 360) - 180;
    heading = (heading + diff * 0.04 + 360) % 360;
    map.jumpTo({ center: p, bearing: heading, pitch: 66, zoom: 14.6 });
    map.getSource('cursor')?.setData({ type: 'Feature', properties: { category: d.category }, geometry: { type: 'Point', coordinates: p } });
    if (target >= total) { stopFlight(); fitTo(d.bbox); return; }
    flight.raf = requestAnimationFrame(step);
  };
  flight.raf = requestAnimationFrame(step);
}
['mousedown', 'touchstart', 'wheel'].forEach(ev => map.getCanvasContainer().addEventListener(ev, () => flight && stopFlight(), { passive: true }));
function renderFlyButton() {
  const b = document.getElementById('fly');
  if (!b) return;
  b.textContent = flight ? 'Stop' : 'Fly through in 3D';
  b.setAttribute('aria-pressed', !!flight);
}
document.getElementById('fly').addEventListener('click', () => (flight ? stopFlight() : startFlight()));

// ------------------------------------------------------------ filters
function matches(a, { ignoreCats = false } = {}) {
  if (!ignoreCats && !state.cats.has(a.category)) return false;
  if (state.year && new Date(a.start * 1000).getFullYear() !== +state.year) return false;
  if (state.q) {
    const hay = `${a.name} ${a.location || ''} ${typeLabel(a.type)}`.toLowerCase();
    if (!state.q.split(/\s+/).every(w => hay.includes(w))) return false;
  }
  return true;
}

function applyFilter() {
  state.visible = state.acts.filter(a => matches(a));
  if (map.getLayer('tracks')) {
    const f = ['in', ['get', 'id'], ['literal', state.visible.map(a => a.id)]];
    for (const id of ['tracks-casing', 'tracks', 'tracks-hit']) map.setFilter(id, f);
    const dim = state.selected ? 0.3 : 1;
    map.setPaintProperty('tracks', 'line-opacity', dim);
    map.setPaintProperty('tracks-casing', 'line-opacity', dim);
  }
  renderChips();
  renderList();
}

function renderChips() {
  const counts = {};
  for (const a of state.acts) if (matches(a, { ignoreCats: true })) counts[a.category] = (counts[a.category] || 0) + 1;
  $('chips').innerHTML = CATS.filter(c => counts[c.key] || state.cats.has(c.key) && state.acts.some(a => a.category === c.key)).map(c => `
    <button class="chip" data-cat="${c.key}" aria-pressed="${state.cats.has(c.key)}" style="--c:var(--c-${c.key})"
      title="Click to show/hide · double-click to show only ${esc(c.label)}">
      <span class="dot"></span>${esc(c.label)}<span class="n">${counts[c.key] || 0}</span>
    </button>`).join('');
}
$('chips').addEventListener('click', e => {
  const b = e.target.closest('.chip');
  if (!b) return;
  const k = b.dataset.cat;
  state.cats.has(k) ? state.cats.delete(k) : state.cats.add(k);
  applyFilter();
});
$('chips').addEventListener('dblclick', e => {
  const b = e.target.closest('.chip');
  if (!b) return;
  state.cats = new Set([b.dataset.cat]);
  applyFilter();
});
$('search').addEventListener('input', e => { state.q = e.target.value.trim().toLowerCase(); applyFilter(); });
$('year').addEventListener('change', e => { state.year = e.target.value; applyFilter(); });
$('units').addEventListener('click', () => {
  state.units = imperial() ? 'metric' : 'imperial';
  localStorage.setItem('units', state.units);
  $('units').textContent = imperial() ? 'mi' : 'km';
  scale.setUnit(state.units);
  renderList();
  if (state.detail) renderDetail(state.detail);
});
$('units').textContent = imperial() ? 'mi' : 'km';

// ------------------------------------------------------------ list
function renderList() {
  const v = state.visible;
  const dist = v.reduce((s, a) => s + (a.stats.distance || 0), 0);
  const gain = v.reduce((s, a) => s + (a.stats.gain || 0), 0);
  const time = v.reduce((s, a) => s + (a.stats.moving || 0), 0);
  $('totals').textContent = `${num(v.length)} ${v.length === 1 ? 'activity' : 'activities'} · ${fmt.dist(dist)} · ${fmt.elev(gain)} up · ${Math.round(time / 3600)} h`;
  $('list').innerHTML = v.length ? v.map(a => `
    <li><button class="item" data-id="${esc(a.id)}" style="--c:var(--c-${a.category})">
      <span class="bar"></span>
      <span class="name">${esc(a.name)}</span>
      <span class="when">${fmt.date(a.start)}</span>
      <span class="sub">${esc(typeLabel(a.type))} · ${fmt.dist(a.stats.distance)} · ${fmt.elev(a.stats.gain)} · ${fmt.dur(a.stats.moving)}</span>
    </button></li>`).join('') : '<li class="empty">No activities match these filters.</li>';
}
$('list').addEventListener('click', e => {
  const b = e.target.closest('.item');
  if (b) navigate(b.dataset.id);
});
$('list').addEventListener('mouseover', e => {
  const b = e.target.closest('.item');
  setHover(b ? b.dataset.id : null, false);
});
$('list').addEventListener('mouseleave', () => setHover(null, false));

// ------------------------------------------------------------ hover + click on the map
const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12, maxWidth: '260px' });

function setHover(id, fromMap) {
  const fid = id == null ? null : state.fidOf.get(id);
  if (state.hoverFid === fid) return;
  if (state.hoverFid != null && map.getSource('tracks')) map.setFeatureState({ source: 'tracks', id: state.hoverFid }, { hover: false });
  state.hoverFid = fid;
  if (fid != null && map.getSource('tracks')) map.setFeatureState({ source: 'tracks', id: fid }, { hover: true });
  document.querySelectorAll('.item.hover').forEach(el => el.classList.remove('hover'));
  if (id && fromMap) document.querySelector(`.item[data-id="${CSS.escape(id)}"]`)?.classList.add('hover');
}

function idsAt(point, r = 8) {
  const feats = map.queryRenderedFeatures([[point.x - r, point.y - r], [point.x + r, point.y + r]], { layers: ['tracks-hit'] });
  return [...new Set(feats.map(f => f.properties.id))];
}

map.on('mousemove', 'tracks-hit', e => {
  if (PHONE.matches) return;
  const ids = idsAt(e.point, 4);
  const a = state.byId.get(ids[0]);
  if (!a) return;
  map.getCanvas().style.cursor = 'pointer';
  setHover(a.id, true);
  const more = ids.length > 1 ? ` <span style="color:var(--text-2)">+${ids.length - 1} more</span>` : '';
  popup.setLngLat(e.lngLat).setHTML(`<b>${esc(a.name)}</b>${more}<br><span style="color:var(--text-2)">${fmt.date(a.start)} · ${fmt.dist(a.stats.distance)}</span>`).addTo(map);
});
map.on('mouseleave', 'tracks-hit', () => {
  map.getCanvas().style.cursor = '';
  setHover(null, true);
  popup.remove();
});

map.on('click', e => {
  hidePicker();
  if (!map.getLayer('tracks-hit')) return;
  const ids = idsAt(e.point, PHONE.matches ? 12 : 8).filter(id => state.byId.has(id));
  if (ids.length === 1) navigate(ids[0]);
  else if (ids.length > 1) showPicker(ids, e.point);
});

function showPicker(ids, pt) {
  const acts = ids.map(id => state.byId.get(id)).sort((a, b) => b.start - a.start);
  const el = $('picker');
  el.innerHTML = `<p>${acts.length} tracks here</p>` + acts.slice(0, 30).map(a => `
    <button class="item" data-id="${esc(a.id)}" style="--c:var(--c-${a.category})">
      <span class="bar"></span><span class="name">${esc(a.name)}</span><span class="when">${fmt.date(a.start)}</span>
      <span class="sub">${esc(typeLabel(a.type))} · ${fmt.dist(a.stats.distance)}</span>
    </button>`).join('');
  el.hidden = false;
  const r = map.getContainer().getBoundingClientRect();
  const w = el.offsetWidth, h = el.offsetHeight;
  el.style.left = `${Math.min(Math.max(8, pt.x + r.left - w / 2), innerWidth - w - 8)}px`;
  el.style.top = `${Math.min(Math.max(8, pt.y + r.top + 14), innerHeight - h - 8)}px`;
}
function hidePicker() { $('picker').hidden = true; }
$('picker').addEventListener('click', e => {
  const b = e.target.closest('.item');
  if (b) { hidePicker(); navigate(b.dataset.id); }
});
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  if (!$('picker').hidden) hidePicker();
  else if (state.selected) navigate(null);
});

// ------------------------------------------------------------ routing (#/a/<id>, back button works on phones)
function navigate(id) {
  if (id && location.hash !== `#/a/${id}`) history.pushState(null, '', `#/a/${id}`);
  else if (!id && location.hash) history.pushState(null, '', location.pathname + location.search);
  route();
}
window.addEventListener('popstate', route);

async function route() {
  const m = location.hash.match(/^#\/a\/(.+)$/);
  const id = m ? decodeURIComponent(m[1]) : null;
  if (!id) return clearSelection();
  if (!state.byId.has(id)) return;
  if (id === state.selected && state.detail) return;
  stopFlight();
  state.selected = id;
  applyFilter();
  let d = state.details.get(id);
  if (!d) {
    const r = await fetch(`api/activities/${encodeURIComponent(id)}`);
    if (!r.ok) return;
    d = await r.json();
    state.details.set(id, d);
  }
  if (state.selected !== id) return; // user moved on while loading
  state.detail = d;
  drawSelected(d);
  renderDetail(d);
  if (PHONE.matches) setSheet('half');
  fitTo(d.bbox);
}

function clearSelection() {
  stopFlight();
  state.selected = state.detail = null;
  $('detail-view').hidden = true;
  $('list-view').hidden = false;
  for (const s of ['sel', 'ends', 'cursor']) map.getSource(s)?.setData(EMPTY);
  applyFilter();
}

function drawSelected(d) {
  if (!map.getSource('sel')) return;
  const t = d.track, coords = t.lon.map((x, i) => [x, t.lat[i]]);
  const props = { category: d.category };
  map.getSource('sel').setData({ type: 'Feature', properties: props, geometry: { type: 'LineString', coordinates: coords } });
  map.getSource('ends').setData({ type: 'FeatureCollection', features: [
    { type: 'Feature', properties: { ...props, kind: 'end' }, geometry: { type: 'Point', coordinates: coords.at(-1) } },
    { type: 'Feature', properties: { ...props, kind: 'start' }, geometry: { type: 'Point', coordinates: coords[0] } },
  ] });
}

function panelPadding() {
  if (PHONE.matches) {
    const h = $('panel').getBoundingClientRect().height;
    return { top: 70, left: 30, right: 30, bottom: Math.min(h, innerHeight * 0.55) + 24 };
  }
  return { top: 70, right: 70, bottom: 50, left: $('panel').getBoundingClientRect().right + 40 };
}
function fitTo(b, animate = true) {
  const bounds = [[b[0], b[1]], [b[2], b[3]]];
  if (!state.terrain) {
    map.fitBounds(bounds, { padding: panelPadding(), maxZoom: 15, duration: animate ? 700 : 0 });
    return;
  }
  // 3D: frame it flat, then tilt; zoom out a touch since the tilt pushes the far end away.
  const cam = map.cameraForBounds(bounds, { padding: panelPadding(), maxZoom: 15, bearing: map.getBearing() });
  if (!cam) return;
  const opts = { ...cam, zoom: cam.zoom - 0.35, pitch: Math.max(55, map.getPitch()), bearing: map.getBearing() };
  animate ? map.easeTo({ ...opts, duration: 900 }) : map.jumpTo(opts);
}

// Start view: the area where most activities are (one trip to Japan shouldn't zoom the map out to the world).
function homeBounds() {
  const pts = state.acts.map(a => [(a.bbox[0] + a.bbox[2]) / 2, (a.bbox[1] + a.bbox[3]) / 2]);
  if (!pts.length) return null;
  const med = k => pts.map(p => p[k]).sort((x, y) => x - y)[Math.floor(pts.length / 2)];
  const cx = med(0), cy = med(1);
  const near = state.acts.filter(a => Math.abs((a.bbox[0] + a.bbox[2]) / 2 - cx) < 2.5 && Math.abs((a.bbox[1] + a.bbox[3]) / 2 - cy) < 1.8);
  const use = near.length ? near : state.acts;
  return [Math.min(...use.map(a => a.bbox[0])), Math.min(...use.map(a => a.bbox[1])),
    Math.max(...use.map(a => a.bbox[2])), Math.max(...use.map(a => a.bbox[3]))];
}

// ------------------------------------------------------------ detail panel
function renderDetail(d) {
  const s = d.stats, foot = FOOT.has(d.category);
  $('list-view').hidden = true;
  $('detail-view').hidden = false;
  $('detail-view').scrollTop = 0;
  $('detail-view').style.setProperty('--c', `var(--c-${d.category})`);
  $('d-type').textContent = typeLabel(d.type);
  $('d-name').textContent = d.name;
  $('d-meta').textContent = [fmt.longDate(d.start), d.location].filter(Boolean).join(' · ');

  const cells = [
    ['Distance', fmt.dist(s.distance, false), fmt.distUnit()],
    ['Moving time', fmt.dur(s.moving)],
    ['Elevation gain', fmt.elev(s.gain, false), fmt.elevUnit()],
    foot ? ['Avg pace', fmt.pace(s.avg_speed), fmt.paceUnit()] : ['Avg speed', fmt.speed(s.avg_speed), fmt.speedUnit()],
    s.avg_hr && ['Avg heart rate', num(s.avg_hr), 'bpm'],
    s.max_hr && ['Max heart rate', num(s.max_hr), 'bpm'],
    ['Elapsed time', fmt.dur(s.elapsed)],
    !foot && s.max_speed && ['Max speed', fmt.speed(s.max_speed), fmt.speedUnit()],
    s.max_ele != null && ['Highest point', fmt.elev(s.max_ele, false), fmt.elevUnit()],
    s.calories && ['Calories', num(s.calories)],
    s.aerobic_te && ['Training effect', num(s.aerobic_te, 1), 'aerobic'],
    s.loss && ['Elevation loss', fmt.elev(s.loss, false), fmt.elevUnit()],
  ].filter(Boolean).slice(0, 12);
  while (cells.length % 3) cells.push(null);
  $('d-stats').innerHTML = cells.map(c => c
    ? `<div><dt>${c[0]}</dt><dd>${esc(c[1])}${c[2] ? `<small>${esc(c[2])}</small>` : ''}</dd></div>`
    : '<div aria-hidden="true"></div>').join('');

  // profile tabs: only the series this activity has
  const t = d.track;
  const tabs = [['e', 'Elevation', t.e], ['hr', 'Heart rate', t.hr], ['v', 'Speed', true]].filter(x => x[2]);
  if (!tabs.some(x => x[0] === state.metric)) state.metric = tabs[0][0];
  $('d-tabs').innerHTML = tabs.map(([k, label]) =>
    `<button role="tab" data-m="${k}" aria-selected="${k === state.metric}">${label}</button>`).join('');
  drawChart(d);
  renderFlyButton();

  // heart rate zones
  const z = d.zones && d.zones.some(x => x.seconds) ? d.zones : null;
  $('d-zones').hidden = !z;
  if (z) {
    const max = Math.max(...z.map(x => x.seconds));
    $('d-zone-bars').innerHTML = z.map((x, i) => {
      const next = z[i + 1]?.low;
      const range = x.low ? (next ? `${x.low}–${next - 1} bpm` : `${x.low}+ bpm`) : '';
      return `<div class="zone" style="--c:var(--c-${d.category})">
        <span class="zl">Z${x.zone}</span>
        <div class="track"><div class="fill" style="width:${(100 * x.seconds / max).toFixed(1)}%"></div></div>
        <span class="zv">${fmt.dur(x.seconds)}</span>
        ${range ? `<span class="zr">${range}</span>` : ''}
      </div>`;
    }).join('');
  }
  const src = { garmin: d.device || 'Garmin', strava: 'Strava import', alltrails: 'AllTrails import' }[d.source] || d.source;
  $('d-source').textContent = `Recorded with ${src}${d.source === 'garmin' ? '' : ' · stats calculated from the GPS track'}`;
}
$('back').addEventListener('click', () => navigate(null));
$('d-tabs').addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  state.metric = b.dataset.m;
  $('d-tabs').querySelectorAll('button').forEach(x => x.setAttribute('aria-selected', x === b));
  drawChart(state.detail);
});

// ------------------------------------------------------------ profile chart (SVG, one series, one axis)
function speedSeries(t) {
  // Prefer recorded speed; otherwise derive it from distance/time. Smooth over ~5 points either way.
  const n = t.t.length, out = new Array(n).fill(null);
  for (let i = 0; i < n; i++) {
    const a = Math.max(0, i - 3), b = Math.min(n - 1, i + 3);
    if (t.v) {
      let s = 0, c = 0;
      for (let j = a; j <= b; j++) if (t.v[j] != null) { s += t.v[j]; c++; }
      out[i] = c ? s / c : null;
    } else {
      const dt = t.t[b] - t.t[a];
      out[i] = dt > 0 ? (t.d[b] - t.d[a]) / dt : null;
    }
  }
  return out;
}

function niceTicks(min, max, count = 4) {
  const span = max - min || 1;
  const raw = span / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw);
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(+v.toFixed(6));
  return ticks;
}

function drawChart(d) {
  const box = $('d-chart'), t = d.track, m = state.metric;
  const conv = {
    e: [v => (imperial() ? v * 3.28084 : v), fmt.elevUnit()],
    hr: [v => v, 'bpm'],
    v: [v => (imperial() ? v * 2.23694 : v * 3.6), fmt.speedUnit()],
  }[m];
  const rawY = m === 'v' ? speedSeries(t) : t[m];
  const ys = rawY.map(v => (v == null ? null : conv[0](v)));
  const xs = t.d.map(v => (imperial() ? v / 1609.344 : v / 1000));
  const W = box.clientWidth || 360, H = box.clientHeight || 150;
  const P = { l: 38, r: 8, t: 10, b: 20 };
  const valid = ys.filter(v => v != null);
  if (!valid.length) { box.innerHTML = '<p class="empty">No data</p>'; return; }
  let yMin = Math.min(...valid), yMax = Math.max(...valid);
  if (m === 'v') yMin = 0;
  const yt = niceTicks(yMin, yMax, 3), xt = niceTicks(0, xs.at(-1) || 1, PHONE.matches ? 4 : 5);
  const y0 = yt[0], y1 = yt.at(-1), x1 = xs.at(-1) || 1;
  const X = v => P.l + (v / x1) * (W - P.l - P.r);
  const Y = v => P.t + (1 - (v - y0) / (y1 - y0 || 1)) * (H - P.t - P.b);
  let line = '', area = '', open = false, segStart = null;
  ys.forEach((v, i) => {
    if (v == null) {
      if (open && m === 'e') area += `L${X(xs[i - 1]).toFixed(1)},${Y(y0)}L${X(xs[segStart]).toFixed(1)},${Y(y0)}Z`;
      open = false; return;
    }
    const p = `${X(xs[i]).toFixed(1)},${Y(v).toFixed(1)}`;
    if (!open) { line += `M${p}`; area += `M${X(xs[i]).toFixed(1)},${Y(y0)}L${p}`; segStart = i; open = true; }
    else { line += `L${p}`; area += `L${p}`; }
  });
  if (open && m === 'e') area += `L${X(xs.at(-1)).toFixed(1)},${Y(y0)}Z`;
  const c = color(d.category);
  box.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${m === 'e' ? 'Elevation' : m === 'hr' ? 'Heart rate' : 'Speed'} over distance">
      ${yt.map(v => `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${Y(v)}" y2="${Y(v)}"/>
        <text class="tick" x="${P.l - 6}" y="${Y(v) + 4}" text-anchor="end">${num(v)}</text>`).join('')}
      ${xt.filter(v => v <= x1 + 1e-9).map((v, i) => `<text class="tick" x="${X(v)}" y="${H - 4}" text-anchor="${i ? 'middle' : 'start'}">${num(v, v % 1 ? 1 : 0)}${i ? '' : ` ${fmt.distUnit()}`}</text>`).join('')}
      ${m === 'e' ? `<path class="area" d="${area}" fill="${c}"/>` : ''}
      <path class="ln" d="${line}" stroke="${c}"/>
      <line class="cross" id="cx" y1="${P.t}" y2="${H - P.b}" visibility="hidden"/>
      <circle class="dotc" id="cd" r="5" fill="${c}" visibility="hidden"/>
    </svg>
    <div class="tip" id="tip" hidden></div>`;
  const svg = box.querySelector('svg'), cx = svg.querySelector('#cx'), cd = svg.querySelector('#cd'), tip = box.querySelector('#tip');

  const at = clientX => {
    const r = svg.getBoundingClientRect();
    const xv = ((clientX - r.left) / r.width * W - P.l) / (W - P.l - P.r) * x1;
    let lo = 0, hi = xs.length - 1;
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; xs[mid] < xv ? (lo = mid) : (hi = mid); }
    return Math.abs(xs[lo] - xv) < Math.abs(xs[hi] - xv) ? lo : hi;
  };
  const show = clientX => {
    const i = at(clientX), v = ys[i];
    const px = X(xs[i]);
    cx.setAttribute('x1', px); cx.setAttribute('x2', px); cx.setAttribute('visibility', 'visible');
    if (v != null) { cd.setAttribute('cx', px); cd.setAttribute('cy', Y(v)); cd.setAttribute('visibility', 'visible'); }
    else cd.setAttribute('visibility', 'hidden');
    const val = v == null ? '–' : m === 'v' && FOOT.has(d.category)
      ? `${fmt.pace(rawY[i])} ${fmt.paceUnit()}` : `${num(v, m === 'v' ? 1 : 0)} ${conv[1]}`;
    tip.innerHTML = `<b>${val}</b> · ${num(xs[i], 2)} ${fmt.distUnit()} · ${fmt.clock(t.t[i])}`;
    tip.hidden = false;
    const r = svg.getBoundingClientRect(), half = tip.offsetWidth / 2;
    tip.style.left = `${Math.min(Math.max(half, px / W * r.width), r.width - half)}px`;
    tip.style.top = `${-tip.offsetHeight - 4}px`;
    map.getSource('cursor')?.setData({ type: 'Feature', properties: { category: d.category }, geometry: { type: 'Point', coordinates: [t.lon[i], t.lat[i]] } });
  };
  const hide = () => {
    cx.setAttribute('visibility', 'hidden'); cd.setAttribute('visibility', 'hidden'); tip.hidden = true;
    map.getSource('cursor')?.setData(EMPTY);
  };
  box.onpointermove = e => show(e.clientX);
  box.onpointerdown = e => show(e.clientX);
  box.onpointerleave = hide;
  box.onpointercancel = hide;
}
let resizeTimer;
addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => state.detail && drawChart(state.detail), 120);
});

// ------------------------------------------------------------ phone bottom sheet
const SHEETS = ['peek', 'half', 'full'];
const sheetPx = s => ({ peek: 0.34 * innerHeight, half: 0.55 * innerHeight, full: innerHeight - 64 })[s];
function setSheet(s) {
  const p = $('panel');
  SHEETS.forEach(x => p.classList.toggle(`sheet-${x}`, x === s));
  p.style.removeProperty('--sheet-h');
}
(() => {
  const p = $('panel'), h = $('handle');
  let startY = 0, startH = 0, moved = false;
  h.addEventListener('pointerdown', e => {
    startY = e.clientY; startH = p.getBoundingClientRect().height; moved = false;
    h.setPointerCapture(e.pointerId); p.classList.add('dragging');
  });
  h.addEventListener('pointermove', e => {
    if (!h.hasPointerCapture(e.pointerId)) return;
    const dy = startY - e.clientY;
    if (Math.abs(dy) > 4) moved = true;
    p.style.setProperty('--sheet-h', `${Math.max(120, Math.min(innerHeight - 40, startH + dy))}px`);
  });
  h.addEventListener('pointerup', e => {
    p.classList.remove('dragging');
    const cur = SHEETS.find(x => p.classList.contains(`sheet-${x}`)) || 'peek';
    if (!moved) return setSheet(SHEETS[(SHEETS.indexOf(cur) + 1) % SHEETS.length]);
    const hNow = p.getBoundingClientRect().height;
    setSheet(SHEETS.reduce((best, x) => (Math.abs(sheetPx(x) - hNow) < Math.abs(sheetPx(best) - hNow) ? x : best), 'peek'));
  });
})();
$('search').addEventListener('focus', () => PHONE.matches && setSheet('full'));

// ------------------------------------------------------------ data
async function load(first = false) {
  let r;
  try { r = await fetch('api/activities', { cache: 'no-cache' }); } catch { r = null; }
  if (!r || r.status === 503) {
    $('totals').textContent = 'Loading activities from the database…';
    setTimeout(() => load(first), 2000);
    return;
  }
  const data = await r.json();
  state.acts = data.activities;
  state.byId = new Map(state.acts.map(a => [a.id, a]));
  state.tracks = data.tracks;
  state.fidOf = new Map(data.tracks.features.map(f => [f.properties.id, f.id]));
  const years = [...new Set(state.acts.map(a => new Date(a.start * 1000).getFullYear()))].sort((a, b) => b - a);
  $('year').innerHTML = '<option value="">All years</option>' + years.map(y => `<option${String(y) === state.year ? ' selected' : ''}>${y}</option>`).join('');
  const apply = () => {
    map.getSource('tracks')?.setData(state.tracks);
    applyFilter();
    if (first) {
      const b = homeBounds();
      if (b && !location.hash) fitTo(b, false);
      route();
    }
  };
  map.isStyleLoaded() ? apply() : map.once('idle', apply);
}
state.fidOf = new Map();
load(true);
setInterval(() => !state.selected && document.visibilityState === 'visible' && load(), 10 * 60 * 1000);
