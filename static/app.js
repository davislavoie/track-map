import * as maplibregl from './vendor/maplibre-gl.mjs';
import { createUi, ICONS } from './ui.js';
import { createFlight } from './flight.js';
import { createOrbit } from './orbit.js';
import { createSheet } from './sheet.js';
import { BASES, setup as setupBases, style as baseStyle } from './basemaps.js';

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

const MINE = !('public' in document.documentElement.dataset);   // false on the public map: the same page without anyone's activities (app/mode.py)
const DARK = matchMedia('(prefers-color-scheme: dark)');
const PHONE = matchMedia('(max-width: 720px)');
// ------------------------------------------------------------ state
const state = {
  acts: [], byId: new Map(), tracks: null,
  cats: new Set(CATS.map(c => c.key)), q: '',
  units: localStorage.getItem('units') || 'imperial',
  photo: localStorage.getItem('winter-photo') ?? '2023',   // Vermont's leaf-off photos on the Winter map: a year, or '' for none
  base: BASES.includes(localStorage.getItem('base-map')) ? localStorage.getItem('base-map') : [10, 11, 0, 1, 2, 3].includes(new Date().getMonth()) ? 'winter' : 'topo',
  names: localStorage.getItem('map-names') !== '0', roads: localStorage.getItem('map-roads') !== '0', contours: localStorage.getItem('map-contours') === '1',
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
setupBases(maplibregl);
const currentStyle = () => baseStyle(state.base, { feet: imperial(), dark: DARK.matches, names: state.names, roads: state.roads, contours: state.contours, photo: state.photo });
const map = new maplibregl.Map({
  container: 'map',
  style: currentStyle(),
  center: [-72.75, 44.4], zoom: 8,
  maxPitch: 87,                 // near ground level; orbit.js also keeps the camera above the point it turns around
  maxTileCacheZoomLevels: 10,   // keeps the tiles of a flight around
  clickTolerance: PHONE.matches ? 10 : 3,   // a fingertip wobbles more than 3 px, and then MapLibre drops the tap
  attributionControl: { compact: true },
});
// A source or layer added while the style is still loading throws "Style is not done loading" (seen now and then at startup
// and while the base map changes; nothing checked). Retry it once the map is ready, unless something added it meanwhile.
for (const [fn, has] of [['addSource', 'getSource'], ['addLayer', 'getLayer']]) {
  const orig = map[fn].bind(map);
  map[fn] = (a, b) => {
    try { return orig(a, b); } catch (e) {
      if (!/not done loading/i.test(e?.message || '')) throw e;
      const id = fn === 'addSource' ? a : a?.id;
      const t0 = performance.now();
      const retry = () => {
        if (!map.isStyleLoaded()) { if (performance.now() - t0 < 15000) setTimeout(retry, 100); return; }   // no event says "loaded" reliably
        if (map[has](id) || (fn === 'addLayer' && typeof a?.source === 'string' && !map.getSource(a.source))) return;
        try { orig(a, fn === 'addLayer' ? (b && map.getLayer(b) ? b : undefined) : b); } catch (err) { console.warn('map: could not add', id, err); }
      };
      setTimeout(retry, 100);
      return map;
    }
  };
}
const scale = new maplibregl.ScaleControl({ unit: state.units });
map.addControl(scale, 'bottom-left');
const here = new maplibregl.GeolocateControl({ positionOptions: { enableHighAccuracy: true }, trackUserLocation: true });   // its own button is hidden, ours presses it
map.addControl(here, 'top-right');

const darkBase = () => state.base === 'topo' && DARK.matches;      // the map itself is dark: lines get a dark edge
const casing = () => (darkBase() ? '#17181b' : '#ffffff');
const colorExpr = () => ['match', ['get', 'category'], ...CATS.flatMap(c => [c.key, color(c.key)]), color('other')];
const EMPTY = { type: 'FeatureCollection', features: [] };
const hovered = ['boolean', ['feature-state', 'hover'], false];

let ui = null;   // the frame around the map (ui.js), made once the layers list exists
const styleHooks = [];
const runHook = fn => { try { fn(map); } catch (e) { console.error('layer hook', e); } };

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
  const under = map.getStyle().layers.find(l => l.type === 'symbol')?.id;   // names stay readable on top of the tracks
  map.addLayer({ // a soft shadow lifts the line off any picture, white snow included
    id: 'tracks-shadow', type: 'line', source: 'tracks',
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': '#10151c', 'line-opacity': 0.4, 'line-blur': 3, 'line-width': ['interpolate', ['linear'], ['zoom'], 5, 4, 12, 9, 16, 13] },
  }, under);
  map.addLayer({
    id: 'tracks-casing', type: 'line', source: 'tracks',
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: {
      'line-color': casing(),
      'line-width': ['interpolate', ['linear'], ['zoom'], 5, ['case', hovered, 6, 3], 12, ['case', hovered, 8, 5.2], 16, ['case', hovered, 11, 8]],
    },
  }, under);
  map.addLayer({
    id: 'tracks', type: 'line', source: 'tracks',
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: {
      'line-color': colorExpr(),
      'line-width': ['interpolate', ['linear'], ['zoom'], 5, ['case', hovered, 3.5, 1.5], 12, ['case', hovered, 5, 2.8], 16, ['case', hovered, 7.5, 4.6]],
    },
  }, under);
  map.addLayer({ // wide invisible line: easy to tap
    id: 'tracks-hit', type: 'line', source: 'tracks',
    paint: { 'line-color': '#000', 'line-opacity': 0.01, 'line-width': 18 },
  }, under);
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
  if (!map.hasImage('sel-arrow')) map.addImage('sel-arrow', arrowImage(), { pixelRatio: 2 });
  map.addLayer({ // which way it went: small white chevrons along the line, like Strava's routes
    id: 'sel-arrows', type: 'symbol', source: 'sel', minzoom: 11,
    layout: { 'symbol-placement': 'line', 'symbol-spacing': 110, 'icon-image': 'sel-arrow', 'icon-size': ['interpolate', ['linear'], ['zoom'], 11, .85, 16, 1.15], 'icon-allow-overlap': true, 'icon-rotation-alignment': 'map' },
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
  styleHooks.forEach(runHook);
}

/** A chevron pointing right (along the line), white with a soft dark edge, for 'sel-arrows'. */
function arrowImage() {
  const c = document.createElement('canvas'); c.width = c.height = 28;
  const g = c.getContext('2d');
  g.lineCap = g.lineJoin = 'round';
  g.beginPath(); g.moveTo(10, 6); g.lineTo(18, 14); g.lineTo(10, 22);
  g.strokeStyle = 'rgba(0,0,0,.55)'; g.lineWidth = 7; g.stroke();
  g.strokeStyle = '#fff'; g.lineWidth = 3.5; g.stroke();
  return g.getImageData(0, 0, 28, 28);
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
// flyTo({padding}) leaves its padding behind, and the next fitBounds would add its own to it
map.on('moveend', () => { const p = map.getPadding(); if (!map.isMoving() && (p.left || p.top || p.right || p.bottom)) { const c = map.unproject([map.getContainer().clientWidth / 2, map.getContainer().clientHeight / 2]); map.jumpTo({ center: c, padding: { top: 0, right: 0, bottom: 0, left: 0 } }); } });
map.once('idle', () => document.querySelector('.maplibregl-ctrl-attrib')?.classList.remove('maplibregl-compact-show'));   // starts folded

function setBase(base) {
  state.base = base;
  localStorage.setItem('base-map', base);
  map.setStyle(currentStyle(), { diff: false }); // overlay is re-added on style.load
}
DARK.addEventListener('change', () => (state.base === 'topo' ? setBase('topo') : recolor()));

// ------------------------------------------------------------ 3D terrain
// Real relief is barely visible from far out, so it's stronger there and close to natural up close.
const exaggeration = z => +(z >= 12.5 ? 1.3 : z <= 8 ? 3.5 : 3.5 - (z - 8) / 4.5 * 2.2).toFixed(1);
// The flat (2D) map keeps the terrain too, seen from straight above, like Strava's: the camera has perspective, so when you pan the
// peaks slide a touch faster than the valleys and the map feels 3D (Davis, 30 Dec). Gentler than the tilted view.
const flatExaggeration = z => +(z >= 13 ? 1.5 : z <= 9 ? 2.4 : 2.4 - (z - 9) / 4 * .9).toFixed(2);
const wantExaggeration = z => (state.terrain ? exaggeration(z) : flatExaggeration(z));
map.on('moveend', () => {   // also after the first jump to a saved or shared view
  const t = map.getTerrain(), want = wantExaggeration(map.getZoom());
  if (t && !flight && Math.abs(t.exaggeration - want) >= (state.terrain ? 0.2 : 0.05)) map.setTerrain({ source: 'dem', exaggeration: want });
});
function skyFor() {
  return darkBase()
    ? { 'sky-color': '#0d1726', 'horizon-color': '#24324a', 'fog-color': '#1a2333', 'sky-horizon-blend': 0.6, 'horizon-fog-blend': 0.6, 'fog-ground-blend': 0.4, 'atmosphere-blend': 0.6 }
    : ['winter', 'mono'].includes(state.base)
      ? { 'sky-color': '#5f9bd8', 'horizon-color': '#f3d9c4', 'fog-color': '#e9eef4', 'sky-horizon-blend': 0.7, 'horizon-fog-blend': 0.7, 'fog-ground-blend': 0.55, 'atmosphere-blend': 0.8 }   // cold morning, low sun
      : { 'sky-color': '#7fb4e6', 'horizon-color': '#e7eef5', 'fog-color': '#eef2f6', 'sky-horizon-blend': 0.5, 'horizon-fog-blend': 0.6, 'fog-ground-blend': 0.3, 'atmosphere-blend': 0.7 };
}
/** Straight into 3D, no camera swing: the gesture itself does the tilting. Mouse (orbit.js) and touch both come here. */
function go3D() {
  state.terrain = true;
  localStorage.setItem('terrain', '1');
  applyTerrain(false);
  if (state.detail) renderFlyButton();
}
// Touch: two-finger twist turns and two-finger swipe tilts, flat or 3D. A tilt on a flat map goes 3D.
map.touchPitch.enable(); map.touchZoomRotate.enableRotation();
let twoFingers = false;
for (const ev of ['touchstart', 'touchmove', 'touchend', 'touchcancel']) addEventListener(ev, e => { twoFingers = e.touches.length > 1; }, { passive: true });
map.on('pitch', () => { if (twoFingers && !state.terrain && map.getPitch() > 5) go3D(); });
createOrbit({ map, MercatorCoordinate: maplibregl.MercatorCoordinate, busy: () => !!flight, before3D: go3D, is3D: () => state.terrain });   // mouse: right-drag or ctrl-drag turns and tilts around the point under the mouse

// Middle button drags the map, like the left one (MapLibre only pans with the left button). Short glide on release.
{
  const box = map.getCanvasContainer();
  let last = null, vel = [0, 0], t0 = 0;
  box.addEventListener('mousedown', e => {
    if (e.button !== 1) return;
    e.preventDefault();                       // no browser auto-scroll
    map.stop();
    last = [e.clientX, e.clientY]; vel = [0, 0]; t0 = performance.now();
    box.classList.add('mid-pan');
  });
  box.addEventListener('auxclick', e => { if (e.button === 1) e.preventDefault(); });
  window.addEventListener('mousemove', e => {
    if (!last) return;
    const d = [e.clientX - last[0], e.clientY - last[1]], now = performance.now(), dt = Math.max(1, now - t0);
    map.panBy([-d[0], -d[1]], { animate: false });
    vel = [.6 * vel[0] + .4 * d[0] / dt, .6 * vel[1] + .4 * d[1] / dt];
    last = [e.clientX, e.clientY]; t0 = now;
  });
  window.addEventListener('mouseup', e => {
    if (e.button !== 1 || !last) return;
    last = null;
    box.classList.remove('mid-pan');
    const speed = Math.hypot(...vel);
    if (speed > .3 && performance.now() - t0 < 80) map.panBy([-vel[0] * 260, -vel[1] * 260], { duration: 500, easing: t => 1 - (1 - t) ** 3 });
  });
}
function applyTerrain(animate = true) {
  if (!map.getSource('dem')) return;
  ui?.show3D();
  if (state.terrain) {
    map.setTerrain({ source: 'dem', exaggeration: exaggeration(map.getZoom()) });
    try { map.setSky(skyFor()); } catch { /* older styles */ }
    if (animate && map.getPitch() < 30) map.easeTo({ pitch: 62, bearing: map.getBearing() || -15, duration: 900 });
  } else {
    stopFlight();
    map.setTerrain({ source: 'dem', exaggeration: flatExaggeration(map.getZoom()) });   // still there, seen from above (see flatExaggeration)
    if (animate) map.easeTo({ pitch: 0, bearing: 0, duration: 700 });
  }
}
function toggle3D() {
  state.terrain = !state.terrain;
  localStorage.setItem('terrain', state.terrain ? '1' : '0');
  applyTerrain(true);
  if (state.detail) renderFlyButton();
}

// Fly-through: camera follows the selected track in 3D.
// Fly-through: flight.js plans a smooth camera path, fetches the tiles ahead and draws the player.
let flight = null, panelBefore = null;
const flyer = createFlight({
  map, color, fmt: { dist: m => fmt.dist(m), elev: m => fmt.elev(m) },
  terrain: () => ({ source: 'dem', exaggeration: 1.3 }),
  phone: () => PHONE.matches,
  mount: el => ui.setDock(el, 'flight'), unmount: () => ui.setDock(null, 'flight'),
  onState(s, { line, finished }) {
    flight = s === 'stopped' ? null : flyer;
    if (s === 'preparing') { panelBefore = ui.panelSize(); ui.setPanel('hidden'); }
    if (s === 'stopped') { if (panelBefore) ui.setPanel(panelBefore); panelBefore = null; if (finished && line?.bbox) fitTo(line.bbox); placeMarkers(); }
    renderFlyButton();
  },
});
function stopFlight() { flyer.stop(); }
/** Fly along the open activity, or along line = {coords: [[lon, lat]...], category, bbox}. */
function startFlight(line) {
  const d = line ? { category: line.category, bbox: line.bbox, coords: line.coords, style: 'ski' }
    : state.detail && { category: state.detail.category, bbox: state.detail.bbox, track: state.detail.track };
  if (!d) return;
  if (!state.terrain) { state.terrain = true; localStorage.setItem('terrain', '1'); applyTerrain(false); }
  flyer.play(d);
}
function renderFlyButton() { const b = document.getElementById('fly'); if (!b) return; b.textContent = flight ? 'Stop' : 'Fly through in 3D'; b.setAttribute('aria-pressed', !!flight); }
document.getElementById('fly').addEventListener('click', () => (flight ? stopFlight() : startFlight()));

// ------------------------------------------------------------ filters
function matches(a, { ignoreCats = false } = {}) {
  if (!ignoreCats && !state.cats.has(a.category)) return false;
  if (state.q) {
    const hay = `${a.name} ${a.location || ''} ${typeLabel(a.type)}`.toLowerCase();
    if (!state.q.split(/\s+/).every(w => hay.includes(w))) return false;
  }
  return true;
}

function applyFilter() {
  state.visible = state.acts.filter(a => matches(a));
  if (map.getLayer('tracks')) {
    const ids = state.visible.map(a => a.id);
    const f = ['in', ['get', 'id'], ['literal', state.showTracks ? ids : []]];   // "My tracks" off: none (an opened one still shows)
    for (const id of ['tracks-shadow', 'tracks-casing', 'tracks']) map.setFilter(id, f);
    // the tap target follows what you can see: the heatmap alone is still made of your tracks, so a tap on it opens one
    const heat = map.getLayer('heat') && map.getLayoutProperty('heat', 'visibility') !== 'none';
    map.setFilter('tracks-hit', ['in', ['get', 'id'], ['literal', state.showTracks || heat ? ids : []]]);
    const dim = state.selected ? 0.3 : 1;
    map.setPaintProperty('tracks', 'line-opacity', dim);
    map.setPaintProperty('tracks-casing', 'line-opacity', dim);
    map.setPaintProperty('tracks-shadow', 'line-opacity', dim * 0.4);
  }
  renderChips();
  renderPills();
  renderList();
}

let lastCat = null;
/** Like a file list: click = only this one (again = all), Ctrl = add or remove, Shift = range from the last one. */
function pickCats(now, k, { order, from, range, toggle }) {
  const all = new Set(CATS.map(c => c.key));
  if (range) {
    const a = Math.max(0, order.indexOf(from ?? order[0])), b = order.indexOf(k);
    const span = order.slice(Math.min(a, b), Math.max(a, b) + 1);
    return new Set(toggle ? [...now, ...span] : span);
  }
  if (toggle) {
    const next = new Set(now);
    next.has(k) ? next.delete(k) : next.add(k);
    return next;
  }
  return now.size === 1 && now.has(k) ? all : new Set([k]);
}

/** The pills say what is being shown. */
function renderPills() {
  if (!pills) return;
  const on = CATS.filter(c => state.cats.has(c.key)), all = on.length === CATS.length;
  pills.sports?.set(all ? 'All sports' : on.length === 1 ? on[0].label : `${on.length} sports`, !all, all ? null : () => { state.cats = new Set(CATS.map(c => c.key)); applyFilter(); });
}
let pills = null;

function renderChips() {
  const counts = {};
  for (const a of state.acts) if (matches(a, { ignoreCats: true })) counts[a.category] = (counts[a.category] || 0) + 1;
  $('chips').innerHTML = CATS.filter(c => counts[c.key] || state.cats.has(c.key) && state.acts.some(a => a.category === c.key)).map(c => `
    <button class="chip" data-cat="${c.key}" aria-pressed="${state.cats.has(c.key)}" style="--c:var(--c-${c.key})"
      title="Click: only ${esc(c.label)} · Ctrl-click: add or remove · Shift-click: a range">
      <span class="dot"></span>${esc(c.label)}<span class="n">${counts[c.key] || 0}</span>
    </button>`).join('');
}
$('chips').addEventListener('click', e => {
  const b = e.target.closest('.chip');
  if (!b) return;
  const k = b.dataset.cat;
  state.cats = pickCats(state.cats, k, {
    order: [...$('chips').children].map(x => x.dataset.cat), from: lastCat,
    range: e.shiftKey, toggle: e.ctrlKey || e.metaKey || e.pointerType === 'touch', // phones have no Ctrl key
  });
  if (!e.shiftKey) lastCat = k;
  applyFilter();
});
$('chips').addEventListener('mousedown', e => e.shiftKey && e.preventDefault()); // no text selection
let tabBeforeSearch = null;   // typing shows the results (on the Activities tab) from any tab; clearing goes back
$('search').addEventListener('input', e => {
  state.q = e.target.value.trim().toLowerCase(); applyFilter();
  if (state.q && tab !== 'activities') { tabBeforeSearch = tab; showTab('activities'); }
  else if (!state.q) { const back = tabBeforeSearch ?? (MINE ? null : HOME); tabBeforeSearch = null; if (back && back !== tab) showTab(back); }
});
$('units').addEventListener('click', () => {
  state.units = imperial() ? 'metric' : 'imperial';
  localStorage.setItem('units', state.units);
  showUnits();
  scale.setUnit(state.units);
  setBase(state.base);   // contours and peak heights are in the map itself
  renderList();
  if (state.detail) renderDetail(state.detail);
});
function showUnits() { $('units').innerHTML = `<span class="${imperial() ? 'on' : ''}">mi</span><span class="${imperial() ? '' : 'on'}">km</span>`; }
showUnits();

// ------------------------------------------------------------ list
const cover = new Map();   // activity -> its first photo
function renderList() {
  const v = state.visible;
  const dist = v.reduce((s, a) => s + (a.stats.distance || 0), 0);
  const gain = v.reduce((s, a) => s + (a.stats.gain || 0), 0);
  const time = v.reduce((s, a) => s + (a.stats.moving || 0), 0);
  $('totals').textContent = `${num(v.length)} ${v.length === 1 ? 'activity' : 'activities'} · ${fmt.dist(dist)} · ${fmt.elev(gain)} up · ${Math.round(time / 3600)} h`;
  const q = $('search').value.trim();   // a search that matches no activity: no "0 activities" line, no "no match" row (the places are the answer)
  $('totals').hidden = !!q && !v.length;
  $('list').innerHTML = v.length ? v.map(a => `
    <li><button class="item" data-id="${esc(a.id)}" style="--c:var(--c-${a.category})">
      <span class="bar"></span>
      <span class="name">${esc(a.name)}</span>
      <span class="when">${fmt.date(a.start)}</span>${cover.has(a.id) ? `
      <img class="cover" loading="lazy" alt="" src="api/photos/${cover.get(a.id)}/thumbnail">` : ''}
      <span class="sub">${esc(typeLabel(a.type))} · ${fmt.dist(a.stats.distance)} · ${fmt.elev(a.stats.gain)} · ${fmt.dur(a.stats.moving)}${a.photos ? ` · ${a.photos} ${a.photos === 1 ? 'photo' : 'photos'}` : ''}</span>
    </button></li>`).join('') : (q ? '' : '<li class="empty">No activities match these filters.</li>');
}
$('list').addEventListener('click', e => {
  const b = e.target.closest('.item');
  if (b) navigate(b.dataset.id);
});
$('list').addEventListener('pointerover', e => {   // a real mouse only: iOS turns hover effects into a lost first tap
  if (e.pointerType !== 'mouse') return;
  const b = e.target.closest('.item');
  setHover(b ? b.dataset.id : null, false);
});
$('list').addEventListener('mouseleave', () => setHover(null, false));

// ------------------------------------------------------------ hover + click on the map
const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12, maxWidth: '260px', className: 'track-tip' });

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

// Touch: a finger drifts a few pixels during a tap and the browser then sends no click at all, so a short touch that stays
// within 16 px is a tap here. It runs after the other touchend listeners (routes, long press) have had their say, and the
// browser's own click, when one follows, is ignored.
let tap = null, tappedAt = -1e9;
map.on('touchstart', e => { tap = e.points?.length === 1 ? { x: e.point.x, y: e.point.y, t: performance.now() } : null; });
map.on('touchmove', e => { if (tap && (e.points?.length !== 1 || Math.hypot(e.point.x - tap.x, e.point.y - tap.y) > 16)) tap = null; });
map.on('touchend', e => {
  const t = tap; tap = null;
  if (!t || performance.now() - t.t > 450) return;      // longer is a press (here.js) or a slow drag
  tappedAt = performance.now();
  const point = new maplibregl.Point(t.x, t.y);
  setTimeout(() => onTap({ point, lngLat: map.unproject(point), originalEvent: e.originalEvent, preventDefault() {} }));
});
map.on('click', e => { if (performance.now() - tappedAt > 700) onTap(e); });
function onTap(e) {
  hidePicker();
  dispatchEvent(new Event('trackmap:tap'));
  if (clickHandlers.some(fn => fn(e))) return; // a feature used this tap
  const ids = map.getLayer('tracks-hit') ? idsAt(e.point, PHONE.matches ? 12 : 8).filter(id => state.byId.has(id)) : [];   // no tracks layer: trails and rivers still answer
  if (ids.length === 1) navigate(ids[0]);
  else if (ids.length > 1) showPicker(ids, e.point);
  else if (lineHandlers.some(fn => fn(e))) return;
  // a tap or click on empty map closes the open activity (not on a photo bubble or other marker, which sit over the map)
  else if (state.selected && !e.originalEvent?.target?.closest?.('.maplibregl-marker, .maplibregl-popup')) navigate(null);
  else if (!e.originalEvent?.target?.closest?.('.maplibregl-marker, .maplibregl-popup')) fold();
}

const clickHandlers = [], lineHandlers = [], holdHandlers = [];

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
  const v = $('viewer');
  if (v.open && v.classList.contains('docked') && !e.target.closest?.('input, select, textarea')) {   // beside the panel: no focus trap, so keys come here
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); openPhoto(shown + (e.key === 'ArrowRight' ? 1 : -1)); }
    if (e.key === 'Escape') v.close();
    return;
  }
  if (e.key !== 'Escape' || v.open) return; // Escape closes the full-screen viewer by itself
  if (!$('picker').hidden) hidePicker();
  else if (state.selected) navigate(null);
  else fold();
});

// ------------------------------------------------------------ routing (#/a/<id>, back button works on phones)
function navigate(id) {
  if (id && searching()) endSearch({ restore: false, clear: false });   // a result: show it, keep the query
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
  if (id === state.selected && state.detail) {   // clicked again: bring its page back if it was put away
    reveal();
    if (PHONE.matches && sheet?.index === 0) setSheet('half');
    return;
  }
  stopFlight();
  clearPhotos();
  state.selected = id;
  showTab('activities');
  reveal();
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
  loadPhotos(id);
}

function clearSelection() {
  stopFlight();
  clearPhotos();
  state.selected = state.detail = null;
  placeMarkers();
  $('detail-view').hidden = true;
  $('list-view').hidden = tab !== 'activities';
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
    const h = sheet ? detents()[1] + 30 : innerHeight * 0.3;   // above the quarter sheet
    return { top: 70, left: 30, right: 64, bottom: Math.min(h, innerHeight * 0.55) + 24 };
  }
  return { top: 80, right: 60, bottom: 60 + (parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--dock')) || 0), left: ui?.panelSize() === 'hidden' ? 90 : $('panel').getBoundingClientRect().right + 80 };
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
  // a small tick on the baseline for each photo taken during the activity, where it was along the track
  const ticks = pics.map((p, i) => {
    if (p.at == null) return '';
    const px = X(imperial() ? p.at / 1609.344 : p.at / 1000).toFixed(1);
    return `<line class="ptick" data-pi="${i}" x1="${px}" x2="${px}" y1="${H - P.b}" y2="${H - P.b - 8}"/>`;
  }).join('');
  box.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${m === 'e' ? 'Elevation' : m === 'hr' ? 'Heart rate' : 'Speed'} over distance">
      ${yt.map(v => `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${Y(v)}" y2="${Y(v)}"/>
        <text class="tick" x="${P.l - 6}" y="${Y(v) + 4}" text-anchor="end">${num(v)}</text>`).join('')}
      ${xt.filter(v => v <= x1 + 1e-9).map((v, i) => `<text class="tick" x="${X(v)}" y="${H - 4}" text-anchor="${i ? 'middle' : 'start'}">${num(v, v % 1 ? 1 : 0)}${i ? '' : ` ${fmt.distUnit()}`}</text>`).join('')}
      ${m === 'e' ? `<path class="area" d="${area}" fill="${c}"/>` : ''}
      <path class="ln" d="${line}" stroke="${c}"/>
      ${ticks}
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

// ------------------------------------------------------------ photos (from Immich, through this server)
const photoUrl = (p, size) => `api/photos/${encodeURIComponent(p.id)}/${size}`;
let pics = [], markers = [], shown = 0;
let everyPic = [], roll = []; // all photos on the map; the ones the viewer is stepping through
let wantPhoto = null;         // a photo pin was clicked: open this one once its activity's photos are in

function clearPhotos() {
  pics = [];
  markers.forEach(m => m.remove());
  markers = [];
  $('d-photos').hidden = true;
  $('d-strip').innerHTML = '';
  if ($('viewer').open) $('viewer').close();
}

async function loadPhotos(id) {
  let list = [];
  try {
    const r = await fetch(`api/activities/${encodeURIComponent(id)}/photos`);
    if (r.ok) list = await r.json();
  } catch { /* the map works without photos */ }
  if (state.selected !== id || !list.length) return;
  pics = list;
  const n = pics.length, PLAY = '<span class="play" aria-hidden="true"><svg viewBox="0 0 10 10" width="10" height="10"><path d="M1 0.5 9.5 5 1 9.5Z" fill="currentColor"/></svg></span>';
  const tile = (p, i, cls) => `<button class="${cls}" data-i="${i}" aria-label="${p.type === 'video' ? 'Video' : 'Photo'} ${i + 1} of ${n}"><img loading="lazy" alt="" src="${photoUrl(p, 'thumbnail')}"${cls === 'lead' ? ` data-sharp="${photoUrl(p, 'preview')}"` : ''}>${p.type === 'video' ? PLAY : ''}</button>`;
  $('d-photos').hidden = false;
  $('d-photos-title').textContent = `Photos (${n})`;
  $('d-strip').innerHTML = tile(pics[0], 0, 'lead') + (n > 1 ? `<div class="strip">${pics.slice(1).map((p, k) => tile(p, k + 1, '')).join('')}</div>` : '');
  const lead = $('d-strip').querySelector('[data-sharp]');   // sharp version of the big one once the page has settled
  if (lead) setTimeout(() => { const im = new Image(); im.onload = () => { lead.src = im.src; }; im.src = lead.dataset.sharp; }, 400);
  if (state.detail) drawChart(state.detail); // the profile gets its photo ticks
  placeMarkers();
  if (wantPhoto) openWanted();
}

// One marker per spot: photos closer than 46 px on screen share one, with a count (60 px with no activity open, so the map stays calm).
// With no activity open: every photo in view (the "Photos" layer), following the year filter.
function placeMarkers() {
  markers.forEach(m => m.remove());
  const groups = [], box = map.getBounds();
  const overview = !state.selected;
  const list = !overview ? pics.filter(p => p.lat != null) : !showPhotos || tab === 'plan' ? [] : everyPic.filter(p => box.contains([p.lon, p.lat]));
  list.forEach((p, i) => {
    const at = map.project([p.lon, p.lat]);
    const g = groups.find(x => Math.hypot(x.at.x - at.x, x.at.y - at.y) < (overview ? 60 : 46));
    g ? g.items.push(i) : groups.push({ at, items: [i] });
  });
  markers = groups.map(({ items }) => {
    const p = list[items.at(overview ? -1 : 0)], el = document.createElement('button'); // overview: newest on top
    el.className = 'photo-pin';
    el.setAttribute('aria-label', items.length > 1 ? `${items.length} photos here` : 'Photo');
    el.innerHTML = `<img alt="" src="${photoUrl(p, 'thumbnail')}">${items.length > 1 ? `<span>${items.length}</span>` : ''}`;
    el.addEventListener('click', e => {
      e.stopPropagation();
      if (!overview) return openPhoto(pics.indexOf(list[items[0]]), pics);
      if (p.activity && state.byId.has(p.activity)) {   // its activity on the left, the photo beside it, then step through that day's photos
        wantPhoto = p.id;
        return state.selected === p.activity && pics.length ? openWanted() : navigate(p.activity);
      }
      openPhoto(0, items.map(i => list[i]).reverse());
    });
    return new maplibregl.Marker({ element: el }).setLngLat([p.lon, p.lat]).addTo(map);
  });
}
map.on('moveend', () => { if ((pics.length || (!state.selected && everyPic.length)) && !flight) placeMarkers(); });

function openWanted() { const i = pics.findIndex(p => p.id === wantPhoto); wantPhoto = null; if (i >= 0) openPhoto(i, pics); }
/** An activity's photos open centred over the map on a big screen, the activity still in the panel; anything else (and phones) full screen. */
function openPhoto(i, list = roll) {
  const beside = list === pics && !PHONE.matches, v = $('viewer');
  if (v.open && v.classList.contains('docked') !== beside) v.close();
  v.classList.toggle('docked', beside);
  roll = list;
  shown = (i + roll.length) % roll.length;
  const p = roll[shown];
  $('v-img').src = photoUrl(p, 'preview');
  $('v-cap').textContent = [
    `${shown + 1} of ${roll.length}`,
    roll === pics ? new Date(p.t * 1000).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : fmt.longDate(p.t),
    p.approx ? 'place from your track' : p.at != null && `${fmt.dist(p.at)} in`, p.camera,
  ].filter(Boolean).join(' · ');
  $('v-open').href = `http://${location.hostname}:2283/photos/${encodeURIComponent(p.id)}`;
  const act = roll !== pics && state.byId.get(p.activity);
  $('v-act').hidden = !act;
  if (act) { $('v-act').textContent = act.name; $('v-act').onclick = () => { $('viewer').close(); navigate(act.id); }; }
  $('v-prev').hidden = $('v-next').hidden = roll.length < 2;
  if (!v.open) {
    beside ? v.show() : v.showModal();
    if (beside) { const a = state.byId.get(state.selected); if (a?.bbox) fitTo(a.bbox); }   // the track, in the map left beside the photo
  }
  if (beside) markPhoto(shown);
  [1, -1].forEach(k => { new Image().src = photoUrl(roll[(shown + k + roll.length) % roll.length], 'preview'); });
}
/** The photo on show: its thumbnail lit and scrolled to, its tick on the profile, a dot where it was taken. */
function markPhoto(i) {
  clearHover();
  const b = $('d-strip').querySelector(`[data-i="${i}"]`), p = pics[i];
  b?.classList.add('on'); b?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' });
  $('d-chart').querySelector(`.ptick[data-pi="${i}"]`)?.classList.add('on');
  if (p?.lat != null) map.getSource('cursor')?.setData({ type: 'Feature', properties: { category: state.detail?.category }, geometry: { type: 'Point', coordinates: [p.lon, p.lat] } });
}
$('viewer').addEventListener('close', () => {
  if (!$('viewer').classList.contains('docked')) return;
  $('viewer').classList.remove('docked'); clearHover();
  const a = state.byId.get(state.selected); if (a?.bbox) fitTo(a.bbox);   // the whole map again
});
$('d-strip').addEventListener('click', e => {
  const b = e.target.closest('button');
  if (b) openPhoto(+b.dataset.i, pics);
});
// hovering a thumbnail: the map's cursor dot goes to its place (if it has one) and its tick lights up on the profile
function clearHover() {
  $('d-strip').querySelectorAll('.on').forEach(x => x.classList.remove('on'));
  $('d-chart').querySelectorAll('.ptick.on').forEach(x => x.classList.remove('on'));
  map.getSource('cursor')?.setData(EMPTY);
}
$('d-strip').addEventListener('pointerover', e => {   // a real mouse only (see #list)
  if (e.pointerType !== 'mouse') return;
  const b = e.target.closest('[data-i]');
  clearHover();
  if (b) markPhoto(+b.dataset.i);
});
$('d-strip').addEventListener('mouseleave', () => { clearHover(); if ($('viewer').open && roll === pics) markPhoto(shown); });
$('v-close').addEventListener('click', () => $('viewer').close());
$('v-prev').addEventListener('click', () => openPhoto(shown - 1));
$('v-next').addEventListener('click', () => openPhoto(shown + 1));
$('viewer').addEventListener('click', e => { if (e.target === $('viewer')) $('viewer').close(); });
$('viewer').addEventListener('keydown', e => {
  if (e.key === 'ArrowLeft') openPhoto(shown - 1);
  if (e.key === 'ArrowRight') openPhoto(shown + 1);
});
let swipeX = null;
$('viewer').addEventListener('touchstart', e => { swipeX = e.touches.length === 1 ? e.touches[0].clientX : null; }, { passive: true });
$('viewer').addEventListener('touchend', e => {
  if (swipeX == null || roll.length < 2) return;
  const dx = e.changedTouches[0].clientX - swipeX;
  if (Math.abs(dx) > 50) openPhoto(shown + (dx < 0 ? 1 : -1));
  swipeX = null;
});

let resizeTimer;
addEventListener('resize', () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => state.detail && drawChart(state.detail), 120);
});

// ------------------------------------------------------------ phone bottom sheet (sheet.js): a floating card over the map with four
// detents. It covers the map buttons; nothing on the map moves or resizes when it does (Davis, 30-31 Dec).
const SHEETS = ['down', 'peek', 'full'];   // collapsed (grabber + tabs), the middle (40%), full. Features may still say 'half': a third.
const TABS_H = 62, GRAB_H = 16;   // style.css #tabbar height, the grabber strip above the card's content
const probe = Object.assign(document.createElement('div'), { style: 'position:fixed;visibility:hidden;pointer-events:none;padding:env(safe-area-inset-top) 0 env(safe-area-inset-bottom)' });
document.body.append(probe);
// iOS home-screen app with the translucent status bar (WebKit bug 313800): the page's bottom edge is unreliable. It starts
// 59 pt short of the screen and may or may not grow to full height a moment later, sometimes without an event (Davis's logs,
// 31 Dec: both happened). So in the home-screen app nothing is anchored to the bottom edge: the map is exactly the screen's
// height and the sheet and Create route are placed from the top (--app-h, html.app-standalone in style.css). The screen's
// height doesn't change, so whichever state iOS is in, everything lands in the same place.
const STANDALONE = () => navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;
const APP_H = () => !STANDALONE() ? 0 : innerHeight > innerWidth ? Math.max(screen.height, screen.width) : Math.min(screen.height, screen.width);
const VGAP = () => (APP_H() ? Math.max(0, APP_H() - innerHeight) : 0);   // for the debug log only
const setAppH = () => {
  const h = APP_H();
  document.documentElement.classList.toggle('app-standalone', !!h);
  if (h) document.documentElement.style.setProperty('--app-h', `${h}px`);
};
setAppH(); addEventListener('orientationchange', () => setTimeout(() => { setAppH(); if (sheet) sizeSheet(); }, 300)); addEventListener('resize', setAppH);
const insets = () => { const cs = getComputedStyle(probe); return { S: parseFloat(cs.paddingBottom) || 0, T: parseFloat(cs.paddingTop) || 0 }; };
const searching = () => document.body.classList.contains('searching');
/** Visible card heights above the bottom of the sheet's frame (#sheet-wrap), ascending: collapsed, a third, full (Davis, 31 Dec).
    Searching, the frame runs from the top to just above the keyboard (searchFit), so full is what the visual viewport leaves. */
function detents() {
  const { S, T } = insets(), vv = window.visualViewport, typing = document.activeElement?.matches?.('input, textarea, select');
  const B = Math.max(S - 14, 8), down = GRAB_H + TABS_H;   // the search field only shows while searching (the map's search button opens it)
  // Searching, the frame runs from under the status bar to the layout bottom, BEHIND the keyboard: iOS 26 Safari leaves its floating
  // address pill out of visualViewport, so "flush with the visual viewport" left a band of map above the keyboard (Davis's debug log,
  // 31 Dec: vv 344 of 635). The list gets bottom padding (--kb) so its last row can scroll clear of the keyboard instead.
  if (searching()) { const full = Math.round((APP_H() || innerHeight) - (vv?.offsetTop || 0) - T - 8); return [down, Math.min(full - 60, down + 120), full]; }
  void typing; const V = APP_H() || innerHeight;   // the keyboard never resizes the sheet outside search (it came back too small after Cancel)
  const full = Math.round(V - T - 10 - B), third = Math.min(full - 60, Math.max(Math.round(V * 0.4) - B, down + 150));   // Davis lives here: 40%
  return [down, third, full];
}
let sheet = null;
const keepSheet = () => { if (PHONE.matches && sheet && !searching()) localStorage.setItem('sheet', JSON.stringify({ tab, i: sheet.index })); };
function setSheet(s) {
  const i = typeof s === 'number' ? s : s === 'half' ? 1 : SHEETS.indexOf(s);
  if (!PHONE.matches || !sheet || i < 0) return;
  sheet.go(i);
}
function sizeSheet() {
  if (!PHONE.matches) { $('panel').style.transform = ''; return; }
  document.documentElement.style.setProperty('--sheet-full', `${detents()[2]}px`);
  sheet.refresh();
}
function initSheet() {   // after the tabs exist
  const p = $('panel');
  sheet = createSheet({
    el: p, detents,
    grabs: [$('handle'), $('panel-top'), $('sheet-head'), $('tabbar')],
    scroller: () => [...p.children].find(x => x.tagName === 'SECTION' && !x.hidden),
    enabled: () => PHONE.matches,
    onDragStart: () => { if (document.activeElement === $('search')) $('search').blur(); },   // a drag puts the keyboard away
    onSettle(i) {
      p.dataset.detents = detents().join(' ');   // for tests/browser_phone.py
      SHEETS.forEach((x, k) => p.classList.toggle(`sheet-${x}`, k === i));
      if (searching() && i < 2) { endSearch(); return; }   // swiped down: search is over, back where it started
      if (searching() && i === 2) handOff();
      searchFit();
      keepSheet();
    },
  });
  sheet.bind(p); sheet.bind($('tabbar'), 'grab');
  const saved = JSON.parse(localStorage.getItem('sheet') || 'null');
  $('handle').addEventListener('click', () => { if (!sheet.wasDrag()) setSheet(sheet.index >= 2 ? 1 : sheet.index + 1); });
  $('handle').addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('handle').click(); } });
  document.documentElement.style.setProperty('--sheet-full', `${detents()[2]}px`);
  sheet.go(Math.min(saved?.i ?? 1, 2), { instant: true });
  addEventListener('resize', () => { clearTimeout(sizeSheet.t); sizeSheet.t = setTimeout(sizeSheet, 60); });
  PHONE.addEventListener('change', () => { sizeSheet(); if (PHONE.matches) sheet.go(sheet.index, { instant: true }); });
  const vvChange = () => { if (searching()) searchFit(); else { clearTimeout(sizeSheet.t); sizeSheet.t = setTimeout(sizeSheet, 60); } };
  visualViewport?.addEventListener('resize', vvChange);
  visualViewport?.addEventListener('scroll', () => searching() && searchFit());
  addEventListener('scroll', () => searching() && searchFit());   // iOS scrolls the page to show the focused field: undo it
  if (!PHONE.matches) p.style.transform = '';
}
// Phone search: the map's search button (top left) springs the sheet to full with the field under the grabber,
// hides the tab row and shows Cancel. iOS then brings up the keyboard and scrolls the page to show the field: the scroll is undone and
// the sheet's frame is fitted between the top of the screen and the keyboard (visual viewport), so the results fill exactly that space.
let fitFrame = 0;
function searchFit() {
  cancelAnimationFrame(fitFrame);
  fitFrame = requestAnimationFrame(() => {
    const w = $('sheet-wrap');
    if (!PHONE.matches || !searching()) { if (w.style.top) { w.style.top = ''; w.style.bottom = ''; } return; }
    if (scrollY || scrollX) scrollTo(0, 0);
    if (sheet?.dragging || sheet?.moving) return;   // a spring in flight: it lands on the same frame anyway
    // the frame runs from under the status bar down to the keyboard's top edge, exactly: no gap, no spring (it follows the keyboard)
    const vv = window.visualViewport, top = (vv?.offsetTop || 0) + insets().T + 8;
    w.style.top = `${top}px`; w.style.bottom = 'auto';
    document.documentElement.style.setProperty('--sheet-full', `${detents()[2]}px`);
    document.documentElement.style.setProperty('--kb', `${Math.max(0, Math.round(innerHeight - (vv ? vv.offsetTop + vv.height : innerHeight)))}px`);
    sheet?.refresh(true);
  });
}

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
  const apply = () => {
    map.getSource('tracks')?.setData(state.tracks);
    applyFilter();
    if (first) {
      const b = homeBounds();
      if (b && !location.hash) fitTo(b, false);
      route();
    }
  };
  // As soon as our layers exist: waiting for 'idle' would mean waiting for every background tile
  map.getSource('tracks') ? apply() : map.once('style.load', () => setTimeout(apply));
}
state.fidOf = new Map();
if (MINE) load(true);
if (MINE) setInterval(() => !state.selected && document.visibilityState === 'visible' && load(), 10 * 60 * 1000);

// ------------------------------------------------------------ features: tabs, layers, plug-ins
// Each static/features/<name>.js exports init(ctx). See ctx below for what they can use.
// Phone: a floating pill of tabs at the bottom (FINAL-SPEC "Tabs"); computer: the row under the search box. Same tabs, same order.
const TI = d => `<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const TAB_ICONS = {
  ski: TI('<path d="M2.5 19.5 9 8l3.5 6L15 10l6.5 9.5z"/><path d="M8 19.5c2-2.5 3.5-3 5-5.5" stroke-dasharray="1.6 2.2"/>'),
  weather: TI('<path d="M7 15a4 4 0 1 1 1-7.9A5 5 0 0 1 17.6 9 3.5 3.5 0 0 1 17 16H7z"/><path d="M8 19v.1M12 19v.1M16 19v.1M10 21.5v.1M14 21.5v.1"/>'),
  resorts: TI('<path d="M3 5l18-2"/><path d="M9 4.3V9M15 3.7V8"/><rect x="6" y="9" width="6" height="5" rx="1.2"/><rect x="12.5" y="8" width="5" height="4.5" rx="1.2"/><path d="M3 21l7-5 4 2 7-5"/>'),
  plan: TI('<circle cx="5" cy="18" r="2.2"/><circle cx="19" cy="6" r="2.2"/><path d="M7 17c5-1 2-7 6-8s3-2 4-2.5" stroke-dasharray="2.5 2.5"/>'),
  activities: TI('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>'),
  sky: TI('<circle cx="9" cy="12" r="3.5"/><path d="M9 4.5v1.5M9 18v1.5M2.5 12H4M3.9 6.9l1 1M3.9 17.1l1-1M14.1 6.9l-1 1"/><path d="M15 9.2a4.5 4.5 0 1 0 6 6 5 5 0 0 1-6-6z"/>'),
};
const tabs = [{ id: 'activities', label: 'Activities' }];   // on the public map: only the search results, without a button
const HOME = MINE ? 'activities' : 'ski';
let tab = 'activities';
const savedSheet = JSON.parse(localStorage.getItem('sheet') || 'null');
let phoneStart = PHONE.matches ? (MINE || savedSheet?.tab !== 'activities' ? savedSheet?.tab : null) || 'ski' : null;   // first launch: Ski; later the last tab

const inPill = t => !t.hidden && (MINE || t.id !== 'activities');
const pillTab = () => { const t = tabs.find(x => x.id === tab); return t?.parent || tab; };
function renderTabs() {
  const t = tabs.find(x => x.id === tab);
  $('tabs').hidden = tabs.length < 2 || !!t?.hidden;
  $('panel-top').hidden = !!t?.hidden && !PHONE.matches;
  $('tabs').innerHTML = tabs.filter(inPill).map(x => `<button role="tab" data-tab="${x.id}" aria-selected="${x.id === tab}">${esc(x.label)}</button>`).join('');
  $('tabbar').innerHTML = tabs.filter(inPill).map(x => `<button role="tab" type="button" data-tab="${x.id}" aria-selected="${x.id === pillTab()}">${TAB_ICONS[x.id] || ''}<span>${esc(x.label)}</span></button>`).join('');
  const searching = document.body.classList.contains('searching');
  document.body.className = document.body.className.replace(/\b(tab|page)-\S+/g, '').trim(); document.body.classList.add(`tab-${pillTab()}`, `page-${tab}`);
  $('sheet-title').textContent = t?.label || '';
  $('sheet-back').hidden = searching || !t?.parent;
  $('sheet-add').hidden = searching || tab !== 'plan' || !$('pill-create-route');
}
/** Something opened in the panel: bring it back if it was hidden (F or the edge tab); on a phone, lift a collapsed sheet. */
function reveal() {
  if (ui?.panelSize() === 'hidden') ui.setPanel('normal');
  if (PHONE.matches && sheet?.index === 0) setSheet(1);
}
/** Computer, nothing open: back to just the small search button. */
function fold() { if (!PHONE.matches && !state.selected && tab === 'activities' && !$('search').value && ui?.panelSize() === 'normal') ui.setPanel('hidden'); }
function showTab(id) {
  if (id === tab) return;
  const from = tabs.find(t => t.id === tab), to = tabs.find(t => t.id === id);
  if (!to) return;
  tab = id; // before navigate(), which looks at it
  if (id !== 'activities' && state.selected) navigate(null);
  if (from.el) from.el.hidden = true;
  if (to.el) to.el.hidden = false;
  $('list-view').hidden = id !== 'activities' || !!state.selected;
  if (id !== 'activities') $('detail-view').hidden = true;
  from.onHide?.();
  to.onShow?.();
  if (!state.selected) placeMarkers(); // they'd be in the way of planning
  renderTabs();
  if (PHONE.matches && sheet) keepSheet();
}
$('tabs').addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  reveal();
  if (b.dataset.tab === tab && state.selected) navigate(null); else showTab(b.dataset.tab);
  reveal();
});
// Tab taps: collapsed opens to a quarter; another tab keeps the size; the open tab collapses, tapped again it reopens. A swipe that started on the pill is a drag of the sheet, not a tap.
$('tabbar').addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b || sheet?.wasDrag()) return;
  const id = b.dataset.tab, open = 1;
  phoneStart = null;
  if (id === pillTab() && !(id === 'activities' && state.selected) && tab === id) { setSheet(sheet.index === 0 ? open : 0); return; }
  if (id === 'activities' && state.selected) navigate(null);
  showTab(id);
  if (sheet.index === 0) setSheet(open);
});
initSheet();

let beforeSearch = null;
function startSearch() {
  if (!PHONE.matches || searching()) return;
  beforeSearch = { tab, i: sheet?.index ?? 1 };
  document.body.classList.add('searching');
  renderTabs();
  const w = $('sheet-wrap'), cardTop = $('panel').getBoundingClientRect().top;   // the frame switches to the search one under the card,
  w.style.top = `${(visualViewport?.offsetTop || 0) + insets().T + 8}px`; w.style.bottom = 'auto';   // which stays put on screen,
  document.documentElement.style.setProperty('--sheet-full', `${detents()[2]}px`);
  sheet?.place(w.getBoundingClientRect().bottom - cardTop);
  sheet?.go(2);   // then springs up while the keyboard rises
}
/** restore: back to the tab and size from before; clear: empty the field (a result being opened keeps it). */
function endSearch({ restore = true, clear = true } = {}) {
  if (!searching()) return;
  document.body.classList.remove('searching');
  if (clear && $('search').value) { $('search').value = ''; $('search').dispatchEvent(new Event('input')); }
  clearTimeout(handOff.t);
  if (document.activeElement === $('search') || document.activeElement?.id === 'search-proxy') document.activeElement.blur();
  phoneField();
  cancelAnimationFrame(fitFrame);
  const w = $('sheet-wrap'), cardTop = $('panel').getBoundingClientRect().top;
  w.style.top = ''; w.style.bottom = '';
  document.documentElement.style.removeProperty('--kb');
  document.documentElement.style.setProperty('--sheet-full', `${detents()[2]}px`);
  sheet?.place(w.getBoundingClientRect().bottom - cardTop);   // the normal frame, the card where it was on screen: nothing jumps
  const b = beforeSearch; beforeSearch = null;
  renderTabs();
  if (restore && b) showTab(b.tab);
  setSheet(restore && b ? b.i : 1);   // one spring down; the keyboard leaving later changes nothing (detents ignore it now)
}
// Phone: the field is readonly until tapped, so iOS never raises the keyboard (and scrolls the page) while the field is low on the screen.
// A tap opens search (field moves to the top at once) and only then focuses it: the keyboard rises under a still sheet.
const phoneField = () => $('search').toggleAttribute('readonly', PHONE.matches && !searching());
phoneField(); PHONE.addEventListener('change', phoneField);
// The bar is a <label>: tapping it would focus the field at once, while it is still low (iOS would scroll the page). So until search is
// open the field ignores touches (style.css) and the label's tap is taken here: layout first, focus second, in the same tap.
// Smooth: the tap focuses an invisible field pinned to the top of the screen (the keyboard comes up, and iOS has nothing to scroll
// into view), the sheet springs up with the keyboard, and when it lands the real field takes the focus and what was typed meanwhile.
const proxy = Object.assign(document.createElement('input'), { type: 'text', id: 'search-proxy', tabIndex: -1, autocomplete: 'off' });
proxy.setAttribute('aria-hidden', 'true'); proxy.setAttribute('enterkeyhint', 'search');
proxy.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;font-size:16px;border:0;padding:0;margin:0;pointer-events:none;z-index:-1';
document.body.append(proxy);
function handOff() {
  if (!searching() || document.activeElement === $('search')) return;
  const f = $('search'); f.removeAttribute('readonly');
  if (proxy.value) { f.value = proxy.value; proxy.value = ''; }
  f.focus({ preventScroll: true });   // the keyboard is already up: moving the focus between fields keeps it
  if (f.value) { f.setSelectionRange(f.value.length, f.value.length); f.dispatchEvent(new Event('input')); }
}
// The phone opens search from a round button at the top left of the map (the field took a row of the sheet; Davis, 1 Jan).
$('search-btn').addEventListener('click', e => {
  if (!PHONE.matches || searching()) return;
  e.preventDefault();
  proxy.value = ''; proxy.focus({ preventScroll: true });
  startSearch();
  clearTimeout(handOff.t); handOff.t = setTimeout(handOff, 700);   // in case the spring is interrupted
});
$('search').addEventListener('focus', () => { if (!PHONE.matches) reveal(); });
$('search-cancel').addEventListener('pointerdown', e => e.preventDefault());   // keep the focus until the click: no keyboard bounce
$('search-cancel').addEventListener('click', () => endSearch());
// scrolling the results puts the keyboard away (search stays open)
// (a real scroll: 12 px; a wobbling tap must not hide the keyboard and move the list away from the finger)
let scrollFrom = null;
$('panel').addEventListener('touchstart', e => { scrollFrom = searching() && e.target.closest('#panel > section') ? e.touches[0].clientY : null; }, { passive: true });
$('panel').addEventListener('touchmove', e => {
  if (scrollFrom == null || document.activeElement !== $('search') || Math.abs(e.touches[0].clientY - scrollFrom) < 12) return;
  scrollFrom = null; $('search').blur();
}, { passive: true });
$('search-hint').textContent = MINE ? 'Places, towns, peaks, huts and ski lines by name, a coordinate, or your activities.' : 'Places, towns, peaks, huts and ski lines by name, or a coordinate.';
$('sheet-back').addEventListener('click', () => { const t = tabs.find(x => x.id === tab); if (t?.parent) showTab(t.parent); });
$('sheet-add').addEventListener('click', () => $('pill-create-route')?.click());

const layers = []; // {id, group, label, desc, legend, show(), hide(), controls, on}
const savedLayers = new Set(JSON.parse(localStorage.getItem('layers') || '[]'));
if (savedLayers.delete('shelters') || !localStorage.getItem('pois-default')) { savedLayers.add('pois'); localStorage.setItem('pois-default', '1'); }   // Places on by default   // Places took over shelters, resorts and parking
savedLayers.delete('resorts'); savedLayers.delete('land-parking');
function setLayer(id, on) {
  const l = layers.find(x => x.id === id);
  if (!l || l.on === on) return;
  if (on && l.exclusive) layers.filter(x => x !== l && x.on && x.exclusive === l.exclusive).forEach(x => setLayer(x.id, false));
  l.on = on;
  runHook(() => (on ? l.show() : l.hide()));
  on ? savedLayers.add(id) : savedLayers.delete(id);
  localStorage.setItem('layers', JSON.stringify([...savedLayers]));
  renderLayers();
}
const renderLayers = () => ui?.renderSettings();
ui = createUi({ map, state, esc, $, PHONE, layers, setLayer, setBase, toggle3D, onGo: id => { showTab(id); reveal(); },
  locate() {
    if (!isSecureContext) return ui.toast('Your browser only shares your location with https pages. See the README: one Tailscale command turns that on.');
    here.trigger();
  } });

window.tm = map;   // handy in the browser console
const ctx = {
  map, maplibregl, state, fmt, esc, $, EMPTY, PHONE, DARK, darkBase, fitTo, setSheet, niceTicks, num, color, navigate, showTab, fly: startFlight, stopFly: stopFlight, flying: () => !!flight,
  currentTab: () => tab, reveal, endSearch: o => endSearch(o),
  MINE, HOME,
  /** Run fn(map) now and after every base map change: add your sources and layers in it (check they don't exist). */
  onStyle(fn) { styleHooks.push(fn); if (map.getSource('tracks')) runHook(fn); },
  /** Show or hide every layer drawn from source id, keeping its tiles. False if there are none yet. */
  showSource(id, on) {
    let found = false;
    for (const l of map.getLayersOrder()) if (map.getLayer(l).source === id) { found = true; map.setLayoutProperty(l, 'visibility', on ? 'visible' : 'none'); }
    return found;
  },
  /** addLayer's beforeId, so overlays sit under the activity tracks. */
  belowTracks: () => (map.getLayer('tracks-shadow') ? 'tracks-shadow' : undefined),
  onPhoto: () => state.base === 'satellite',
  /** fn(e) sees map taps first (after markers); return true if you used it. first: before the others, for taps on your own icons. */
  onMapClick(fn, first = false) { if (first) clickHandlers.unshift(fn); else clickHandlers.push(fn); },
  /** Like onMapClick, but only for taps that no feature used and that are not on one of your tracks. */
  onMapClickLast(fn) { lineHandlers.push(fn); },
  // press and hold (or right-click) on the map: what is here. Layers that describe a spot (land, terrain, tree types) answer it
  // instead of a plain click, so a click only ever picks tracks and pins. here.js detects the hold and calls mapHold.
  onMapHold(fn) { holdHandlers.push(fn); },
  mapHold(e) { return holdHandlers.some(fn => fn(e)); },
  /** Add a page to the panel. Returns its <section>; fill it yourself. hidden: no tab button, opened with showTab(id). */
  // parent: a sub-page (Sun & Moon in Weather) that lights its parent's tab and gets a back button. The tab's icon: TAB_ICONS by id.
  addTab({ id, label, onShow, onHide, hidden = false, parent }) {
    const el = document.createElement('section');
    el.id = `tab-${id}`; el.className = 'feature-tab'; el.hidden = true;
    $('panel').append(el);
    tabs.push({ id, label, el, onShow, onHide, hidden, parent });
    const order = ['ski', 'weather', 'resorts', 'plan', 'sky', 'activities', 'segments', 'stats'], at = t => (order.indexOf(t.id) + 1) || 99;
    tabs.sort((x, y) => at(x) - at(y));
    renderTabs();
    if (id === phoneStart && PHONE.matches) queueMicrotask(() => { if (phoneStart === id) { phoneStart = null; showTab(id); } });
    return el;
  },
  /** Add a switch to the Layers menu. show()/hide() must also work again after a base map change (use onStyle).
      exclusive: 'name' turns off the others with that name. legend: HTML or () => HTML. controls: an element. */
  addLayerToggle(l) {
    layers.push({ on: false, ...l });
    renderLayers();
    if (savedLayers.has(l.id)) setLayer(l.id, true);
  },
  setLayer, refreshLegend: renderLayers,
  /** Pills along the top, a floating bar instead of them, a bar along the bottom, a short message, the panel's size. See ui.js. */
  addPill: o => ui.addPill(o), closeMenu: () => ui.closeMenu(), setToolbar: el => ui.setToolbar(el), setDock: (el, key) => ui.setDock(el, key), closeSettings: () => { if (!$('settings').hidden) ui.openSettings(false); }, toast: t => ui.toast(t), setPanel: v => ui.setPanel(v), panelSize: () => ui.panelSize(), reveal, ICONS,
  isLayerOn: id => !!layers.find(l => l.id === id)?.on,
  async json(url, opts) {
    const r = await fetch(url, opts);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `${r.status}`);
    return r.json();
  },
};

pills = MINE ? {
  sports: ui.addPill({ id: 'sports', label: 'All sports', icon: ICONS.sports, menu: $('menu-sports') }),
} : {};
// Phone: the sport chips sit at the top of the Activities list instead of behind a pill (FINAL-SPEC "Activities").
const placeChips = () => { if (MINE) (PHONE.matches ? $('list-view') : $('menu-sports')).prepend($('chips')); };
PHONE.addEventListener('change', placeChips); placeChips();

// Parts of the base map that can be switched off.
for (const [key, mine, label, desc] of [['names', l => l.startsWith('n-') && l !== 'n-road-name', 'Names and trails', 'From OpenStreetMap'], ['roads', l => l.startsWith('r-') || l === 'n-road-name', 'Roads', 'Thin lines on the pictures, streets on Topo'], ['contours', l => l.startsWith('c-'), 'Contour lines', 'Every 40 ft up close (10 m in metric)']]) {
  const show = on => {
    state[key] = on; localStorage.setItem(`map-${key}`, on ? '1' : '0');
    for (const l of map.getStyle()?.layers || []) if (mine(l.id)) map.setLayoutProperty(l.id, 'visibility', on ? 'visible' : 'none');
  };
  if (state[key]) savedLayers.add(`map-${key}`); else savedLayers.delete(`map-${key}`);
  ctx.addLayerToggle({ id: `map-${key}`, group: 'Map', label, desc, show: () => show(true), hide: () => show(false) });
}

// Your tracks on the map: on until switched off. The list stays; an activity you open still shows its line.
if (localStorage.getItem('tracks-seen') == null) { savedLayers.add('my-tracks'); localStorage.setItem('tracks-seen', '1'); }
state.showTracks = savedLayers.has('my-tracks');
if (MINE) ctx.addLayerToggle({ id: 'my-tracks', group: 'Your activities', label: 'My tracks', desc: 'Every activity that matches the filters',
  show() { state.showTracks = true; applyFilter(); }, hide() { state.showTracks = false; applyFilter(); } });

// Every photo with a location, when the server offers them. On until switched off.
let showPhotos = false;
async function loadEveryPic() {
  try { everyPic = await ctx.json('api/photos'); } catch { return; }
  if (!everyPic.length) return;
  cover.clear();
  for (const p of everyPic) if (p.activity && !cover.has(p.activity)) cover.set(p.activity, p.id);
  renderList();
  if (!layers.some(l => l.id === 'photos')) {
    if (localStorage.getItem('photos-seen') == null) { savedLayers.add('photos'); localStorage.setItem('photos-seen', '1'); }
    ctx.addLayerToggle({
      id: 'photos', group: 'Your activities', label: 'Photos', desc: `${num(everyPic.length)} from your phone and camera`,
      show() { showPhotos = true; placeMarkers(); }, hide() { showPhotos = false; placeMarkers(); },
    });
  }
  if (!state.selected) placeMarkers();
}
if (MINE) loadEveryPic();
if (MINE) setInterval(() => document.visibilityState === 'visible' && loadEveryPic(), 10 * 60 * 1000);

fetch('api/features').then(r => r.json()).then(async names => {
  // All at once: each one waits for its own data. Only these need another feature's page first.
  const after = { spots: 'snow' }, ready = {};
  const start = n => (ready[n] ??= Promise.resolve(after[n] && names.includes(after[n]) ? start(after[n]) : null)
    .then(() => import(`./features/${n}.js`)).then(m => m.init(ctx)).catch(e => console.error(`feature ${n}`, e)));
  names.forEach(start);
  if (!MINE) { await start('snow'); showTab(HOME); reveal(); }   // opens on the ski finder
});

// ?debug (preview only): what the phone really does around the keyboard, posted to the preview server's /debug-log
if (new URLSearchParams(location.search).has('debug') || (STANDALONE() && location.port === '8096')) {   // the preview's home-screen app logs too
  const t0 = performance.now(), rows = [], vv = window.visualViewport;
  const snap = why => {
    const w = $('sheet-wrap').getBoundingClientRect(), f = $('search').getBoundingClientRect();
    rows.push({ t: Math.round(performance.now() - t0), why, sy: scrollY, vvh: vv && Math.round(vv.height), vvo: vv && Math.round(vv.offsetTop), ih: innerHeight,
      wrapTop: Math.round(w.top), wrapBot: Math.round(w.bottom), scr: screen.height, ch: document.documentElement.clientHeight, sa: navigator.standalone, dm: matchMedia('(display-mode: standalone)').matches, apph: APP_H(), vgap: VGAP(), mapBot: Math.round($('map').getBoundingClientRect().bottom), T: insets().T, S: insets().S, field: Math.round(f.top), card: $('panel').style.transform, srch: searching(), focus: document.activeElement?.id });
  };
  for (const [o, ev] of [[vv, 'resize'], [vv, 'scroll'], [window, 'scroll'], [document, 'focusin'], [document, 'focusout'], [document, 'pointerdown']]) o?.addEventListener(ev, () => snap(ev), true);
  let n = 0; const tick = () => { if (searching() || n) { snap('frame'); n = searching() ? 30 : n - 1; } requestAnimationFrame(tick); }; tick();
  const send = () => { if (!rows.length) return; const body = JSON.stringify({ ua: navigator.userAgent, rows: rows.splice(0) });
    if (!navigator.sendBeacon?.('/debug-log', body)) fetch('/debug-log', { method: 'POST', body, keepalive: true }).catch(() => {}); };
  snap('load'); setTimeout(() => { snap('load+1.5s'); send(); }, 1500);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { snap('resumed'); send(); } });
  setInterval(send, 2000);
}
