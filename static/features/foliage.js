// Fall foliage: when the leaves usually turn, day by day (app/features/foliage.py). A slider moves through the season.
export async function init(ctx) {
  const { map, maplibregl, esc } = ctx, ID = 'foliage';
  const info = await ctx.json('api/foliage/info').catch(() => ({ ready: false }));
  if (!info.ready) return;
  const date = n => new Date(Date.UTC(2027, 0, n)).toLocaleDateString('en-US', { month: 'long', day: 'numeric', timeZone: 'UTC' });   // 2027: any year without 29 February
  const today = () => { const d = new Date(); return Math.round((Date.UTC(2027, d.getMonth(), d.getDate()) - Date.UTC(2026, 11, 31)) / 864e5); };
  let on = false, day = today();
  if (day < info.first || day > info.last) day = 278;   // 5 October
  const url = () => `${new URL('api/foliage/', document.baseURI).href}${day}/{z}/{x}/{y}.png`;
  const draw = () => {
    if (!on || map.getSource(ID)) return;
    map.addSource(ID, { type: 'raster', tiles: [url()], tileSize: 256, minzoom: 8, maxzoom: 14, bounds: [-73.5, 42.7, -71, 45.02], attribution: 'Foliage: from Vermont FPR peak dates and USDA TreeMap 2022' });
    map.addLayer({ id: ID, type: 'raster', source: ID, paint: { 'raster-opacity': .85, 'raster-resampling': 'nearest', 'raster-fade-duration': 150 } }, ctx.belowTracks());
  };
  ctx.onStyle(draw);
  const box = document.createElement('div');
  box.innerHTML = `<label style="display:block">Around <b>${date(day)}</b><input type="range" min="${info.first}" max="${info.last}" value="${day}" aria-label="Day of the season" style="width:100%;accent-color:var(--accent)"></label>`;
  const slider = box.querySelector('input');
  slider.addEventListener('input', () => { day = +slider.value; box.querySelector('b').textContent = date(day); slider.setAttribute('aria-valuetext', date(day)); });
  slider.addEventListener('change', () => map.getSource(ID)?.setTiles([url()]));
  ctx.addLayerToggle({
    id: ID, group: 'On the ground', label: 'Fall foliage', desc: 'When the leaves usually turn, by height and kind of tree', controls: box,
    show() { on = true; if (!ctx.showSource(ID, true)) draw(); },
    hide() { on = false; popup?.remove(); ctx.showSource(ID, false); },
    legend: info.stages.map(([n, c]) => `<div style="display:flex;align-items:center;gap:7px"><i style="width:12px;height:12px;border-radius:3px;background:${c}"></i>${esc(n)}</div>`).join('')
      + '<small style="color:var(--text-2)">An average year, worked out from 30 years of peak dates on Mount Mansfield. A real year can be a week or two off, and nobody has checked it elsewhere. Conifers stay green. Press and hold the map for a date.</small>',
  });

  let popup, asked = 0;
  const NAME = { maple: 'Mostly maple', birch: 'Mostly birch', beech: 'Mostly beech', mixed: 'Mixed trees' };
  ctx.onMapHold(e => {
    if (!on || !map.getLayer(ID) || ['plan', 'ski', 'segments', 'spots'].includes(ctx.currentTab())) return false;   // those tabs use taps themselves
    const { lng, lat } = e.lngLat, me = ++asked;
    popup?.remove();
    popup = new maplibregl.Popup({ maxWidth: '240px', className: 'land-popup' }).setLngLat(e.lngLat).setHTML('Looking up the trees…').addTo(map);
    ctx.json(`api/foliage/point?lat=${lat.toFixed(5)}&lon=${lng.toFixed(5)}`).then(d => {
      if (me === asked) popup.setHTML(`<h4>Usual peak: ${date(d.peak)}</h4><p style="margin:4px 0 0">${NAME[d.group]}. Give or take a week or two.</p>`);
    }).catch(() => me === asked && popup.setHTML('No trees here that turn.'));
    return true;
  });
}
