// Shelters: lean-tos, camps, cabins and huts to spend the night, merged from clubs, agencies, OpenStreetMap and hand-checked local
// maps (app/features/shelters.py). A layer in "On the ground": an icon for each, and a card with its sources on tap.

const KINDS = {   // kind: [label, colour, icon]
  'lean-to': ['Lean-to (3 walls)', '#d9731f', 'lean'],
  cabin: ['Cabin, camp or lodge (4 walls)', '#7a4a2a', 'house'],
  hut: ['Staffed or reservable hut', '#1f6fb2', 'house'],
  warming: ['Warming or emergency hut (often unlocked)', '#0e8a7e', 'house'],
  shelter: ['Shelter, type not recorded', '#6b7280', 'lean'],
};

export async function init(ctx) {
  const { map, maplibregl, esc, $ } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/shelters.css' }));
  let data = null, on = false, popup = null;

  function icons() {   // drawn, because the picture base maps have no fonts
    for (const [kind, [, color, shape]] of Object.entries(KINDS)) {
      const name = `sh-${kind}`;
      if (map.hasImage(name)) continue;
      const c = document.createElement('canvas'); c.width = c.height = 40;
      const g = c.getContext('2d');
      g.fillStyle = '#fff'; g.beginPath(); g.arc(20, 20, 19, 0, 7); g.fill();
      g.fillStyle = color; g.beginPath(); g.arc(20, 20, 16, 0, 7); g.fill();
      g.strokeStyle = g.fillStyle = '#fff'; g.lineWidth = 3; g.lineJoin = 'round';
      g.beginPath();
      if (shape === 'lean') { g.moveTo(9, 28); g.lineTo(20, 10); g.lineTo(31, 28); g.stroke(); g.fillRect(14, 26, 12, 3); }   // open front
      else { g.moveTo(9, 20); g.lineTo(20, 10); g.lineTo(31, 20); g.closePath(); g.fill(); g.fillRect(13, 19, 14, 10); }  // walls all round
      map.addImage(name, g.getImageData(0, 0, 40, 40), { pixelRatio: 2 });
    }
  }
  const geojson = () => ({ type: 'FeatureCollection', features: data.shelters.map(s => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [s.lon, s.lat] }, properties: { id: s.id, kind: s.kind, camp: s.campground ? 1 : 0 } })) });
  function draw() {
    if (!on || !data || map.getSource('shelters')) return;
    icons();
    map.addSource('shelters', { type: 'geojson', data: geojson(), attribution: 'Shelters: Green Mountain Club, ATC/NPS, USFS, © OpenStreetMap, local maps' });
    map.addLayer({ id: 'shelters', type: 'symbol', source: 'shelters', layout: {
      'icon-image': ['concat', 'sh-', ['get', 'kind']], 'icon-allow-overlap': true, 'symbol-sort-key': ['get', 'camp'],
      'icon-size': ['interpolate', ['linear'], ['zoom'], 7, ['case', ['==', ['get', 'camp'], 1], .5, .7], 11, ['case', ['==', ['get', 'camp'], 1], .75, 1], 14, ['case', ['==', ['get', 'camp'], 1], .95, 1.3]] } });
  }
  ctx.onStyle(draw);

  function card(s) {
    const facts = [KINDS[s.kind]?.[0] || s.kind, s.capacity && `sleeps ${esc(s.capacity)}`, s.built && `built ${esc(s.built)}`].filter(Boolean).join(' · ');
    const seen = new Set(), links = s.sources.filter(x => !seen.has(x.url) && seen.add(x.url))
      .map(x => `<li>${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.name)}</a>` : esc(x.name)}</li>`).join('');
    return `<h4>${esc(s.name)}</h4><p>${facts}</p>${s.operator ? `<p class="sh-mute">${esc(s.operator)}</p>` : ''}${s.note ? `<p>${esc(s.note)}</p>` : ''}
      <small>On ${s.sources.length === 1 ? 'one source' : `${seen.size} sources`}:</small><ul class="sh-src">${links}</ul>
      <small>${s.lat.toFixed(5)}, ${s.lon.toFixed(5)} · <a href="https://www.google.com/maps/dir/?api=1&destination=${s.lat},${s.lon}" target="_blank" rel="noopener">Directions</a>.
      Check with the owner before you count on it: some are first come, some need a reservation, and some are gone.</small>`;
  }
  // a finger is wider than the icon: take the nearest shelter within a few pixels of the tap
  ctx.onMapClick(e => {
    if (!on || !map.getLayer('shelters')) return false;
    const r = ctx.PHONE.matches ? 18 : 8, { x, y } = e.point;
    const hits = map.queryRenderedFeatures([[x - r, y - r], [x + r, y + r]], { layers: ['shelters'] });
    if (!hits.length) return false;
    const near = f => { const q = map.project(f.geometry.coordinates); return (q.x - x) ** 2 + (q.y - y) ** 2; };
    const s = data?.shelters[hits.reduce((a, b) => (near(a) <= near(b) ? a : b)).properties.id];
    if (!s) return false;
    popup?.remove();
    const phone = ctx.PHONE.matches;
    if (phone) {   // the card opens above the shelter, so move the shelter low in the map you can see, above the bottom panel
      const c = map.getContainer(), free = c.clientHeight - $('panel').getBoundingClientRect().height;
      map.easeTo({ center: [s.lon, s.lat], offset: [0, Math.max(0, free * 0.85 - c.clientHeight / 2)], duration: 300 });
    }
    popup = new maplibregl.Popup({ maxWidth: phone ? 'calc(100vw - 24px)' : '320px', className: 'sh-popup', anchor: phone ? 'bottom' : undefined })
      .setLngLat([s.lon, s.lat]).setHTML(card(s)).addTo(map);
    return true;
  }, true);   // before the land and terrain "about this spot" cards, which take any tap
  map.on('mouseenter', 'shelters', () => { map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', 'shelters', () => { map.getCanvas().style.cursor = ''; });

  const sw = ([c, t]) => `<div class="sh-key"><i style="background:${c}"></i>${t}</div>`;
  ctx.addLayerToggle({
    id: 'shelters', group: 'On the ground', label: 'Shelters', desc: 'Lean-tos, camps, cabins and huts to spend the night',
    async show() {
      on = true;
      data ??= await ctx.json('api/shelters').catch(e => { ctx.toast(`Shelters: ${e.message}`); return null; });
      ctx.refreshLegend();
      if (!ctx.showSource('shelters', true)) draw();
    },
    hide() { on = false; ctx.showSource('shelters', false); popup?.remove(); },
    legend: () => Object.values(KINDS).map(([t, c]) => sw([c, t])).join('')
      + `<small style="color:var(--text-2)">${data ? `${data.shelters.length} places. ` : ''}Smaller icons are campground lean-tos. Tap one for its sources.</small>`
      + (data?.unlocated?.length ? `<details class="sh-more"><summary>${data.unlocated.length} more with no public location</summary><ul>${data.unlocated.map(u =>
        `<li><a href="${esc(u.sources[0].url)}" target="_blank" rel="noopener">${esc(u.name)}</a>${u.operator ? ` <span>${esc(u.operator)}</span>` : ''}</li>`).join('')}</ul>
        <small>Some huts give directions only when you book.</small></details>` : ''),
  });
}
