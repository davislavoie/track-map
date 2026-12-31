// Time helpers for the weather bar (snow.js): which radar frames a window shows, slider ticks, short clock labels. No DOM, so it can be
// tested in node (tests/test_wx_time.mjs). Times are shown in the browser's own time zone.

const H = 36e5;
export const hourLabel = d => { const h = d.getHours(), m = d.getMinutes(); return `${h % 12 || 12}${m ? `:${String(m).padStart(2, '0')}` : ''}${h < 12 ? 'a' : 'p'}`; };
export const dayName = d => d.toLocaleDateString('en-US', { weekday: 'short' });
/** "Thu 5:40p" */
export const clockLabel = d => `${dayName(d)} ${hourLabel(d)}`;

/** The radar windows the bar offers; the first is the default (Davis, 1 Jan: 2 h back and 6 h ahead; the past only on request). */
export const RADAR_WINDOWS = [['next6', 'Next 6 h'], ['next72', 'Next 72 h'], ['past24', 'Past 24 h'], ['past72', 'Past 72 h']];
/** Hours of measured radar a window needs from /api/snow/radar?hours= */
export const radarHours = win => (win === 'past72' ? 72 : win === 'past24' ? 24 : 6);

/**
 * past: measured frames, oldest first (the last is the newest, "now"); forecast: model frames ({time, model}). Returns the frames the window
 * shows in time order and the index of "now" in them.
 *   next6: 2 h back to 6 h ahead (10-minute radar, then HRRR hourly); next72: now, then every forecast frame; past24 / past72: measured only.
 */
export function radarWindow(past, forecast, win) {
  const now = past.at(-1);
  if (!now) return { frames: [], now: 0 };
  const T = f => Date.parse(f.time), t = T(now), ahead = (forecast || []).filter(f => T(f) > t);
  const frames = win === 'next6' ? [...past.filter(f => T(f) >= t - 2 * H), ...ahead.filter(f => T(f) <= t + 6 * H + 60e3)]
    : win === 'next72' ? [now, ...ahead]
      : past.filter(f => T(f) >= t - (win === 'past72' ? 72 : 24) * H);
  return { frames, now: frames.indexOf(now) };
}

/**
 * Ticks for a slider running from t0 to t1 (ms): labelled every hour up to 8 h, every 3 h up to 30 h (days at midnight), else days;
 * unlabelled minor ticks between. [{t, label?}]
 */
export function ticks(t0, t1) {
  const span = (t1 - t0) / H, every = span <= 8 ? 1 : span <= 30 ? 3 : 24, minor = every === 1 ? 0 : every === 3 ? 1 : 6;
  const out = [], d = new Date(t0);
  d.setMinutes(0, 0, 0);
  if (+d < t0) d.setHours(d.getHours() + 1);
  for (let n = 0; +d <= t1 && n < 400; n++, d.setHours(d.getHours() + 1)) {
    const h = d.getHours();
    if (every === 24 ? h === 0 : h % every === 0) out.push({ t: +d, label: (every === 24 || (every === 3 && h === 0)) ? dayName(d) : hourLabel(d) });
    else if (minor && h % minor === 0) out.push({ t: +d });
  }
  return out;
}

/** Where step k sits on the slider, 0..1: by time when every step has one, else evenly. */
export function positions(times) {
  const n = times.length;
  if (n < 2) return times.map(() => 0);
  if (times.every(t => Number.isFinite(t)) && times.at(-1) > times[0]) return times.map(t => (t - times[0]) / (times.at(-1) - times[0]));
  return times.map((_, k) => k / (n - 1));
}
/** The step nearest to slider position x (0..1), skipping steps without data (ok[k] false). */
export function nearestStep(pos, x, ok = pos.map(() => true)) {
  let best = -1;
  pos.forEach((p, k) => { if (ok[k] && (best < 0 || Math.abs(p - x) < Math.abs(pos[best] - x))) best = k; });
  return Math.max(0, best);
}
