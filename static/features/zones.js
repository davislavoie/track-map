// Backcountry zones: sanctioned glades, old CCC ski trails and ravines, from the groups' and agencies' own pages (app/features/zones.py).
// A layer in "Find your line": lines where OpenStreetMap has them, a pin for every zone, and a card on tap.
// The same zones are the yardstick for the spot finder's computer-picked lines (private notes, not in this repo).

const KIND = { glade: 'Glade zone', trail: 'Ski trail', ravine: 'Ravine', tour: 'Your guidebook tour' };
const COLOR = '#0d7d74', RAVINE = '#c2410c';
const AVY = {
  forecast: 'Avalanche terrain. Read the Mount Washington Avalanche Center forecast the same morning, and carry beacon, shovel and probe with a partner who knows how to use them.',
  terrain: 'Parts of this are steep enough to avalanche, and no forecast covers it. Read the observations, carry rescue gear, and turn back when in doubt.',
  near: 'This trail stays in the trees, but it starts beside avalanche terrain covered by the Mount Washington Avalanche Center forecast.',
};

export async function init(ctx) {
  const { map, maplibregl, esc, fmt, state } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/zones.css' }));
  let data = null, on = false, markers = [], popup = null, asked = null;

  async function load() {
    if (!data) data = await ctx.json('api/zones').catch(e => { console.error('zones', e); return null; });
    return data;
  }
  const features = () => ({
    type: 'FeatureCollection',
    features: data.zones.flatMap(z => z.path.map(c => ({ type: 'Feature', properties: { id: z.id, kind: z.kind }, geometry: { type: 'LineString', coordinates: c } }))),
  });

  // ------------------------------------------------------------ map
  const LAYERS = ['zones-shadow', 'zones-edge', 'zones-line', 'zones-hit'];
  function draw() {
    if (!on || !data || map.getSource('zones')) return;
    map.addSource('zones', { type: 'geojson', data: features(), attribution: 'Ski zones: groups and agencies named on each card; lines © OpenStreetMap' });
    const color = ['case', ['==', ['get', 'kind'], 'ravine'], RAVINE, COLOR];
    const w = k => ['interpolate', ['linear'], ['zoom'], 9, k * .6, 13, k * 1.4, 16, k * 2.4];
    const before = ctx.belowTracks();
    map.addLayer({ id: 'zones-shadow', type: 'line', source: 'zones', minzoom: 9, layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': '#000', 'line-opacity': .22, 'line-blur': 2, 'line-width': w(5) } }, before);
    map.addLayer({ id: 'zones-edge', type: 'line', source: 'zones', minzoom: 9, layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': ctx.darkBase?.() ? '#16171a' : '#fff', 'line-width': w(3.6) } }, before);
    map.addLayer({ id: 'zones-line', type: 'line', source: 'zones', minzoom: 9, layout: { 'line-cap': 'round', 'line-join': 'round' }, paint: { 'line-color': color, 'line-width': w(2) } }, before);
    map.addLayer({ id: 'zones-hit', type: 'line', source: 'zones', minzoom: 9, paint: { 'line-color': '#000', 'line-opacity': 0, 'line-width': 16 } });
  }
  function undraw() {
    for (const l of LAYERS) if (map.getLayer(l)) map.removeLayer(l);
    if (map.getSource('zones')) map.removeSource('zones');
  }
  ctx.onStyle(draw);
  map.on('click', 'zones-hit', e => { if (on && e.features?.length) { e.preventDefault?.(); open(e.features[0].properties.id); } });
  map.on('mouseenter', 'zones-hit', () => { map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', 'zones-hit', () => { map.getCanvas().style.cursor = ''; });
  ctx.onMapClick(e => on && !!map.getLayer('zones-hit') && map.queryRenderedFeatures(e.point, { layers: ['zones-hit'] }).length > 0);

  function pins() {
    markers.forEach(m => m.remove());
    markers = [];
    if (!on || !data) return;
    markers = data.zones.map(z => {
      const el = document.createElement('button');
      el.type = 'button';
      el.className = `zn-pin zn-${z.kind}${z.status !== 'open' ? ' zn-private' : ''}${z.mine ? ' zn-mine' : ''}`;
      el.setAttribute('aria-label', `${z.name}, ${KIND[z.kind]}`);
      el.innerHTML = `<i></i><span>${esc(z.name)}</span>`;
      el.addEventListener('click', e => { e.stopPropagation(); open(z.id); });
      return new maplibregl.Marker({ element: el, anchor: 'left', offset: [-7, 0] }).setLngLat([z.lon, z.lat]).addTo(map);
    });
    named();
  }
  const named = () => map.getContainer().classList.toggle('zn-named', map.getZoom() >= 9.5);
  map.on('zoomend', named);

  // ------------------------------------------------------------ card
  const link = (url, text) => (/^https:\/\//.test(url || '') ? `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>` : '');
  const host = u => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch { return ''; } };
  const deg = d => `${Math.round(d)}°`;
  const WAY = ['north', 'north-east', 'east', 'south-east', 'south', 'south-west', 'west', 'north-west'];

  async function open(id) {
    asked = id;
    let z;
    try { z = await ctx.json(`api/zones/${encodeURIComponent(id)}`); } catch (e) { ctx.toast?.(`That zone could not be loaded (${e.message})`); return; }
    if (asked !== id) return;
    const t = z.terrain, u = state.units;
    const facts = [
      KIND[z.kind],
      z.vertical_m && `${fmt.elev(z.vertical_m)} of vertical${z.vertical_from === 'terrain' ? ' (measured on the map)' : ''}`,
      t && `mostly ${deg(t.slope_median)}, steepest ${deg(t.slope_steep)}`,
      t && `faces ${WAY[Math.round(t.aspect / 45) % 8]}`,
    ].filter(Boolean).join(' · ');
    const rows = [
      ['Getting there', esc(z.access) + (z.parking ? `<small>Park: ${esc(z.parking.name)}</small>` : '')],
      ['Rules', z.rules.length ? `<ul>${z.rules.map(r => `<li>${esc(r)}</li>`).join('')}</ul>` : ''],
      [z.mine ? 'Distance' : 'Season', esc(z.season || '')],
      ['Run by', esc(z.organisation)],
      ['Where', z.where === 'point' ? esc(z.location_note || 'The pin marks the zone, not a line.') : 'Lines from OpenStreetMap: check them against the signs.'],
    ].filter(r => r[1]).map(([k, v]) => `<div class="zn-row"><dt>${k}</dt><dd>${v}</dd></div>`).join('');
    const avy = z.avalanche ? `<p class="zn-avy">${esc(AVY[z.avalanche.level])} ${link(z.avalanche.url, z.avalanche.level === 'terrain' ? 'Observations' : 'Today’s forecast')}</p>` : '';
    const steep = !z.avalanche && t && t.share_over_30 >= .05 ? `<p class="zn-avy">About ${Math.round(t.share_over_30 * 100)}% of the mapped lines are 30° or steeper: steep enough to avalanche.</p>` : '';
    const drive = z.parking ? [z.parking.lat, z.parking.lon] : [z.lat, z.lon];
    const el = document.createElement('div');
    el.className = 'zn-card';
    el.innerHTML = `<h2>${esc(z.name)}</h2><p class="zn-sub">${esc(z.area)}</p><p class="zn-facts">${esc(facts)}</p>${avy}${steep}
      <p>${esc(z.what)}</p><dl>${rows}</dl>
      <p class="zn-src">${z.mine ? `From your own notes${z.checked ? `, ${esc(z.checked)}` : ''}. Only you see this. Check conditions and land rules before you go.` : `${link(z.source, `Official page (${host(z.source)})`)}${z.links.map(l => ` · ${link(l.url, l.label)}`).join('')}<br>Checked ${esc(z.checked)}. Conditions and rules change: the official page wins.`}</p>
      <div class="zn-acts">
        <button type="button" data-act="snow" ${ctx.snowReport && z.in_region ? '' : 'disabled'}>Snow report</button>
        <button type="button" data-act="plan">Plan</button>
        <a class="zn-btn" href="https://www.google.com/maps/dir/?api=1&destination=${drive[0]},${drive[1]}" target="_blank" rel="noopener">Drive${z.parking ? ' to parking' : ''}</a>
        <button type="button" data-act="fit">Show all</button>
      </div>`;
    el.addEventListener('click', e => {
      const b = e.target.closest('button[data-act]');
      if (!b) return;
      if (b.dataset.act === 'snow') ctx.snowReport(z.lat, z.lon, t ? (t.top_m + t.bottom_m) / 2 : z.elev_m ?? undefined, z.name);
      if (b.dataset.act === 'fit') fit(z);
      if (b.dataset.act === 'plan') {
        const top = topOf(z), points = [z.parking && { lat: z.parking.lat, lon: z.parking.lon, straight: false }, { lat: top[1], lon: top[0], straight: false }].filter(Boolean);
        window.dispatchEvent(new CustomEvent('trackmap:plan', { detail: { name: z.name, profile: 'ski', points } }));
        popup?.remove();
      }
    });
    popup?.remove();
    if (ctx.PHONE?.matches) ctx.setSheet?.('peek');
    // Put the zone low in the free part of the map, so the card opens above it and clears the panel and the buttons
    const box = map.getContainer().getBoundingClientRect(), panel = document.getElementById('panel')?.getBoundingClientRect();
    const left = ctx.PHONE?.matches || !panel || panel.width < 50 || panel.right > box.width * .8 ? 0 : panel.right - box.left;
    const bottom = ctx.PHONE?.matches ? innerHeight * .62 - box.top : box.height;
    const ty = bottom - Math.max(60, bottom * .12);
    map.easeTo({ center: [z.lon, z.lat], offset: [(left + box.width) / 2 - box.width / 2, ty - box.height / 2], duration: 300 });
    const p = popup = new maplibregl.Popup({ className: 'zn-pop', maxWidth: '330px', focusAfterOpen: false, anchor: 'bottom', offset: 12 }).setLngLat([z.lon, z.lat]).setDOMContent(el).addTo(map);
    p.getElement().style.setProperty('--zn-max', `${Math.round(Math.max(200, ty - (ctx.PHONE?.matches ? 200 : 90)))}px`);   // phone: clear the pills and the legend
  }
  // Where a planned route should go: the end of a mapped line farthest from the parking (lines start high or low), else the pin
  function topOf(z) {
    if (!z.parking || !z.lines.length) return [z.lon, z.lat];
    const far = c => Math.hypot((c[0] - z.parking.lon) * Math.cos(z.lat * Math.PI / 180), c[1] - z.parking.lat);
    return z.lines.flatMap(l => (l.area ? [] : [l.coords[0], l.coords[l.coords.length - 1]])).reduce((a, c) => (far(c) > far(a) ? c : a), [z.lon, z.lat]);
  }
  function fit(z) {
    const pts = z.lines.flatMap(l => l.coords).concat(z.parking ? [[z.parking.lon, z.parking.lat]] : [], [[z.lon, z.lat]]);
    const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
    ctx.fitTo([Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]);
  }

  // Units switch: re-open the card in the new units (the page changes state.units on the same click)
  document.getElementById('units')?.addEventListener('click', () => setTimeout(() => { if (popup?.isOpen() && asked) open(asked); }, 0));

  ctx.addLayerToggle({
    id: 'zones', group: 'Find your line', label: 'Backcountry zones', tile: 'zones',
    desc: 'Sanctioned glades, old CCC ski trails and ravines in Vermont and New Hampshire, from the official pages',
    async show() { on = true; if (await load()) { draw(); pins(); } },
    hide() { on = false; undraw(); pins(); popup?.remove(); },
    legend: () => `<div class="zn-key"><i style="background:${COLOR}"></i>Glade or ski trail</div><div class="zn-key"><i style="background:${RAVINE}"></i>Ravine: avalanche terrain</div>${data?.zones.some(z => z.mine) ? '<div class="zn-key"><i class="zn-key-mine"></i>Your guidebook tours (trailheads)</div>' : ''}
      <small style="color:var(--text-2)">Facts from each group's or agency's page; lines from OpenStreetMap. Not checked on the ground by us.</small>`,
  });
  window.addEventListener('trackmap:zone', e => { if (e.detail?.id) { if (!on) ctx.setLayer('zones', true); open(e.detail.id); } });
}
