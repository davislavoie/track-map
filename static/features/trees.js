// Tree types: the main tree group of every forested 30 m cell, from Forest Service TreeMap 2022 (app/features/trees.py).
export async function init(ctx) {
  const { map } = ctx, ID = 'tree-types';
  const info = await ctx.json('api/trees/info').catch(() => ({ ready: false }));
  if (!info.ready) return;
  let on = false;
  const draw = () => {
    if (!on || map.getSource(ID)) return;
    map.addSource(ID, { type: 'raster', tiles: [new URL('api/trees/{z}/{x}/{y}.png', document.baseURI).href], tileSize: 256, minzoom: 8, maxzoom: 15,
      bounds: [-73.5, 42.7, -71, 45.02], attribution: 'Tree types: USDA Forest Service TreeMap 2022' });
    map.addLayer({ id: ID, type: 'raster', source: ID, paint: { 'raster-opacity': .85, 'raster-resampling': 'nearest', 'raster-fade-duration': 0 } }, ctx.belowTracks());
  };
  ctx.onStyle(draw);
  const sw = (c, t) => `<div style="display:flex;align-items:center;gap:7px"><i style="width:12px;height:12px;border-radius:3px;background:${c}"></i>${t}</div>`;
  ctx.addLayerToggle({
    id: ID, group: 'Find your line', label: 'Tree types', desc: 'Which trees grow where: open hardwoods ski best, conifers are tight',
    show() { on = true; if (!ctx.showSource(ID, true)) draw(); },
    hide() { on = false; ctx.showSource(ID, false); },
    legend: [['rgb(232,120,40)', 'Maple'], ['rgb(245,215,80)', 'Birch'], ['rgb(170,120,210)', 'Beech'], ['rgb(30,110,60)', 'Conifers (spruce, fir, hemlock, pine)'], ['rgb(150,170,120)', 'Mixed']]
      .map(([c, t]) => sw(c, t)).join('') + '<small style="color:var(--text-2)">The main group by trunk area, at 30 m. Matched from Forest Service plots, so right on average, not tree by tree. Filter ski lines by tree type in the Ski tab.</small>',
  });
}
