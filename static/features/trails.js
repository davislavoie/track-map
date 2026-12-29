// Click a mapped trail or ski run: all of it lights up, with a card for its length, climb and profile (GET api/land/trail).
// Click a river or stream: all of it with that name lights up blue, with its length, drop and how high it runs now (GET api/land/river,
// then api/swims/water). Your own tracks win where both are under the click, and a trail wins over the water it crosses.
// With a mouse, the line under the pointer glows a little, so you can see what can be clicked: the piece under it at once, then,
// if the pointer rests there, all of that trail or river (the same lookup as the click, remembered for the next time).
import { waterHtml } from './_water_text.js';

const LINES = ['n-trail', 'land-trails', 'land-ski', 'winter-ski', 'w-river', 'w-stream'];   // sources or layers whose lines can be clicked
const WATER = ['w-river', 'w-stream'];
const ORANGE = '#f2600c', BLUE = '#1a73e8';
const KIND = { path: 'Trail', footway: 'Footpath', bridleway: 'Bridle path', steps: 'Steps', track: 'Woods road', downhill: 'Ski run', glade: 'Glade', nordic: 'Nordic trail', skitour: 'Backcountry ski line', backcountry: 'Backcountry ski line' };
const BUSY = ['plan', 'ski', 'segments', 'spots'];   // these pages use taps for themselves

export function init(ctx) {
  const { map, maplibregl, esc, fmt } = ctx;
  let shown = null, popup = null, asked = 0;

  const isLine = f => LINES.includes(f.layer.id) || (f.source !== 'osm' && LINES.includes(f.source) && f.layer.type === 'line' && f.properties.k !== 'lift');
  const isWater = f => WATER.includes(f.layer.id);
  const at = (p, r) => map.queryRenderedFeatures([[p.x - r, p.y - r], [p.x + r, p.y + r]]).filter(isLine);
  const link = (url, text) => `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>`;

  function draw() {
    for (const id of ['trail-sel-edge', 'trail-sel']) if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource('trail-sel')) map.removeSource('trail-sel');
    if (!shown) return;
    const width = (...s) => ['interpolate', ['linear'], ['zoom'], ...s], layout = { 'line-join': 'round', 'line-cap': 'round' };
    map.addSource('trail-sel', { type: 'geojson', data: { type: 'Feature', properties: {}, geometry: shown.geometry } });
    map.addLayer({ id: 'trail-sel-edge', type: 'line', source: 'trail-sel', layout, paint: { 'line-color': '#ffffff', 'line-width': width(9, 5, 16, 10) } }, ctx.belowTracks());
    map.addLayer({ id: 'trail-sel', type: 'line', source: 'trail-sel', layout, paint: { 'line-color': shown.water ? BLUE : ORANGE, 'line-width': width(9, 3, 16, 6) } }, ctx.belowTracks());
  }
  ctx.onStyle(draw);

  // Names from further out: the base map's tiles only name paths from zoom 14, ours know the signed routes from 8 and every trail from 12.
  let version = null;
  function names() {
    if (!version || map.getSource('trail-names') || !map.getLayer('n-trail-name')) return;
    const like = p => map.getPaintProperty('n-trail-name', p);
    map.addSource('trail-names', { type: 'vector', tiles: [`${new URL('api/land/', document.baseURI).href}mvt/trail-names/{z}/{x}/{y}.pbf?v=${version}`], minzoom: 8, maxzoom: 13 });
    map.addLayer({ id: 'n-trail-far', type: 'symbol', source: 'trail-names', 'source-layer': 'trail-names', minzoom: 9.5, maxzoom: 14,   // "n-": follows the Names and trails switch
      layout: { visibility: ctx.state.names ? 'visible' : 'none', 'symbol-placement': 'line', 'symbol-spacing': 300, 'text-field': ['get', 'name'], 'text-font': map.getLayoutProperty('n-trail-name', 'text-font'),
        'text-size': ['interpolate', ['linear'], ['zoom'], 9.5, 11, 14, 13], 'text-padding': 4, 'text-max-angle': 60, 'symbol-sort-key': ['match', ['get', 'layer'], 'route', 0, 1] },
      paint: { 'text-color': like('text-color'), 'text-halo-color': like('text-halo-color'), 'text-halo-width': like('text-halo-width') } }, 'n-trail-name');
  }
  ctx.onStyle(names);
  ctx.json('api/land/info').then(i => { if (i.vectors) { version = i.version; ctx.onStyle(names); } }).catch(() => {});   // no land data: the base map's names only

  function clear() {
    asked++;
    const p = popup; popup = null; p?.remove();
    if (shown) { shown = null; draw(); }
  }
  addEventListener('trackmap:tap', clear);

  function profile(t, color = ORANGE) {
    if (!t.profile) return '';
    const end = t.profile.at(-1)[0] || 1, room = Math.max(t.high_m - t.low_m, 30), pt = ([d, e]) => `${(d / end * 260).toFixed(1)},${(52 - (e - t.low_m) / room * 48).toFixed(1)}`;
    const line = t.profile.map(pt).join(' ');
    return `<svg viewBox="0 0 260 54" role="img" aria-label="Elevation profile" style="display:block;width:100%;margin-top:10px"><polygon points="0,54 ${line} 260,54" fill="${color}" opacity=".18"/><polyline points="${line}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/></svg>`;
  }
  function html(t) {
    const kind = [KIND[t.kind] || 'Trail', t.difficulty].filter(Boolean).join(', ');
    const facts = [`<b>${fmt.dist(t.length_m)}</b>`, ...(t.profile ? [`<b>${fmt.elev(t.gain_m)}</b> up`, `<b>${fmt.elev(t.loss_m)}</b> down`] : [])];
    return `<div class="poi-card"><p class="poi-kind"><i style="background:#f2600c"></i>${esc(kind)}</p><h4>${esc(t.name || 'No name on the map')}</h4>
      <p>${facts.join(' · ')}</p>${profile(t)}
      ${t.profile ? `<p class="poi-mute">From the low end. Lowest ${fmt.elev(t.low_m)}, highest ${fmt.elev(t.high_m)}</p>` : ''}
      ${t.cut ? '<p>It runs off the edge of this map: only the part on it is counted</p>' : ''}
      ${t.routes.length ? `<p>Also part of ${t.routes.map(esc).join(', ')}</p>` : ''}
      ${t.private ? '<p><b>Marked private: ask first</b></p>' : ''}${t.operator ? `<p>Looked after by ${esc(t.operator)}</p>` : ''}
      ${t.osm ? `<small>From <a href="https://www.openstreetmap.org/${esc(t.osm)}" target="_blank" rel="noopener">OpenStreetMap</a></small>` : ''}</div>`;
  }

  function riverHtml(t) {
    const kind = t.kind === 'river' ? 'River' : t.intermittent ? 'Stream, dries up at times' : 'Stream';
    const facts = [`<b>${fmt.dist(t.length_m)}</b> long`, t.drop_m != null && `drops <b>${fmt.elev(t.drop_m)}</b>`].filter(Boolean);
    return `<div class="poi-card"><p class="poi-kind"><i style="background:${BLUE}"></i>${kind}</p><h4>${esc(t.name || `Unnamed ${t.kind}`)}</h4>
      <p>${facts.join(' · ')}</p>${profile(t, BLUE)}
      ${t.profile ? `<p class="poi-mute">From its source. Highest ${fmt.elev(t.high_m)}, lowest ${fmt.elev(t.low_m)}</p>` : ''}
      ${t.cut ? '<p>It runs off the edge of this map: only the part on it is counted</p>' : ''}
      <p data-flow class="poi-mute">Checking the river…</p>
      ${t.osm ? `<small>From <a href="https://www.openstreetmap.org/${esc(t.osm)}" target="_blank" rel="noopener">OpenStreetMap</a></small>` : ''}</div>`;
  }
  async function flow(t, lat, lon, p, me) {
    const w = await ctx.json(`api/swims/water?${new URLSearchParams({ lat, lon, river: t.name || '' })}`).catch(() => null);
    const box = me === asked && p.getElement()?.querySelector('[data-flow]');
    if (!box) return;
    box.classList.remove('poi-mute');
    box.innerHTML = w ? waterHtml(w, ctx.state.units, link, { own: t.kind === 'river' ? 'river' : 'stream' }) : 'No river level to show here right now.';
  }

  ctx.onMapClickLast(e => {
    if (BUSY.includes(ctx.currentTab()) || e.originalEvent?.target?.closest?.('.maplibregl-marker, .maplibregl-popup')) return false;
    const r = ctx.PHONE.matches ? 14 : 8, all = at(e.point, r), dry = all.filter(f => !isWater(f));
    if (!all.length) return false;
    const water = !dry.length, hits = water ? all : dry;
    const { lat, lng } = e.lngLat.wrap(), me = ++asked;
    const reach = Math.min(800, Math.max(15, r * 1.5 * 40075017 * Math.cos(lat * Math.PI / 180) / (512 * 2 ** map.getZoom())));
    const p = popup = new maplibregl.Popup({ maxWidth: '310px', className: 'poi-pop', focusAfterOpen: false, closeOnClick: false }).setLngLat(e.lngLat).setHTML(water ? 'Looking up this river…' : 'Looking up this trail…').addTo(map);
    p.on('close', () => { if (popup === p) clear(); });
    if (water) {
      const streams = hits.some(f => f.layer.id === 'w-stream');
      ctx.json(`api/land/river?lat=${lat.toFixed(6)}&lon=${lng.toFixed(6)}&reach=${reach.toFixed(0)}&streams=${streams}`).then(t => {
        if (me !== asked) return;
        shown = { ...t, water: true }; draw(); p.setHTML(riverHtml(t)); flow(t, lat, lng, p, me);
      }).catch(() => { if (me === asked) p.setHTML('No details about this river.'); });
      return true;
    }
    const roads = hits.some(f => f.properties.k === 'track');
    ctx.json(`api/land/trail?lat=${lat.toFixed(6)}&lon=${lng.toFixed(6)}&reach=${reach.toFixed(0)}&roads=${roads}`).then(t => {
      if (me !== asked) return;
      shown = t; draw(); p.setHTML(html(t));
    }).catch(() => { if (me === asked) p.setHTML('No details about this trail.'); });
    return true;
  });

  // With a mouse: the line under the pointer glows and the hand shows. Unless another tool has set its own cursor, or a page that
  // uses clicks for itself is open. The piece glows at once; after REST_MS on it, all of the named line (cached, by name and where it is).
  const canvas = map.getCanvas(), none = { type: 'FeatureCollection', features: [] }, REST_MS = 150, whole = new Map();
  let hand = false, glowKey = null, frame = 0, last = null, rest = 0;
  const bbox = g => g.coordinates.flat().reduce((b, [x, y]) => [Math.min(b[0], x), Math.min(b[1], y), Math.max(b[2], x), Math.max(b[3], y)], [180, 90, -180, -90]);
  const inside = (b, { lng, lat }, pad = .002) => lng >= b[0] - pad && lng <= b[2] + pad && lat >= b[1] - pad && lat <= b[3] + pad;
  const cached = (f, ll) => [...(whole.get(`${isWater(f)}|${f.properties.name}`) || [])].find(w => inside(w.box, ll));
  function paint(f, geometry) {
    map.getSource('line-glow')?.setData({ type: 'Feature', properties: isWater(f) ? { color: '#9fd3ff', op: .7 } : { color: ORANGE, op: .4 }, geometry });   // blue on blue needs a paler, stronger glow
  }
  function rested(f, key, ll) {   // still on the same line: ask for all of it
    if (key !== glowKey) return;
    const water = isWater(f), { lat, lng } = ll, mpp = 40075017 * Math.cos(lat * Math.PI / 180) / (512 * 2 ** map.getZoom());
    const q = `lat=${lat.toFixed(6)}&lon=${lng.toFixed(6)}&reach=${Math.min(800, Math.max(15, 9 * mpp)).toFixed(0)}`;
    const url = water ? `api/land/river?${q}&streams=${f.layer.id === 'w-stream'}` : `api/land/trail?${q}&roads=${f.properties.k === 'track'}`;
    ctx.json(url).then(t => {
      if (!t?.geometry || t.name !== f.properties.name) return;   // found another line than the one under the pointer
      const k = `${water}|${t.name}`, list = whole.get(k) || [];
      list.push({ box: bbox(t.geometry), geometry: t.geometry }); whole.set(k, list.slice(-4));
      if (whole.size > 300) whole.delete(whole.keys().next().value);
      if (key === glowKey) paint(f, t.geometry);
    }).catch(() => {});
  }
  function glowLayer() {
    if (map.getSource('line-glow')) return;
    map.addSource('line-glow', { type: 'geojson', data: none });
    map.addLayer({ id: 'line-glow', type: 'line', source: 'line-glow', layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': ['get', 'color'], 'line-opacity': ['get', 'op'], 'line-blur': 1.5, 'line-width': ['interpolate', ['linear'], ['zoom'], 9, 7, 16, 14] } },
    map.getLayer('trail-sel-edge') ? 'trail-sel-edge' : ctx.belowTracks());
    glowKey = null;
  }
  ctx.onStyle(glowLayer);
  function glow(f, ll) {
    const known = f?.properties.name ? cached(f, ll) : null;
    const key = !f ? null : known ? `whole|${f.properties.name}|${known.box}` : `${f.layer.id}|${f.properties.name ?? ''}|${JSON.stringify(f.geometry.coordinates[0])}`;
    if (key === glowKey) return;
    glowKey = key;
    clearTimeout(rest);
    if (!map.getSource('line-glow')) glowLayer();
    if (!f) map.getSource('line-glow')?.setData(none);
    else {
      paint(f, known ? known.geometry : f.geometry);
      if (!known && f.properties.name) rest = setTimeout(rested, REST_MS, f, key, ll);   // nameless: the piece is all there is to show
    }
    if (f && !canvas.style.cursor) { canvas.style.cursor = 'pointer'; hand = true; }
    else if (!f && hand) { canvas.style.cursor = ''; hand = false; }
  }
  function hover() {
    frame = 0;
    if (!last || BUSY.includes(ctx.currentTab()) || map.isMoving() || (canvas.style.cursor && !hand)) { glow(null); return; }
    const all = at(last, 6), dry = all.filter(f => !isWater(f)), over = map.queryRenderedFeatures([[last.x - 6, last.y - 6], [last.x + 6, last.y + 6]], { layers: ['tracks-hit'].filter(id => map.getLayer(id)) });
    glow(over.length ? null : (dry[0] || all[0] || null), map.unproject(last));   // your own tracks win, as with the click
  }
  map.on('mousemove', e => { if (ctx.PHONE.matches) return; last = e.point; frame ||= requestAnimationFrame(hover); });
  map.on('mouseout', () => { last = null; glow(null); });
  map.on('movestart', () => glow(null));
}
