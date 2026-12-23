// Click a mapped trail or ski run: all of it lights up, with a card for its length, climb and profile (GET api/land/trail).
// Your own tracks win where both are under the click.
const LINES = ['n-trail', 'land-trails', 'land-ski', 'winter-ski'];   // sources or layers whose lines can be clicked
const KIND = { path: 'Trail', footway: 'Footpath', bridleway: 'Bridle path', steps: 'Steps', track: 'Woods road', downhill: 'Ski run', glade: 'Glade', nordic: 'Nordic trail', skitour: 'Backcountry ski line', backcountry: 'Backcountry ski line' };
const BUSY = ['plan', 'ski', 'segments', 'spots'];   // these pages use taps for themselves

export function init(ctx) {
  const { map, maplibregl, esc, fmt } = ctx;
  let shown = null, popup = null, asked = 0;

  const isLine = f => LINES.includes(f.layer.id) || (f.source !== 'osm' && LINES.includes(f.source) && f.layer.type === 'line' && f.properties.k !== 'lift');
  const at = (p, r) => map.queryRenderedFeatures([[p.x - r, p.y - r], [p.x + r, p.y + r]]).filter(isLine);

  function draw() {
    for (const id of ['trail-sel-edge', 'trail-sel']) if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource('trail-sel')) map.removeSource('trail-sel');
    if (!shown) return;
    const width = (...s) => ['interpolate', ['linear'], ['zoom'], ...s], layout = { 'line-join': 'round', 'line-cap': 'round' };
    map.addSource('trail-sel', { type: 'geojson', data: { type: 'Feature', properties: {}, geometry: shown.geometry } });
    map.addLayer({ id: 'trail-sel-edge', type: 'line', source: 'trail-sel', layout, paint: { 'line-color': '#ffffff', 'line-width': width(9, 5, 16, 10) } }, ctx.belowTracks());
    map.addLayer({ id: 'trail-sel', type: 'line', source: 'trail-sel', layout, paint: { 'line-color': '#f2600c', 'line-width': width(9, 3, 16, 6) } }, ctx.belowTracks());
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

  function profile(t) {
    if (!t.profile) return '';
    const end = t.profile.at(-1)[0] || 1, room = Math.max(t.high_m - t.low_m, 30), pt = ([d, e]) => `${(d / end * 260).toFixed(1)},${(52 - (e - t.low_m) / room * 48).toFixed(1)}`;
    const line = t.profile.map(pt).join(' ');
    return `<svg viewBox="0 0 260 54" role="img" aria-label="Elevation profile" style="display:block;width:100%;margin-top:10px"><polygon points="0,54 ${line} 260,54" fill="#f2600c" opacity=".18"/><polyline points="${line}" fill="none" stroke="#f2600c" stroke-width="2" stroke-linejoin="round"/></svg>`;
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

  ctx.onMapClickLast(e => {
    if (BUSY.includes(ctx.currentTab()) || e.originalEvent?.target?.closest?.('.maplibregl-marker, .maplibregl-popup')) return false;
    const r = ctx.PHONE.matches ? 14 : 8, hits = at(e.point, r);
    if (!hits.length) return false;
    const { lat, lng } = e.lngLat.wrap(), me = ++asked;
    const reach = Math.min(800, Math.max(15, r * 1.5 * 40075017 * Math.cos(lat * Math.PI / 180) / (512 * 2 ** map.getZoom())));
    const p = popup = new maplibregl.Popup({ maxWidth: '310px', className: 'poi-pop', focusAfterOpen: false, closeOnClick: false }).setLngLat(e.lngLat).setHTML('Looking up this trail…').addTo(map);
    p.on('close', () => { if (popup === p) clear(); });
    const roads = hits.some(f => f.properties.k === 'track');
    ctx.json(`api/land/trail?lat=${lat.toFixed(6)}&lon=${lng.toFixed(6)}&reach=${reach.toFixed(0)}&roads=${roads}`).then(t => {
      if (me !== asked) return;
      shown = t; draw(); p.setHTML(html(t));
    }).catch(() => { if (me === asked) p.setHTML('No details about this trail.'); });
    return true;
  });

  // a hand over the lines that can be clicked, unless another tool has set its own cursor
  const canvas = map.getCanvas();
  let hand = false;
  map.on('mouseenter', 'n-trail', () => { if (!canvas.style.cursor && !BUSY.includes(ctx.currentTab())) { canvas.style.cursor = 'pointer'; hand = true; } });
  map.on('mouseleave', 'n-trail', () => { if (hand) { canvas.style.cursor = ''; hand = false; } });
}
