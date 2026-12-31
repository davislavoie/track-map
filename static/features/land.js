// Land and forest: tree openness, forest type, public land, trails, ski lines, parking, seasonal notices.
// Data comes from /api/land (app/features/land.py); a tap on the map with one of these layers on tells whose land it is.
import { inArea } from '../area.js';

const ACCESS = [['#2a78d6', 'Public, open'], ['#1baf7a', 'Conserved or private, public access'], ['#d03b3b', 'Restricted, closed or no public access on record'], ['transparent', 'Not colored: private or unknown. Check for posting, ask the owner']];
const TYPES = [['#2a78d6', 'Federal'], ['#008c5a', 'State forest or park'], ['#eda100', 'Wildlife area or refuge'], ['#e87ba4', 'Town'], ['#6e5ad2', 'Conservation group'], ['#8c8c82', 'Private with an easement']];
const FOREST = [['#eda100', 'Hardwood'], ['#96aa3c', 'Mixed'], ['#005a3c', 'Softwood'], ['#e87ba4', 'Young growth or brush'], ['#faf0cd', 'Open ground'], ['#5a96dc', 'Water'], ['#3caabe', 'Wetland'], ['#787878', 'Built']];
const PISTE = { glade: '#8a3ffc', skitour: '#d6336c', backcountry: '#d6336c', catamount: '#d6336c', downhill: '#257de0', nordic: '#00a888', lift: '#555555' };
const NOTICE = { deer: '#b86e00', natural_area: '#00805a', wilderness: '#2a6fb8', ski_lease: '#8a3ffc', harvest: '#e87ba4' };
const OPEN_RAMP = 'linear-gradient(90deg, transparent 0 30%, rgba(205,170,235,.5) 45%, #a05adc 65%, #5f19a5 85%, #460a82)';

const sw = (c, text, cls = '') => `<div class="land-sw"><i class="${cls}" style="--c:${c}"></i>${text}</div>`;
const sws = a => `<div class="land-sws">${a.map(x => sw(...x)).join('')}</div>`;

/** Short, honest wording for how open the trees are. The satellite estimate only tells hardwoods from thick softwoods. */
export function opennessText(v, type, estimate) {
  if (v == null) return null;
  if (type === 'Open ground' || type === 'Water' || type === 'Built') return null;
  if (estimate) return v >= 0.5 ? 'Probably open trees' : v >= 0.3 ? 'Mixed, some tight' : 'Probably thick';
  if (v >= 0.8) return 'Wide open trees';
  if (v >= 0.62) return 'Fairly open trees';
  if (v >= 0.45) return 'Tight in places';
  return 'Thick';
}

/** The line about parking, with how sure we are that it is usable in winter. */
export function parkingText(p, dist) {
  if (!p) return 'No plausible winter parking found within 9 miles.';
  const what = p.name || (p.quality === 1 ? 'Trailhead parking' : 'Parking lot');
  const sure = p.winter === 'yes' ? 'listed as open in winter' : 'next to a plowed road; nobody has confirmed the lot is plowed';
  return `${what}, ${dist(p.distance_m)} away in a straight line (${sure})`;
}

export async function init(ctx) {
  const { map, maplibregl, esc, fmt } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/land.css' }));
  const info = await ctx.json('api/land/info');
  const have = new Set(info.layers), base = new URL('api/land/', document.baseURI).href;
  const on = new Set();
  let popup = null, asked = 0;
  const opacity = JSON.parse(localStorage.getItem('land-opacity') || '{}');
  let landBy = localStorage.getItem('land-by') === 'land_type' ? 'land_type' : 'access';
  const year = k => info.rasters[k]?.vintage || '';

  // ------------------------------------------------ drawing
  const under = () => ctx.belowTracks();
  const drop = id => { for (const l of map.getLayersOrder().filter(l => map.getLayer(l).source === id)) map.removeLayer(l); if (map.getSource(id)) map.removeSource(id); };
  function raster(id, layer, credit) {
    drop(id);
    map.addSource(id, { type: 'raster', tiles: [`${base}tiles/${layer}/{z}/{x}/{y}.png?v=${info.version}`], tileSize: 256, minzoom: 6, maxzoom: 14, attribution: credit });
    map.addLayer({ id, type: 'raster', source: id, paint: { 'raster-opacity': opacity[id] ?? 0.8, 'raster-resampling': 'nearest', 'raster-fade-duration': 100 } }, under());
  }
  function vector(id, layer, credit, layers) {
    drop(id);
    map.addSource(id, { type: 'vector', tiles: [`${base}mvt/${layer}/{z}/{x}/{y}.pbf?v=${info.version}`], minzoom: 6, maxzoom: 14, attribution: credit });
    layers.forEach((l, i) => map.addLayer({ id: `${id}-${i}`, source: id, 'source-layer': layer, ...l }, under()));
  }
  const OSM = '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';
  const w = (a, b) => ['interpolate', ['linear'], ['zoom'], 8, a, 15, b];
  const is = (...k) => ['match', ['get', 'k'], k, true, false];
  const colors = (o, rest) => ['match', ['get', 'k'], ...Object.entries(o).flat(), rest];
  const round = { 'line-join': 'round', 'line-cap': 'round' };

  function parkingIcon() { // the raster base maps have no fonts, so the P is a drawn image
    for (const [name, bg] of [['land-p1', '#1d5fb4'], ['land-p2', '#6f9fd8'], ['land-p3', '#8a8a8a']]) {
      if (map.hasImage(name)) continue;
      const c = document.createElement('canvas'); c.width = c.height = 40;
      const g = c.getContext('2d', { willReadFrequently: true });
      g.fillStyle = '#fff'; g.beginPath(); g.roundRect(0, 0, 40, 40, 11); g.fill();
      g.fillStyle = bg; g.beginPath(); g.roundRect(4, 4, 32, 32, 8); g.fill();
      g.fillStyle = '#fff'; g.font = 'bold 25px system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText('P', 20, 22);
      map.addImage(name, g.getImageData(0, 0, 40, 40), { pixelRatio: 2 });
    }
  }

  const DRAW = {
    'land-open': () => raster('land-open', 'openness', 'Openness: VCGI lidar 2023, Sentinel-2 (Copernicus)'),
    'land-forest': () => raster('land-forest', 'forest_type', 'Forest: VCGI / UVM SAL, Sentinel-2 (Copernicus), USGS NLCD'),
    'land-access': () => raster('land-access', landBy, 'Public land: VCGI, NH GRANIT, USGS PAD-US'),
    'land-trails': () => vector('land-trails', 'trails', OSM, [
      { type: 'line', layout: round, filter: ['!', is('private')], paint: { 'line-color': ctx.darkBase() ? 'rgba(0,0,0,.55)' : 'rgba(255,255,255,.85)', 'line-width': w(2, 5) } },
      { type: 'line', layout: round, filter: is('hiking', 'ski'), paint: { 'line-color': '#b3541e', 'line-width': w(1, 3) } },
      { type: 'line', layout: { 'line-join': 'round' }, filter: is('path', 'bridleway', 'footway'), paint: { 'line-color': '#b3541e', 'line-width': w(0.8, 2), 'line-dasharray': [3, 1.5] } },
      { type: 'line', layout: { 'line-join': 'round' }, filter: is('track'), paint: { 'line-color': '#8a6d3b', 'line-width': w(0.8, 2), 'line-dasharray': [6, 2] } },
    ]),
    'land-ski': () => vector('land-ski', 'ski', OSM, [
      { type: 'fill', filter: ['all', ['==', ['get', 'layer'], 'resort'], ['==', ['geometry-type'], 'Polygon']], paint: { 'fill-color': '#257de0', 'fill-opacity': 0.1 } },
      { type: 'fill', filter: ['all', ['==', ['get', 'layer'], 'piste'], ['==', ['geometry-type'], 'Polygon']], paint: { 'fill-color': colors(PISTE, '#257de0'), 'fill-opacity': 0.25 } },
      { type: 'line', layout: round, filter: ['all', ['!=', ['get', 'layer'], 'resort'], ['==', ['geometry-type'], 'LineString']], paint: { 'line-color': ctx.darkBase() ? 'rgba(0,0,0,.5)' : 'rgba(255,255,255,.85)', 'line-width': w(2, 6) } },
      { type: 'line', layout: round, filter: ['all', ['!', is('lift')], ['!=', ['get', 'layer'], 'resort'], ['==', ['geometry-type'], 'LineString']], paint: { 'line-color': colors(PISTE, '#257de0'), 'line-width': w(1, 3.5) } },
      { type: 'line', filter: is('lift'), paint: { 'line-color': ctx.darkBase() ? '#dddddd' : PISTE.lift, 'line-width': w(0.8, 2), 'line-dasharray': [4, 2] } },
    ]),
    'land-parking': () => {
      parkingIcon();
      vector('land-parking', 'parking', OSM, [{
        type: 'symbol', filter: ['==', ['get', 'layer'], 'parking'],
        layout: { 'icon-image': ['match', ['get', 'quality'], 1, 'land-p1', 2, 'land-p2', 'land-p3'], 'icon-size': w(0.55, 1.05), 'icon-padding': 0, 'symbol-sort-key': ['get', 'quality'] },
        paint: { 'icon-opacity': ['match', ['get', 'winter'], ['yes', 'likely'], 1, 0.45] },
      }]);
    },
    'land-notices': () => vector('land-notices', 'notices', 'Vermont ANR · USDA Forest Service', [
      { type: 'fill', paint: { 'fill-color': colors(NOTICE, '#888888'), 'fill-opacity': 0.28 } },
    ]),
    'land-cliffs': () => vector('land-cliffs', 'cliffs', OSM, [{ type: 'line', layout: round, paint: { 'line-color': '#c02020', 'line-width': w(1, 4) } }]),
  };
  ctx.onStyle(() => { for (const id of Object.keys(DRAW)) if (on.has(id)) DRAW[id](); }); // fixed order: areas, then lines, then points

  // Ski runs on the Winter map by themselves, like a ski map: colour by difficulty, names only once you zoom in.
  // The "Mapped ski lines" layer, when on, replaces them with every kind of line.
  const DIFF = ['match', ['get', 'difficulty'], ['novice', 'easy'], '#2f9e4f', 'intermediate', '#2563d8', ['advanced', 'expert', 'freeride', 'extreme'], '#15171a', '#2563d8'];
  const zz = (...stops) => ['interpolate', ['linear'], ['zoom'], ...stops];
  const runs = ['all', ['==', ['get', 'layer'], 'piste'], ['in', ['get', 'k'], ['literal', ['downhill', 'glade']]], ['==', ['geometry-type'], 'LineString']];
  function winterSki() {
    const want = ['winter', 'mono'].includes(ctx.state.base) && !on.has('land-ski');
    if (want === !!map.getSource('winter-ski')) return;
    if (!want) return drop('winter-ski');
    vector('winter-ski', 'ski', OSM, [
      { type: 'line', minzoom: 11, layout: round, filter: runs, paint: { 'line-color': 'rgba(255,255,255,.9)', 'line-opacity': zz(11, 0, 12, 1), 'line-width': zz(11, 1.4, 16, 4.6) } },
      { type: 'line', minzoom: 11, layout: round, filter: ['all', runs, ['==', ['get', 'k'], 'downhill']], paint: { 'line-color': DIFF, 'line-opacity': zz(11, 0, 12, 1), 'line-width': zz(11, .6, 16, 2.6) } },
      { type: 'line', minzoom: 12, filter: ['all', runs, ['==', ['get', 'k'], 'glade']], paint: { 'line-color': DIFF, 'line-width': zz(12, .8, 16, 2.4), 'line-dasharray': [2, 1.2] } },
      { type: 'line', minzoom: 12.5, layout: round, filter: ['all', ['==', ['get', 'k'], 'nordic'], ['==', ['geometry-type'], 'LineString']], paint: { 'line-color': '#3f8f55', 'line-opacity': .85, 'line-width': zz(12.5, .5, 16, 1.6) } },
      { type: 'line', minzoom: 11, filter: is('lift'), paint: { 'line-color': '#1d2a6e', 'line-width': zz(11, .8, 16, 2.4) } },
      { type: 'symbol', minzoom: 14, filter: ['all', runs, ['has', 'name']], layout: { 'symbol-placement': 'line', 'text-field': ['get', 'name'], 'text-font': ['Noto Sans Bold'], 'text-size': zz(14, 10, 17, 12.5), 'symbol-spacing': 260, 'text-padding': 3 },
        paint: { 'text-color': DIFF, 'text-halo-color': 'rgba(255,255,255,.95)', 'text-halo-width': 1.6 } },
      { type: 'symbol', minzoom: 14.5, filter: ['all', is('lift'), ['has', 'name']], layout: { 'symbol-placement': 'line', 'text-field': ['get', 'name'], 'text-font': ['Noto Sans Bold'], 'text-size': 11, 'symbol-spacing': 300 },
        paint: { 'text-color': '#1d2a6e', 'text-halo-color': 'rgba(255,255,255,.95)', 'text-halo-width': 1.6 } },
    ]);
  }
  ctx.onStyle(winterSki);

  // ------------------------------------------------ switches
  function fader(id) {
    const el = document.createElement('div');
    el.className = 'land-controls';
    el.innerHTML = `<label>Strength <input type="range" min="0.2" max="1" step="0.05" value="${opacity[id] ?? 0.8}"></label>`;
    el.querySelector('input').addEventListener('input', e => {
      opacity[id] = +e.target.value;
      localStorage.setItem('land-opacity', JSON.stringify(opacity));
      if (map.getLayer(id)) map.setPaintProperty(id, 'raster-opacity', opacity[id]);
    });
    return el;
  }
  const add = (id, o) => ctx.addLayerToggle({
    id, group: 'Land and forest', ...o,
    show: () => { on.add(id); if (!ctx.showSource(id, true)) DRAW[id](); winterSki(); }, // hidden earlier: its tiles are still cached
    hide: () => { on.delete(id); ctx.showSource(id, false); popup?.remove(); winterSki(); },
  });
  if (have.has('openness')) add('land-open', {
    label: 'Open trees', desc: 'Room between the trees with no leaves on. Purple = likely skiable', exclusive: 'land-forest', controls: fader('land-open'),
    legend: () => `<div class="land-ramp" style="background:${OPEN_RAMP}"></div><div class="land-ends"><span>thick</span><span>wide open</span></div>
      ${sw('#faebaa', 'Field, slide or clearing')}<small>Vermont: lidar, spring 2023. NH and NY: rougher estimate from winter satellite photos, 2019–2026. Deadfall, small saplings and ledges do not show.</small>`,
  });
  if (have.has('forest_type')) add('land-forest', { label: 'Forest type', desc: 'Hardwood, softwood, young growth, open', exclusive: 'land-forest', controls: fader('land-forest'), legend: () => `${sws(FOREST)}<small>${esc(year('forest_type'))}</small>` });
  if (have.has('access')) {
    const c = fader('land-access');
    c.insertAdjacentHTML('afterbegin', `<select aria-label="Color public land by"><option value="access">Color by access</option><option value="land_type" ${landBy === 'land_type' ? 'selected' : ''}>Color by owner</option></select>`);
    c.querySelector('select').addEventListener('change', e => { landBy = e.target.value; localStorage.setItem('land-by', landBy); drop('land-access'); if (on.has('land-access')) DRAW['land-access'](); ctx.refreshLegend(); });
    add('land-access', { label: 'Public and conserved land', desc: 'Press and hold the map to see whose it is', controls: c,
      legend: () => `${sws(landBy === 'access' ? ACCESS : TYPES)}<small>VT ${esc(info.sources.vt_protected?.vintage || '')}, NH ${esc(info.sources.nh_conserved?.fetched || '')}, NY/ME PAD-US 4.1</small>` });
  }
  if (info.vectors) {
    const osmDate = `<small>OpenStreetMap, ${esc(info.sources.osm?.vintage || '')}</small>`;
    add('land-trails', { label: 'Hiking trails', desc: 'Marked routes, paths and woods roads', legend: () => sws([['#b3541e', 'Marked route', 'line'], ['#b3541e', 'Path', 'line dash'], ['#8a6d3b', 'Woods road', 'line dash']]) + osmDate });
    add('land-ski', { label: 'Mapped ski lines', desc: 'Backcountry lines, glades, Catamount Trail, resorts', legend: () => sws([[PISTE.glade, 'Glade', 'line'], [PISTE.skitour, 'Backcountry or Catamount Trail', 'line'], [PISTE.downhill, 'Resort trail', 'line'], [PISTE.nordic, 'Nordic', 'line'], [PISTE.lift, 'Lift', 'line dash']]) + osmDate });
    add('land-parking', { label: 'Winter parking', desc: 'Trailheads and lots; faded if probably not plowed', legend: () => `${sws([['#1d5fb4', 'Trailhead or agency lot'], ['#6f9fd8', 'Lot by a trail or on public land'], ['#8a8a8a', 'Other lot, zoom in']])}<small>Faded: no plowed road beside it, or listed as summer only</small>` });
    add('land-notices', { label: 'Wildlife areas and rules', desc: 'Deer wintering areas, natural areas, wilderness, ski leases, past logging', legend: () => sws([[NOTICE.deer, 'Deer wintering area: go around'], [NOTICE.natural_area, 'State natural area: no cutting'], [NOTICE.wilderness, 'Federal wilderness'], [NOTICE.ski_lease, 'Ski area lease: uphill policy applies'], [NOTICE.harvest, 'National forest timber cut']]) });
    add('land-cliffs', { label: 'Mapped cliffs', desc: 'OpenStreetMap only; most small ledges are missing', legend: () => sws([['#c02020', 'Cliff', 'line']]) });
  }

  // ------------------------------------------------ tap: whose land, what forest, how to get there
  const near = m => (m < 160 ? `${fmt.elev(m)}` : fmt.dist(m));
  const osmLink = f => (f.osm ? ` <a href="https://www.openstreetmap.org/${esc(f.osm)}" target="_blank" rel="noopener">OSM</a>` : '');
  function html(d) {
    const f = d.forest, l = d.land, u = l.units[0];
    const open = opennessText(f.openness, f.type, f.openness_from === 'satellite estimate');
    const wood = [f.type, open && `${open.toLowerCase()} (${Math.round(f.openness * 100)} of 100${f.openness_from === 'satellite estimate' ? ', satellite estimate' : ''})`,
      f.canopy_pct != null && f.type !== 'Open ground' && `${f.canopy_pct}% canopy`, f.height_m > 2 && `trees to ${fmt.elev(f.height_m)}`, f.cut_year && `cut or blown down in ${f.cut_year}`].filter(Boolean).join(', ');
    const units = l.units.slice(0, 3).map(x => `<b>${esc(x.name)}</b><br><span class="land-mute">${esc([x.type, x.holder, x.access_note].filter(Boolean).join(' · '))}</span>`).join('<br>');
    const where = d.lat < 45.012 && d.lon > -73.44 && d.lon < -71.5 && l.access === 4
      ? ' <a href="https://maps.vcgi.vermont.gov/ParcelViewer/" target="_blank" rel="noopener">Vermont parcel viewer</a>' : '';
    return `<h4>${esc(l.access_label)}</h4>
      ${u ? `<div>${units}</div>` : `<span class="land-mute">No public or conserved land on record here.${where}</span>`}
      ${wood ? `<p>${esc(wood)}</p>` : ''}
      ${d.notices.map(n => `<p class="land-warn"><b>${esc(n.name)}</b><br>${esc(n.note)}</p>`).join('')}
      <p>${esc(parkingText(d.parking, near))}${d.parking ? osmLink(d.parking) : ''}</p>
      ${d.trail ? `<p>Nearest trail: ${esc(d.trail.name || d.trail.kind)}, ${near(d.trail.distance_m)}${osmLink(d.trail)}</p>` : ''}
      ${d.ski ? `<p>Nearest mapped ski line: ${esc(d.ski.name || d.ski.kind)}, ${near(d.ski.distance_m)}${osmLink(d.ski)}</p>` : ''}
      <small>Records can be wrong or out of date. Signs on the ground win.</small>`;
  }
  ctx.onMapHold(e => {   // a hold, not a click: a click only picks tracks and pins
    // the Plan and Ski tabs use taps for themselves
    if (!on.size || ['plan', 'ski', 'segments', 'spots'].includes(ctx.currentTab())) return false;
    const r = 8, box = [[e.point.x - r, e.point.y - r], [e.point.x + r, e.point.y + r]];
    if (map.getLayer('tracks-hit') && map.queryRenderedFeatures(box, { layers: ['tracks-hit'] }).length) return false; // your own tracks win
    const { lng, lat } = e.lngLat, me = ++asked;
    if (!inArea(lng, lat)) return false;
    const hit = map.queryRenderedFeatures(box).find(f => f.source?.startsWith('land-') && f.properties.layer !== 'resort' && f.properties.name);
    popup?.remove();
    popup = new maplibregl.Popup({ maxWidth: '300px', className: 'land-popup' }).setLngLat(e.lngLat).setHTML('Looking this spot up…').addTo(map);
    ctx.json(`api/land/point?lat=${lat.toFixed(5)}&lon=${lng.toFixed(5)}`).then(d => {
      if (me !== asked) return;
      const p = hit?.properties;
      popup.setHTML(`${p ? `<p style="margin:0 16px 8px 0"><b>${esc(p.name)}</b>${p.year ? `, ${esc(p.year)}` : ''}${p.difficulty ? `, ${esc(p.difficulty)}` : ''}</p>` : ''}${html(d)}`);
    }).catch(err => me === asked && popup.setHTML(`Could not look this spot up: ${esc(err.message)}`));
    return true;
  });
}
