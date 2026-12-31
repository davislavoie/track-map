// Places: one layer for the points you'd look for on a map — huts and shelters, trailheads and parking, ski resorts — with one
// kind of pin and one kind of card, like a hiking app. Chips in the layer's controls pick which kinds show. Pins thin out as you
// zoom out (MapLibre drops the ones that collide, the most useful kept), and names show beside them once there is room.
// Data: api/shelters (app/features/shelters.py), api/resorts, and the parking/trailhead vector tiles of api/land.

import { waterHtml } from './_water_text.js';

const SHELTER = {   // shelter kind: [label, colour, glyph]
  'lean-to': ['Lean-to (3 walls)', '#8a3fa8', 'lean'],
  cabin: ['Cabin, camp or lodge (4 walls)', '#7a4a2a', 'house'],
  hut: ['Staffed or reservable hut', '#1f6fb2', 'house'],
  warming: ['Warming or emergency hut (often unlocked)', '#0e8a7e', 'house'],
  shelter: ['Shelter, type not recorded', '#6b7280', 'lean'],
};
const PINS = {   // image: [colour, glyph]
  ...Object.fromEntries(Object.entries(SHELTER).map(([k, [, c, g]]) => [`poi-${k}`, [c, g]])),
  'poi-resort': ['#1d2a6e', 'peak'], 'poi-resort-open': ['#2563d8', 'peak'],
  'poi-swim': ['#0a8fb8', 'waves'], 'poi-fall': ['#4a6fd0', 'fall'],
  'poi-trailhead': ['#2f7a3f', 'sign'], 'poi-parking': ['#1d5fb4', 'P'], 'poi-parking-maybe': ['#7f9fc7', 'P'],
};
const LAYERS = ['pois', 'pois-mid', 'pois-minor', 'pois-park'];   // map layers; source 'pois' feeds the first three
const CATS = { huts: 'Huts and shelters', trailheads: 'Trailheads and parking', swims: 'Swimming', falls: 'Waterfalls', resorts: 'Ski resorts' };

export async function init(ctx) {
  const { map, maplibregl, esc, $ } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/pois.css' }));
  const show = { huts: true, trailheads: true, resorts: true, swims: true, falls: true, ...JSON.parse(localStorage.getItem('poi-cats') || '{}') };
  let on = false, shelters = null, resorts = null, swims = null, landVersion = null, popup = null;

  // ------------------------------------------------------------ pins: a round badge on a short stem, drawn here (no icon font needed)
  function pin(name, [color, glyph]) {
    if (map.hasImage(name)) return;
    const c = document.createElement('canvas'); c.width = 44; c.height = 54;
    const g = c.getContext('2d');
    g.fillStyle = 'rgba(0,0,0,.25)'; g.beginPath(); g.ellipse(22, 51, 6, 2.5, 0, 0, 7); g.fill();          // shadow on the ground
    g.fillStyle = '#fff'; g.beginPath(); g.moveTo(14, 36); g.lineTo(22, 50); g.lineTo(30, 36); g.fill();    // stem
    g.beginPath(); g.arc(22, 21, 20, 0, 7); g.fill();
    g.fillStyle = color; g.beginPath(); g.arc(22, 21, 16.5, 0, 7); g.fill();
    g.strokeStyle = g.fillStyle = '#fff'; g.lineWidth = 3; g.lineJoin = g.lineCap = 'round';
    g.beginPath();
    if (glyph === 'lean') { g.moveTo(12, 29); g.lineTo(22, 11); g.lineTo(32, 29); g.stroke(); g.fillRect(16, 27, 12, 3); }
    else if (glyph === 'house') { g.moveTo(11, 21); g.lineTo(22, 11); g.lineTo(33, 21); g.closePath(); g.fill(); g.fillRect(15, 20, 14, 10); }
    else if (glyph === 'peak') { g.moveTo(10, 29); g.lineTo(19, 13); g.lineTo(24, 21); g.lineTo(27, 17); g.lineTo(34, 29); g.closePath(); g.fill(); }
    else if (glyph === 'sign') { g.moveTo(22, 12); g.lineTo(22, 31); g.stroke(); g.fillRect(14, 14, 16, 6); g.fillRect(14, 22, 13, 5); }
    else if (glyph === 'waves') { for (const y of [15, 22, 29]) { g.moveTo(11, y); g.bezierCurveTo(15, y - 6, 18, y + 6, 22, y); g.bezierCurveTo(26, y - 6, 29, y + 6, 33, y); } g.stroke(); }
    else if (glyph === 'fall') { g.moveTo(12, 13); g.lineTo(32, 13); for (const x of [16, 22, 28]) { g.moveTo(x, 14); g.lineTo(x, 27); } g.moveTo(12, 31); g.lineTo(32, 31); g.stroke(); }
    else { g.font = 'bold 22px system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText('P', 22, 22); }
    map.addImage(name, g.getImageData(0, 0, 44, 54), { pixelRatio: 2 });
  }
  const pinLayout = (extra = {}) => ({
    'icon-image': ['get', 'icon'], 'icon-anchor': 'bottom', 'icon-size': ['interpolate', ['linear'], ['zoom'], 8, .7, 13, 1, 16, 1.15],
    'icon-padding': 1, 'symbol-sort-key': ['get', 'rank'],
    'text-field': ['step', ['zoom'], '', 12, ['get', 'name']], 'text-font': ['Noto Sans Bold'], 'text-size': 12, 'text-anchor': 'left',
    'text-offset': [1.1, -1.2], 'text-optional': true, 'text-max-width': 9, ...extra,
  });
  const pinPaint = { 'text-color': '#20242a', 'text-halo-color': 'rgba(255,255,255,.95)', 'text-halo-width': 1.6 };

  function points() {
    const f = [];
    if (show.huts && shelters) shelters.shelters.forEach((s, i) => f.push({ type: 'Feature', geometry: { type: 'Point', coordinates: [s.lon, s.lat] },
      properties: { t: 'shelter', i, name: s.name, icon: `poi-${s.kind}`, rank: s.campground ? 4 : 1 } }));
    if (show.resorts && resorts) resorts.resorts.forEach((r, i) => f.push({ type: 'Feature', geometry: { type: 'Point', coordinates: [r.lon, r.lat] },
      properties: { t: 'resort', i, name: r.name, icon: r.today?.open ? 'poi-resort-open' : 'poi-resort', rank: 0 } }));
    if (swims) swims.spots.forEach((s, i) => (s.kind === 'fall' ? show.falls : show.swims) && f.push({ type: 'Feature', geometry: { type: 'Point', coordinates: [s.lon, s.lat] },
      properties: { t: 'swim', i, name: s.name, icon: s.kind === 'fall' ? 'poi-fall' : 'poi-swim', rank: s.access ? 1 : 5 } }));
    return { type: 'FeatureCollection', features: f };
  }
  function draw() {
    if (!on) return;
    for (const [k, v] of Object.entries(PINS)) pin(k, v);
    if (!map.getSource('pois')) {
      map.addSource('pois', { type: 'geojson', data: points(), attribution: 'Places: Vermont River Conservancy, Green Mountain Club, ATC/NPS, USFS, Ski Vermont, © OpenStreetMap' });
      // fewer pins zoomed out (Davis, 30 Dec): ski resorts always; huts, lean-tos and public swimming holes and falls from zoom 10;
      // campground shelters and spots without public access from zoom 12; parking from 11 (below)
      // names stay with their pins (Davis, 31 Dec): resorts named at every zoom, the middle group as soon as it shows; smaller far out
      const named = from => ({ 'text-field': ['step', ['zoom'], '', from, ['get', 'name']], 'text-size': ['interpolate', ['linear'], ['zoom'], 7, 10, 12, 12] });
      map.addLayer({ id: 'pois', type: 'symbol', source: 'pois', filter: ['==', ['get', 't'], 'resort'], layout: pinLayout(named(0)), paint: pinPaint });
      map.addLayer({ id: 'pois-mid', type: 'symbol', source: 'pois', minzoom: 10, filter: ['all', ['!=', ['get', 't'], 'resort'], ['<', ['get', 'rank'], 4]], layout: pinLayout(named(10)), paint: pinPaint }, 'pois');
      map.addLayer({ id: 'pois-minor', type: 'symbol', source: 'pois', minzoom: 12, filter: ['>=', ['get', 'rank'], 4], layout: pinLayout(), paint: pinPaint }, 'pois-mid');
    } else map.getSource('pois').setData(points());
    const park = show.trailheads && landVersion;
    if (park && !map.getSource('pois-park')) {
      map.addSource('pois-park', { type: 'vector', tiles: [`${new URL('api/land/', document.baseURI).href}mvt/parking/{z}/{x}/{y}.pbf?v=${landVersion}`], minzoom: 9, maxzoom: 14 });
      map.addLayer({ id: 'pois-park', type: 'symbol', source: 'pois-park', 'source-layer': 'parking', minzoom: 11,
        layout: pinLayout({ 'icon-image': ['case', ['==', ['get', 'layer'], 'trailhead'], 'poi-trailhead', ['in', ['get', 'winter'], ['literal', ['yes', 'likely']]], 'poi-parking', 'poi-parking-maybe'],
          'symbol-sort-key': ['case', ['==', ['get', 'layer'], 'trailhead'], 2, 3], 'text-field': ['step', ['zoom'], '', 13.5, ['coalesce', ['get', 'name'], '']] }), paint: pinPaint }, 'pois-minor');
    } else if (!park && map.getSource('pois-park')) { map.removeLayer('pois-park'); map.removeSource('pois-park'); }
  }
  function undraw() {
    for (const id of LAYERS) if (map.getLayer(id)) map.removeLayer(id);
    for (const id of ['pois', 'pois-park']) if (map.getSource(id)) map.removeSource(id);
  }
  ctx.onStyle(draw);

  // ------------------------------------------------------------ one card for every kind
  const link = (url, text) => `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>`;
  const directions = (lat, lon) => link(`https://www.google.com/maps/dir/?api=1&destination=${lat},${lon}`, 'Directions');
  function card({ title, kind, color, facts = [], body = '', sources = [], actions = [], lat, lon }) {
    const seen = new Set(), src = sources.filter(x => x.url && !seen.has(x.url) && seen.add(x.url));
    return `<div class="poi-card"><p class="poi-kind"><i style="background:${color}"></i>${esc(kind)}</p><h4>${esc(title)}</h4>
      ${facts.length ? `<p>${facts.join(' · ')}</p>` : ''}${body}
      <div class="poi-actions">${[directions(lat, lon), ...actions].join('')}</div>
      ${src.length ? `<small>From ${src.map(x => link(x.url, x.name)).join(', ')}.</small>` : ''}
      <small class="poi-ll">${lat.toFixed(5)}, ${lon.toFixed(5)}</small></div>`;
  }
  function shelterCard(s) {
    const [kind, color] = SHELTER[s.kind] || SHELTER.shelter;
    return card({ title: s.name, kind, color, lat: s.lat, lon: s.lon, sources: s.sources,
      facts: [s.capacity && `sleeps ${esc(s.capacity)}`, s.built && `built ${esc(s.built)}`, s.operator && esc(s.operator)].filter(Boolean),
      body: `${s.note ? `<p>${esc(s.note)}</p>` : ''}<p class="poi-mute">Check with the owner before you count on it: some are first come, some need a reservation, some are gone.</p>` });
  }
  function resortCard(r) {
    const t = r.today || {}, fx = [t.open ? 'Lifts running today' : 'Closed or not known', t.lifts_total && `${t.lifts_open ?? '?'} of ${t.lifts_total} lifts`,
      t.trails_total && `${t.trails_open ?? '?'} of ${t.trails_total} trails`].filter(Boolean);
    return card({ title: r.name, kind: 'Ski resort', color: t.open ? PINS['poi-resort-open'][0] : PINS['poi-resort'][0], lat: r.lat, lon: r.lon, facts: fx,
      actions: [`<button type="button" data-resort="${esc(r.id)}">Snow report and cams</button>`] });
  }
  const SWIM = { swim: 'Swimming spot', beach: 'Beach', fall: 'Waterfall' }, DOGS = { no: 'no dogs', leash: 'dogs on a leash', yes: 'dogs allowed' };
  function swimCard(s) {
    const icon = s.kind === 'fall' ? 'poi-fall' : 'poi-swim', river = s.kind !== 'beach';
    return card({ title: s.name, kind: SWIM[s.kind], color: PINS[icon][0], lat: s.lat, lon: s.lon, sources: [{ name: s.source, url: s.url }],
      facts: [s.access && 'Open to the public', s.river && esc(s.river), s.town && esc(s.town), s.height && `${esc(s.height)} m high`, s.walk && 'trail', DOGS[s.dogs], s.fee && 'fee', s.nude && 'clothing optional'].filter(Boolean),
      body: `${s.hazards ? `<p><b>Marked hazards:</b> ${s.hazards.map(esc).join(', ')}.</p>` : ''}${s.note ? `<p>${esc(s.note)}</p>` : ''}${river ? '<p data-water>Checking the river…</p>' : ''}
        <p class="poi-mute">${s.access ? 'Read its page before you go: rules and parking change.' : 'From a public map: check that you may go there and swim.'}${river ? ' Rivers rise fast after rain.' : ''}</p>` });
  }
  async function water(s) {
    const el = popup.getElement(), q = new URLSearchParams({ lat: s.lat, lon: s.lon, river: s.river || '' });
    const w = await ctx.json(`api/swims/water?${q}`).catch(() => null), box = el.querySelector('[data-water]');
    if (!box) return;
    box.innerHTML = w ? waterHtml(w, ctx.state.units, link) : 'No river level to show here right now.';
  }
  const VT = 'https://geodata.vermont.gov/datasets/', FROM = {   // who mapped it, when it was not OpenStreetMap
    vt_parking: ['Vermont ANR, state land parking', `${VT}7def0a00b4184a2d90ed896d65ee4c1a`], vt_recsites: ['Vermont ANR, recreation sites', `${VT}9f1607543b884d4590a0dbeb00deafa5`],
    usfs_recsites: ['US Forest Service recreation sites', 'https://data.fs.usda.gov/geodata/edw/datasets.php'] };
  function parkSource(p, { lat, lng }) {
    if (FROM[p.src]) return { name: FROM[p.src][0], url: FROM[p.src][1] };
    const la = lat.toFixed(5), lo = lng.toFixed(5);   // the lot itself, or a marker on the spot (tiles saved by the browser before they had the id)
    return { name: 'OpenStreetMap', url: `https://www.openstreetmap.org/${p.osm || `?mlat=${la}&mlon=${lo}#map=17/${la}/${lo}`}` };
  }
  function parkCard(p, ll) {
    const th = p.layer === 'trailhead', sure = p.winter === 'yes' ? 'Listed as open in winter' : p.winter === 'likely' ? 'By a plowed road' : 'May not be plowed';
    return card({ title: p.name || (th ? 'Trailhead' : 'Parking'), kind: th ? 'Trailhead' : 'Parking', color: th ? PINS['poi-trailhead'][0] : PINS['poi-parking'][0],
      lat: ll.lat, lon: ll.lng, facts: th ? [] : [sure], sources: [parkSource(p, ll)] });
  }
  function open(html, ll) {
    popup?.remove();
    popup = new maplibregl.Popup({ maxWidth: '320px', className: 'poi-pop', focusAfterOpen: false }).setLngLat(ll).setHTML(html).addTo(map);
    popup.getElement().addEventListener('click', e => {
      const id = e.target.closest('[data-resort]')?.dataset.resort;
      if (id) { popup.remove(); dispatchEvent(new CustomEvent('trackmap:resort', { detail: id })); }
    });
  }
  // a finger is wider than a pin: take the nearest one within a few pixels; before the land and terrain cards, which take any tap
  ctx.onMapClick(e => {
    const layers = LAYERS.filter(id => on && map.getLayer(id));
    if (!layers.length) return false;
    const r = ctx.PHONE.matches ? 18 : 8, { x, y } = e.point;
    const hits = map.queryRenderedFeatures([[x - r, y - r - 12], [x + r, y + r]], { layers });   // the pin stands above its point
    if (!hits.length) return false;
    const d = f => { const q = map.project(f.geometry.coordinates); return (q.x - x) ** 2 + (q.y - 12 - y) ** 2; };
    const f = hits.reduce((a, b) => (d(a) <= d(b) ? a : b)), p = f.properties, ll = { lng: f.geometry.coordinates[0], lat: f.geometry.coordinates[1] };
    if (p.t === 'shelter') open(shelterCard(shelters.shelters[p.i]), ll);
    else if (p.t === 'swim') { const s = swims.spots[p.i]; open(swimCard(s), ll); if (s.kind !== 'beach') water(s); }
    else if (p.t === 'resort') open(resortCard(resorts.resorts[p.i]), ll);
    else open(parkCard(p, ll), ll);
    return true;
  }, true);
  for (const id of LAYERS) {
    map.on('mouseenter', id, () => { map.getCanvas().style.cursor = 'pointer'; });
    map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; });
  }

  // ------------------------------------------------------------ the layer and its chips
  const chips = document.createElement('div');
  chips.className = 'poi-chips';
  const renderChips = () => { chips.innerHTML = Object.entries(CATS).map(([k, t]) => `<button type="button" data-cat="${k}" aria-pressed="${!!show[k]}">${t}</button>`).join(''); };
  renderChips();
  chips.addEventListener('click', e => {
    const k = e.target.closest('[data-cat]')?.dataset.cat;
    if (!k) return;
    show[k] = !show[k]; localStorage.setItem('poi-cats', JSON.stringify(show)); renderChips(); load();
  });
  async function load() {
    const [s, r, l, w] = await Promise.all([
      show.huts && !shelters ? ctx.json('api/shelters').catch(() => null) : null,
      show.resorts && !resorts ? ctx.json('api/resorts').catch(() => null) : null,
      show.trailheads && !landVersion ? ctx.json('api/land/info').catch(() => null) : null,
      (show.swims || show.falls) && !swims ? ctx.json('api/swims').catch(() => null) : null,
    ]);
    shelters ??= s; resorts ??= r; swims ??= w; landVersion ??= l?.version;
    draw(); ctx.refreshLegend();
  }
  ctx.addLayerToggle({
    id: 'pois', group: 'On the ground', label: 'Places', desc: 'Huts, trailheads and parking, swimming holes, waterfalls, ski resorts', controls: chips,
    show() { on = true; load(); },
    hide() { on = false; undraw(); popup?.remove(); },
  });
}
