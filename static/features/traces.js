// GPS traces: public GPS tracks uploaded to OpenStreetMap, in one colour (app/features/traces.py). Where people actually go,
// off marked trails too. Not split by sport, and sparser than Strava's heatmap.
export async function init(ctx) {
  const { map } = ctx, ID = 'osm-traces';
  let on = false;
  const draw = () => {
    if (!on || map.getSource(ID)) return;
    map.addSource(ID, { type: 'raster', tiles: [new URL('api/traces/', document.baseURI).href + '{z}/{x}/{y}.png'], tileSize: 256, minzoom: 8, maxzoom: 18,
      bounds: [-73.5, 43.6, -71, 45.02], attribution: 'GPS traces © <a href="https://www.openstreetmap.org/traces">OpenStreetMap</a> contributors' });
    map.addLayer({ id: ID, type: 'raster', source: ID, minzoom: 8, paint: { 'raster-opacity': ['interpolate', ['linear'], ['zoom'], 8, .6, 12, .9], 'raster-fade-duration': 150 } }, ctx.belowTracks());
  };
  ctx.onStyle(draw);
  ctx.addLayerToggle({
    id: ID, group: 'Find your line', label: 'GPS traces', desc: 'Where other people have gone, from GPS tracks shared on OpenStreetMap',
    show() { on = true; draw(); },
    hide() { on = false; if (map.getLayer(ID)) map.removeLayer(ID); if (map.getSource(ID)) map.removeSource(ID); },
    legend: () => '<div style="display:flex;align-items:center;gap:7px"><i style="width:18px;height:3px;border-radius:2px;background:#ff2e88"></i>Someone went here; stronger where many did</div>'
      + '<small style="color:var(--text-2)">Shared by OpenStreetMap mappers, all sports mixed. Far fewer than Strava, so no line does not mean nobody goes there.</small>',
  });
}
