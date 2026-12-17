// Tree gaps: room between evergreens, brush and boulders, from lidar (app/features/gaps.py). Best on the Winter map, zoomed in.
export async function init(ctx) {
  const { map, state } = ctx, ID = 'tree-gaps';
  let on = false;
  const draw = () => {
    if (!on || map.getSource(ID)) return;
    map.addSource(ID, { type: 'raster', tiles: [new URL('api/gaps/', document.baseURI).href + '{z}/{x}/{y}.png'], tileSize: devicePixelRatio > 1.4 ? 256 : 512, minzoom: 14, maxzoom: 18,
      bounds: [-73.45, 43.6, -71.46, 45.02], attribution: 'Tree gaps: VCGI lidar 2023' });
    map.addLayer({ id: ID, type: 'raster', source: ID, minzoom: 13.2, paint: { 'raster-opacity': .85, 'raster-resampling': 'nearest' } }, ctx.belowTracks());
  };
  ctx.onStyle(draw);
  const ft = (m, f) => (state.units === 'imperial' ? `${f} ft` : `${m} m`);
  const row = (c, t) => `<div style="display:flex;align-items:center;gap:7px"><i style="width:14px;height:14px;border-radius:4px;background:${c}"></i>${t}</div>`;
  ctx.addLayerToggle({
    id: ID, group: 'Land and forest', label: 'Tree gaps', desc: 'Room to turn between evergreens and brush. Zoom in; Vermont only', exclusive: 'land-forest',
    show() { on = true; draw(); },
    hide() { on = false; if (map.getLayer(ID)) map.removeLayer(ID); if (map.getSource(ID)) map.removeSource(ID); },
    legend: () => row('#ffcd5c', `${ft(3, 10)} clear: tight`) + row('#f58020', `${ft(5, 16)}`) + row('#d4386c', `${ft(8, 26)}`) + row('#7a2b8f', `${ft(14, 46)} or more`)
      + '<small style="color:var(--text-2)">Lidar, spring 2023. Thin saplings, deadfall, creeks and small ledges do not show.</small>',
  });
}
