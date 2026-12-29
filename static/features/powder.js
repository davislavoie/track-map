// Powder stashes: where wind-blown snow piles up and stays soft (app/features/powder.py), with last winter in a few numbers.
import { AREA } from '../area.js';
export async function init(ctx) {
  const { map, esc } = ctx, ID = 'powder';
  let info, season = null, on = false;
  try { info = await ctx.json('api/powder/info'); } catch { return; }
  if (!info.ready) return;
  ctx.json('api/powder/season').then(d => { season = d; ctx.refreshLegend(); }).catch(() => {});
  const draw = () => {
    if (!on || map.getSource(ID)) return;
    map.addSource(ID, { type: 'raster', tiles: [new URL('api/powder/', document.baseURI).href + `{z}/{x}/{y}.png?v=${info.version}`], tileSize: 256, minzoom: 8, maxzoom: 16, bounds: AREA });
    map.addLayer({ id: ID, type: 'raster', source: ID, paint: { 'raster-opacity': .85, 'raster-fade-duration': 150 } }, ctx.belowTracks());
  };
  ctx.onStyle(draw);
  const cm = v => (ctx.state.units === 'imperial' ? `${Math.round(v / 2.54)} in` : `${Math.round(v)} cm`);
  function legend() {
    const ramp = '<div style="height:10px;border-radius:5px;background:linear-gradient(90deg,#ffc53d,#f5761a,#d4386c,#7a2b8f)"></div><div style="display:flex;justify-content:space-between;color:var(--text-2)"><span>some</span><span>most</span></div>';
    const s = season?.summary;
    const top = s && Object.entries(s.drift_from_pct).sort((a, b) => b[1] - a[1]).slice(0, 2).map(([k, v]) => `${k} ${Math.round(v)}%`).join(', ');
    const snow = s?.season_snow_cm?.['Mansfield-Bolton'];
    const last = s ? `<p style="margin-top:6px">Last winter: ${s.storms} storms; ${snow ? `${cm(snow['1000'])} of snowfall at ${ctx.state.units === 'imperial' ? '3,300 ft' : '1,000 m'} on Mansfield–Bolton; ` : ''}snow moved by wind mostly from ${esc(top)}.</p>` : '';
    return `${ramp}${last}<small style="color:var(--text-2)">Lee slopes just below a ridge, skiable pitch, open trees, little sun, from the terrain and last winter's winds. Where powder collects, slabs form too.</small>`;
  }
  ctx.addLayerToggle({
    id: ID, group: 'Find your line', label: 'Powder stashes', desc: 'Where wind-blown snow collects and stays soft',
    show() { on = true; draw(); }, hide() { on = false; if (map.getLayer(ID)) map.removeLayer(ID); if (map.getSource(ID)) map.removeSource(ID); }, legend,
  });
}
