// How high a river is running, as a few lines of HTML: shared by the swimming spot card (pois.js) and the what's-here card (here.js).
// w is /api/swims/water's answer (app/features/swims.py): {name, cfs, usual_cfs, level, temp_c, km, same_river, url}.

export const LEVEL = {
  low: ['Low for the date', '#8a6d1f'], normal: ['Normal for the date', '#1f7a3f'],
  high: ['High for the date: expect strong current', '#b4540a'], 'very high': ['Very high for the date: stay out', '#c02626'],
};
const flow = v => (v >= 10 ? Math.round(v).toLocaleString('en-US') : v.toFixed(1));

// own: 'river' or 'stream' when the spot is on that water, not at a swimming spot: another river's flow says nothing about it,
// so without a gauge of its own the card only says how high rivers around here are running.
export function waterHtml(w, units, link, { own = null } = {}) {
  const d = units === 'imperial' ? w.km / 1.609 : w.km, far = `${d.toFixed(d < 10 ? 1 : 0)} ${units === 'imperial' ? 'mi' : 'km'}`, [text, color] = LEVEL[w.level] || ['Flow', 'inherit'];
  const temp = w.temp_c != null ? ` · water ${units === 'imperial' ? `${Math.round(w.temp_c * 1.8 + 32)}°F` : `${Math.round(w.temp_c)}°C`}` : '';
  if (own && !w.same_river) {
    return w.level ? `No gauge on this ${own}. Rivers near here are running <b style="color:${color}">${text.split(':')[0].toLowerCase()}</b>.
      <br><span class="poi-mute">From ${link(w.url, w.name)}, ${far} away</span>` : `No gauge on this ${own}.`;
  }
  return `<b style="color:${color}">${text}</b><br>${flow(w.cfs)} cubic feet a second${w.usual_cfs != null ? `, usually ${flow(w.usual_cfs)}` : ''}${temp}
    <br><span class="poi-mute">${w.same_river ? 'Same river' : 'Nearest gauge, on other water'}, ${far} away: ${link(w.url, w.name)}</span>`;
}
