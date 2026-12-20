// GPS traces: where other people go, from public GPS tracks uploaded to OpenStreetMap (app/features/traces.py).
// Two ways to see them, picked in the layer's controls: "Winter, off road" is a heatmap of December-April traces away from plowed
// roads and outside ski areas (mostly backcountry skiing; pipeline/winter_traces.py), "All year" is every trace in one colour.
export async function init(ctx) {
  const { map } = ctx, ID = 'osm-traces', api = new URL('api/traces/', document.baseURI).href;
  const winter = await ctx.json('api/traces/winter/info').catch(() => ({ ready: false }));
  let on = false, mode = winter.ready ? (localStorage.getItem('traces-mode') || 'winter') : 'all';
  const tiles = () => (mode === 'winter' ? `${api}winter/{z}/{x}/{y}.png?v=${winter.built}` : `${api}{z}/{x}/{y}.png`);
  const draw = () => {
    if (!on || map.getSource(ID)) return;
    map.addSource(ID, { type: 'raster', tiles: [tiles()], tileSize: 256, minzoom: mode === 'winter' ? 10 : 8, maxzoom: mode === 'winter' ? 16 : 18,
      bounds: [-73.5, 42.7, -71, 45.02], attribution: 'GPS traces © <a href="https://www.openstreetmap.org/traces">OpenStreetMap</a> contributors' });
    map.addLayer({ id: ID, type: 'raster', source: ID, minzoom: mode === 'winter' ? 10 : 8, paint: { 'raster-opacity': ['interpolate', ['linear'], ['zoom'], 8, .7, 12, .95], 'raster-fade-duration': 0 } }, ctx.belowTracks());
  };
  const undraw = () => { if (map.getLayer(ID)) map.removeLayer(ID); if (map.getSource(ID)) map.removeSource(ID); };
  ctx.onStyle(draw);

  const controls = document.createElement('div');
  controls.className = 'poi-chips';   // same chips as the Places layer
  const render = () => {
    controls.innerHTML = winter.ready ? [['winter', 'Winter, off road'], ['all', 'All year']]
      .map(([k, t]) => `<button type="button" data-mode="${k}" aria-pressed="${mode === k}">${t}</button>`).join('') : '';
  };
  render();
  controls.addEventListener('click', e => {
    const k = e.target.closest('[data-mode]')?.dataset.mode;
    if (!k || k === mode) return;
    mode = k; localStorage.setItem('traces-mode', k); render(); undraw(); draw(); ctx.refreshLegend();
  });
  const sw = (bg, t) => `<div style="display:flex;align-items:center;gap:7px"><i style="width:18px;height:6px;border-radius:3px;background:${bg}"></i>${t}</div>`;
  ctx.addLayerToggle({
    id: ID, group: 'Find your line', label: 'GPS traces', desc: 'Where other people go, from GPS tracks shared on OpenStreetMap', controls,
    show() { on = true; draw(); },
    hide() { on = false; undraw(); },
    legend: () => (mode === 'winter'
      ? sw('linear-gradient(90deg, rgba(40,90,230,.5), #28a0ff, #78e6ff, #fff)', 'One trace … many')
        + `<small style="color:var(--text-2)">December to April, away from plowed roads and outside ski areas: mostly backcountry skiing and skinning, from ${winter.traces || 'the'} public traces. Only a small share of skiers upload to OpenStreetMap, so no heat does not mean nobody goes there, and heat does not mean it is safe.</small>`
      : sw('#ff2e88', 'Someone went here; stronger where many did')
        + '<small style="color:var(--text-2)">Shared by OpenStreetMap mappers, all sports and seasons mixed. Far fewer than Strava, so no line does not mean nobody goes there.</small>'),
  });
}
