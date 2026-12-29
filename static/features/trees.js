// Tree types: the main tree group of every forested 30 m cell, from Forest Service TreeMap 2022 (app/features/trees.py).
export async function init(ctx) {
  const { map, maplibregl, esc } = ctx, ID = 'tree-types';
  const info = await ctx.json('api/trees/info').catch(() => ({ ready: false }));
  if (!info.ready) return;
  let on = false;
  const draw = () => {
    if (!on || map.getSource(ID)) return;
    map.addSource(ID, { type: 'raster', tiles: [new URL('api/trees/', document.baseURI).href + '{z}/{x}/{y}.png'], tileSize: 256, minzoom: 8, maxzoom: 15,
      bounds: [-73.5, 42.7, -71, 45.02], attribution: 'Tree types: USDA Forest Service TreeMap 2022' });
    map.addLayer({ id: ID, type: 'raster', source: ID, paint: { 'raster-opacity': .85, 'raster-resampling': 'nearest', 'raster-fade-duration': 0 } }, ctx.belowTracks());
  };
  ctx.onStyle(draw);
  const sw = (c, t) => `<div style="display:flex;align-items:center;gap:7px"><i style="width:12px;height:12px;border-radius:3px;background:${c}"></i>${t}</div>`;
  ctx.addLayerToggle({
    id: ID, group: 'Find your line', label: 'Tree types', desc: 'Which trees grow where: open hardwoods ski best, conifers are tight. Press and hold the map for the mix',
    show() { on = true; if (!ctx.showSource(ID, true)) draw(); },
    hide() { on = false; ctx.showSource(ID, false); },
    legend: [['rgb(232,120,40)', 'Maple'], ['rgb(245,215,80)', 'Birch'], ['rgb(170,120,210)', 'Beech'], ['rgb(30,110,60)', 'Conifers (spruce, fir, hemlock, pine)'], ['rgb(150,170,120)', 'Mixed']]
      .map(([c, t]) => sw(c, t)).join('') + '<small style="color:var(--text-2)">The main group by trunk area, on a ${ctx.state.units === 'imperial' ? '100 ft' : '30 m'} grid. Matched from Forest Service plots, so right on average, not tree by tree. Press and hold the map for the species there. Filter ski lines by tree type in the Ski tab.</small>',
  });

  // tap: that cell's species mix (bars are share of trunk area)
  const COLOR = { maple: 'rgb(232,120,40)', birch: 'rgb(245,215,80)', beech: 'rgb(170,120,210)', conifer: 'rgb(30,110,60)', mixed: 'rgb(150,170,120)' };
  const LABEL = { maple: 'Maple', birch: 'Birch', beech: 'Beech', conifer: 'Conifers', mixed: 'Mixed' };
  let popup, asked = 0;
  const bar = (t, v, c) => `<div style="display:grid;grid-template-columns:1fr 70px 34px;gap:6px;align-items:center;font-size:12px">
    <span>${esc(t)}</span><span style="height:6px;border-radius:3px;background:var(--line,#ddd)"><i style="display:block;height:100%;width:${Math.round(v * 100)}%;border-radius:3px;background:${c}"></i></span>
    <span style="text-align:right;color:var(--text-2)">${Math.round(v * 100)}%</span></div>`;
  ctx.onMapHold(e => {   // a hold, not a click: a click only picks tracks and pins
    if (!on || !map.getLayer(ID) || map.getLayoutProperty(ID, 'visibility') === 'none') return false;
    if (['plan', 'ski', 'segments', 'spots'].includes(ctx.currentTab())) return false;   // those tabs use taps themselves
    const r = 8, box = [[e.point.x - r, e.point.y - r], [e.point.x + r, e.point.y + r]];
    if (map.getLayer('tracks-hit') && map.queryRenderedFeatures(box, { layers: ['tracks-hit'] }).length) return false;   // your own tracks win
    const { lng, lat } = e.lngLat, me = ++asked;
    popup?.remove();
    popup = new maplibregl.Popup({ maxWidth: '260px', className: 'land-popup' }).setLngLat(e.lngLat).setHTML('Looking up the trees…').addTo(map);
    ctx.json(`api/trees/point?lat=${lat.toFixed(5)}&lon=${lng.toFixed(5)}`).then(d => {
      if (me !== asked) return;
      popup.setHTML(`<h4><i style="display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;background:${COLOR[d.main]}"></i>${LABEL[d.main]}</h4>
        <div style="display:grid;gap:3px;margin:6px 0">${d.top.map(([n, v, g]) => bar(n, v, COLOR[g])).join('')}</div>
        <small style="color:var(--text-2)">Share of trunk area in the matched Forest Service plot (30 m cell). Right on average, not tree by tree.</small>`);
    }).catch(() => me === asked && popup.setHTML('No tree data here.'));
    return true;
  });
}
