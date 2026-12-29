// Words for the ski spot finder. No DOM here, so tests can run it. h = {elev, dist, snow}: metres or cm to text.
const DIRS = ['north', 'northeast', 'east', 'southeast', 'south', 'southwest', 'west', 'northwest'];
export const facing = d => (d == null ? null : DIRS[Math.round(d / 45) % 8]);

/** Cover in plain words. cm = model depth at mid height, corrected with stations. */
export function coverText(cm, openGround, h) {
  if (cm == null) return 'Snow depth here is unknown.';
  const need = openGround > .6 ? [12, 30, 45] : [30, 60, 90];
  const word = cm < need[0] ? 'not skiable yet' : cm < need[1] ? 'thin: logs and rocks will show' : cm < need[2] ? 'skiable where the ground is smooth' : 'good cover';
  return `About ${h.snow(cm)} of snow halfway up: ${word}.`;
}

export function treesText(s) {
  const open = s.forest['5'] || 0, young = s.forest['4'] || 0;
  const main = { 1: 'hardwoods', 2: 'mixed woods', 3: 'softwoods' }[['1', '2', '3'].sort((a, b) => (s.forest[b] || 0) - (s.forest[a] || 0))[0]];
  if (open > .6) return 'Mostly open ground (field, slide or clearing).';
  if (young > .5) return 'Low growth or brush: deep snow has to bury it first.';
  const room = s.src === 2 ? (s.open >= .5 ? 'probably open' : 'openness uncertain') : s.open >= .8 ? 'wide open' : s.open >= .62 ? 'fairly open' : 'tight in places';
  const cut = s.cut ? ` Cut or blown down around ${s.cut}, so expect young growth.` : '';
  return `${room[0].toUpperCase()}${room.slice(1)} ${main}${s.open_lo < .4 ? ', with some thick patches' : ''}${s.src === 2 ? ' (satellite estimate)' : ''}.${cut}`;
}

/** Never says a slope is safe. Level 2 is the rule that hides places by default (app/features/spots.py). */
export function avalancheText(s) {
  const pct = Math.round(s.steep30 * 100), open = s.open >= .8 || (s.forest['5'] || 0) > .3 || s.height < 3;
  if (s.top > 1200 && (s.max_near >= 35 || !(s.height >= 3))) return { level: 2, text: `High-mountain avalanche terrain: ${pct}% of the ground along the line is over 30°, with steeper ground beside it or no trees. Only with an avalanche forecast, training and gear.` };
  if (pct >= 15) return { level: 2, text: `Avalanche terrain: ${pct}% of the ground along the line is over 30°${open ? ', and the trees are too far apart to hold the snow' : ''}. Bring gear and judge the snow before you drop in.` };
  if (pct >= 3) return { level: 1, text: `Some steep pitches: ${pct}% of the ground along the line is over 30°, where avalanches can start.` };
  return { level: 0, text: 'Little ground over 30° right along the line. Slopes above it and to the sides were not checked: turn on slope angle and look.' };
}

export function windText(s, storm) {
  const w = s.snow && (storm ? s.snow.wind_storm : s.snow.wind), sx = s.parts.sx;
  if (!w || sx == null) return null;
  const side = sx > 8 ? 'this line is sheltered, so drifted snow should settle here' : sx < -2 ? 'this line is exposed to it, so expect scoured or wind-packed snow' : 'this line is partly sheltered';
  return `${w.strength[0].toUpperCase()}${w.strength.slice(1)} drifting from the ${w.from}${storm ? ' is forecast' : ''}: ${side}.${sx > 8 && s.slope[2] >= 28 ? ' Wind-loaded steep ground is also where slabs form.' : ''}`;
}

export const sunText = s => (s.solar < 1 ? 'Very little winter sun, so snow stays cold and soft longest.' : s.solar > 2.2 ? 'Sunny side: snow crusts and melts sooner.' : 'Some winter sun.');

export function freshText(s, storm, h) {
  const n = s.snow;
  if (!n) return null;
  const now = n.fresh_cm ?? n.snow72_cm;
  const had = now == null ? null : now < 2 ? 'No fresh snow to speak of' : `${h.snow(now)} of new snow since the last thaw, by the weather model`;
  const on = n.crust && now != null ? `, on top of a ${n.crust}` : '';
  const next = n.fc48_cm == null ? '' : n.fc48_cm < 2 ? (storm ? ' Hardly any snow forecast in the next 48 h.' : '') : ` ${h.snow(n.fc48_cm)} more forecast in the next 48 h.`;
  return had ? `${had}${on}.${next}` : next.trim() || null;
}

export function accessText(s) {
  const pub = (s.access['1'] || 0) + (s.access['2'] || 0);
  const name = s.land[0]?.name;
  if (pub >= .9) return `Public or conserved land on record${name ? `: ${name}` : ''}.`;
  return `${pub > .1 ? `Only ${Math.round(pub * 100)}% is` : 'None of it is'} public land on record. Look for posted signs and ask the owner.`;
}

/** The warning on a line that is mostly private land (both maps show them). */
export function privateWarning(s) {
  const pub = (s.access['1'] || 0) + (s.access['2'] || 0);
  return `${pub > .1 ? `About ${Math.round((1 - pub) * 100)}% of this line` : 'This line'} crosses private land or land with unknown access. Ask the owner before you go, respect posted signs, and park legally.`;
}

/** The shorter way in: parking near the bottom, or near the top (skin up the front, ski this side, skin back up). {p, top} or null. */
export function access(s) {
  const b = s.parking[0], t = s.parking_top?.[0];
  if (t && (!b || t.distance_m < b.distance_m)) return { p: t, top: true };
  return b ? { p: b, top: false } : null;
}

export function walkText(s, h) {
  const a = access(s);
  if (!a) return 'No likely winter parking found within 5 miles of the top or the bottom.';
  const where = a.top ? 'the top, so skin up from there, ski this side and skin back up' : 'the bottom';
  return `${a.p.name || 'Unnamed lot'}: ${h.dist(a.p.distance_m)} from ${where}, in a straight line. Nobody has confirmed it is plowed, or that there is a way through.`;
}

/** Mostly private land: less than 90% of it is public or open-access, as far as the land records say. */
export const isPrivate = s => ((s.access?.['1'] || 0) + (s.access?.['2'] || 0)) < .9;

export function knownText(s, h) {
  if (s.known && s.ski_line) return `On or beside a mapped ski line${s.ski_line.name ? `, ${s.ski_line.name}` : ''}.`;
  if (s.known) return 'Partly on mapped backcountry skiing.';
  return s.ski_line ? `No ski line mapped on it; ${s.ski_line.name || 'an unnamed one'} is ${h.elev(s.ski_line.distance_m)} away.` : 'No ski line mapped here.';
}

/** Points for the planner: parking, the top, then down the line and back to the car (from the top lot: back up the line first). */
export function tour(s, down = 14) {
  const a = access(s), p = a?.p, at = ([lon, lat], straight) => ({ lat, lon, straight }), step = Math.max(1, Math.ceil((s.line.length - 1) / down));
  const line = s.line.filter((_, i) => i && (i % step === 0 || i === s.line.length - 1)).map(q => at(q, true));
  const offTrail = !s.trail_top || s.trail_top.distance_m > 150;
  const top = at(s.line[0], offTrail);
  if (!p) return [{ ...top, straight: false }, ...line];
  const car = { lat: p.lat, lon: p.lon, straight: false };
  return a.top ? [car, top, ...line, at(s.line[0], true), { ...car, straight: offTrail }] : [car, top, ...line, { ...car, straight: true }];
}
