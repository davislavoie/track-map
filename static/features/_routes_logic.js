// Route planner: everything that doesn't touch the page, so node can test it (tests/test_routes.mjs).
// A route is a list of points {lat, lon, straight, name?}. `straight` describes the leg arriving at the point:
// true = go straight there (off-trail), false = follow trails and roads. The first point's is always false.
// `name` is there when the point came from the place search.

export const PROFILES = [
  { key: 'ski', label: 'Ski tour' },
  { key: 'hike', label: 'Hike' },
  { key: 'run', label: 'Run' },
  { key: 'road', label: 'Road' },
  { key: 'gravel', label: 'Gravel' },
  { key: 'mtb', label: 'Mountain' },
];
export const MAX_POINTS = 500;

const tidy = pts => pts.map((p, i) => ({ lat: p.lat, lon: p.lon, straight: i > 0 && !!p.straight, ...(p.name ? { name: p.name } : {}) }));

// ------------------------------------------------------------ editing: each returns a new list
export const append = (pts, p) => tidy([...pts, p]);
export const move = (pts, i, { lat, lon, name }) => tidy(pts.map((p, k) => (k === i ? { ...p, lat, lon, name } : p)));
/** Put p into the leg that arrives at point i; both halves keep that leg's kind. */
export const insert = (pts, i, { lat, lon, name }) => tidy([...pts.slice(0, i), { lat, lon, name, straight: pts[i].straight }, ...pts.slice(i)]);
/** Take the point at `from` out and put it back at `to`. Each point keeps how it is reached. */
export function reorder(pts, from, to) {
  const rest = pts.filter((_, k) => k !== from);
  return tidy([...rest.slice(0, to), pts[from], ...rest.slice(to)]);
}
/** Where between the ends a place fits with the least detour: the index to insert it at. */
export function bestSlot(pts, p) {
  let best = pts.length, least = Infinity;
  for (let i = 1; i < pts.length; i++) {
    const extra = distance(pts[i - 1], p) + distance(p, pts[i]) - distance(pts[i - 1], pts[i]);
    if (extra < least) { least = extra; best = i; }
  }
  return best;
}
/** The two legs around a removed point become one, off-trail only if both were. */
export const remove = (pts, i) => tidy(pts.flatMap((p, k) => (k === i ? []
  : k === i + 1 ? [{ ...p, straight: p.straight && pts[i].straight }] : [p])));
export const setLeg = (pts, i, straight) => tidy(pts.map((p, k) => (k === i ? { ...p, straight } : p)));
export const reverse = pts => tidy(pts.map((p, i) => ({ ...p, straight: !!pts[i + 1]?.straight })).reverse());
export const outAndBack = pts => tidy([...pts, ...reverse(pts).slice(1)]);
export const isLoop = pts => pts.length > 2 && distance(pts[0], pts.at(-1)) < 5;
export const closeLoop = (pts, straight) => (pts.length < 2 || isLoop(pts) ? pts : tidy([...pts, { ...pts[0], straight }]));

// ------------------------------------------------------------ undo
export const history = first => ({ past: [], now: first, future: [] });
export const push = (h, next) => ({ past: [...h.past.slice(-99), h.now], now: next, future: [] });
export const undo = h => (h.past.length ? { past: h.past.slice(0, -1), now: h.past.at(-1), future: [h.now, ...h.future] } : h);
export const redo = h => (h.future.length ? { past: [...h.past, h.now], now: h.future[0], future: h.future.slice(1) } : h);

// ------------------------------------------------------------ geometry
const RAD = Math.PI / 180, R = 6371008.8;
export function distance(a, b) {
  const h = Math.sin((b.lat - a.lat) * RAD / 2) ** 2
    + Math.cos(a.lat * RAD) * Math.cos(b.lat * RAD) * Math.sin((b.lon - a.lon) * RAD / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

/** Douglas-Peucker: the points of the line [[lon, lat], ...] needed to stay within tol metres of it. */
export function simplify(line, tol) {
  const n = line.length;
  if (n < 3) return line.slice();
  const kx = Math.cos(line[0][1] * RAD) * RAD * R, ky = RAD * R;
  const xy = line.map(([x, y]) => [x * kx, y * ky]), keep = new Uint8Array(n), stack = [[0, n - 1]];
  keep[0] = keep[n - 1] = 1;
  while (stack.length) {
    const [a, b] = stack.pop(), dx = xy[b][0] - xy[a][0], dy = xy[b][1] - xy[a][1], L = dx * dx + dy * dy;
    let worst = tol, at = -1;
    for (let i = a + 1; i < b; i++) {
      const px = xy[i][0] - xy[a][0], py = xy[i][1] - xy[a][1];
      const t = L ? Math.max(0, Math.min(1, (px * dx + py * dy) / L)) : 0;
      const d = Math.hypot(px - t * dx, py - t * dy);
      if (d > worst) { worst = d; at = i; }
    }
    if (at > 0) { keep[at] = 1; stack.push([a, at], [at, b]); }
  }
  return line.filter((_, i) => keep[i]);
}

/** A recorded line as at most `max` points. straight = keep its exact shape; otherwise follow trails through them. */
export function fromLine(line, { straight = true, max = 300, tol = 3 } = {}) {
  let kept = simplify(line, tol);
  while (kept.length > max) kept = simplify(kept, tol *= 1.5);
  return tidy(kept.map(([lon, lat]) => ({ lat, lon, straight })));
}

/** Index of the track vertex closest to a place. */
export function nearest(track, { lat, lng }) {
  const k = Math.cos(lat * RAD);
  let best = 0, d = Infinity;
  for (let i = 0; i < track.lon.length; i++) {
    const q = ((track.lon[i] - lng) * k) ** 2 + (track.lat[i] - lat) ** 2;
    if (q < d) { d = q; best = i; }
  }
  return best;
}

/** At most n indices of 0..len-1, evenly spread, always with both ends. */
export function spread(len, n) {
  if (len <= n) return Array.from({ length: len }, (_, i) => i);
  return Array.from({ length: n }, (_, i) => Math.round(i * (len - 1) / (n - 1)));
}

// ------------------------------------------------------------ legs seen before: the map redraws at once, the server answers later
const where = p => `${p.lon.toFixed(6)},${p.lat.toFixed(6)}`;
const legKey = (profile, a, b) => `${profile}|${where(a)}|${where(b)}|${b.straight ? 1 : 0}`;
/** Remember the legs of a plan the server made for these points. kind: trail, off (straight) or bad (couldn't be routed). */
export function learn(store, profile, pts, plan) {
  const t = plan.track;
  plan.legs.forEach((g, i) => {
    const key = legKey(profile, pts[i], pts[i + 1]), line = [];
    for (let k = g.start; k <= g.end; k++) line.push([t.lon[k], t.lat[k]]);
    store.delete(key);
    store.set(key, { line, kind: g.problem ? 'bad' : g.straight ? 'off' : 'trail' });
  });
  for (const k of store.keys()) { if (store.size <= 3000) break; store.delete(k); }
}
/** The best drawing there is of the leg a -> b now. exact: it is the real one. kind 'wait': nothing known, a plain line. */
export function recall(store, profile, a, b) {
  const got = store.get(legKey(profile, a, b));
  if (got) return { ...got, exact: true };
  const ends = [[a.lon, a.lat], [b.lon, b.lat]];
  if (b.straight) return { line: ends, kind: 'off', exact: true };
  for (const p of [profile, ...PROFILES.map(x => x.key)]) {
    const same = store.get(legKey(p, a, b));
    if (same) return { ...same, exact: false };
    const back = store.get(legKey(p, b, { ...a, straight: false }));
    if (back) return { line: back.line.slice().reverse(), kind: back.kind, exact: false };
  }
  return { line: ends, kind: 'wait', exact: false };
}

// ------------------------------------------------------------ things to draw
/** Degrees and colors of the slope angle layer (SLOPE_CLASSES in app/features/terrain.py, kept equal by a test). */
export const SLOPES = [[20, '#f7e463'], [25, '#f5b335'], [30, '#ee6c2a'], [35, '#d7263d'], [40, '#8e2a8b'], [45, '#2b2b6b']];
export const slopeClass = deg => { let c = -1; while (c + 1 < SLOPES.length && deg >= SLOPES[c + 1][0]) c++; return c; };
/** Stretches of one slope class: [{from, to, cls}], indices into deg, sharing their ends. Under 20 degrees is left out. */
export function slopeRuns(deg) {
  const out = [];
  let from = 0, cls = -1;
  for (let i = 0; i <= deg.length; i++) {
    const c = i < deg.length ? slopeClass(deg[i]) : -1;
    if (c === cls) continue;
    if (cls >= 0) out.push({ from, to: Math.min(i, deg.length - 1), cls });
    from = i; cls = c;
  }
  return out;
}
/** How steep the line itself is at each vertex, in degrees, over about `over` metres. */
export function lineAngle({ d, e }, over = 50) {
  let a = 0, b = 0;
  return d.map(x => {
    while (a < d.length - 1 && d[a + 1] <= x - over / 2) a++;
    while (b < d.length - 1 && d[b] < x + over / 2) b++;
    const run = d[b] - d[a];
    return run > over / 4 ? Math.atan(Math.abs(e[b] - e[a]) / run) / RAD : 0;
  });
}
/** Miles or kilometres between two markers so that they are at least px apart on the screen. */
export function markStep(metresPerPixel, unit, px = 70) {
  return [1, 2, 5, 10, 20, 50].find(s => s * unit / metresPerPixel >= px) ?? 100;
}
/** A marker every `step` units along the track: [{n, at: [lon, lat]}]. */
export function marks({ lon, lat, d }, step, unit) {
  const out = [], total = d.at(-1);
  let i = 0;
  for (let n = step; n * unit < total - 0.15 * step * unit; n += step) {
    const want = n * unit;
    while (d[i + 1] < want) i++;
    const f = (want - d[i]) / (d[i + 1] - d[i] || 1);
    out.push({ n, at: [lon[i] + (lon[i + 1] - lon[i]) * f, lat[i] + (lat[i + 1] - lat[i]) * f] });
  }
  return out;
}
/** The shape of a line as an SVG path that fits w x h, north up. Returns {d, start: [x, y]}. */
export function thumbnail(line, w, h, pad = 6) {
  if (!line?.length) return { d: '', start: [w / 2, h / 2] };
  const k = Math.cos(line[0][1] * RAD), xs = line.map(p => p[0] * k), ys = line.map(p => -p[1]);
  const x0 = Math.min(...xs), y0 = Math.min(...ys), dx = Math.max(...xs) - x0, dy = Math.max(...ys) - y0;
  const s = Math.min((w - 2 * pad) / (dx || 1e-9), (h - 2 * pad) / (dy || 1e-9));
  const ox = (w - dx * s) / 2, oy = (h - dy * s) / 2;
  const at = i => [+(ox + (xs[i] - x0) * s).toFixed(1), +(oy + (ys[i] - y0) * s).toFixed(1)];
  let d = '', last = null;
  for (let i = 0; i < line.length; i++) {
    const p = at(i);
    if (last && i < line.length - 1 && Math.hypot(p[0] - last[0], p[1] - last[1]) < 0.8) continue;
    d += `${last ? 'L' : 'M'}${p[0]},${p[1]}`; last = p;
  }
  return { d, start: at(0) };
}
/** A name for a route nobody named, from the places at its ends. */
export function suggestName(pts, profile, today) {
  const a = pts[0]?.name, b = pts.at(-1)?.name, label = PROFILES.find(p => p.key === profile)?.label ?? 'Route';
  const kind = { road: 'Road ride', gravel: 'Gravel ride', mtb: 'Mountain bike ride' }[profile] ?? label;
  if (a && b && a !== b) return `${a} to ${b}`.slice(0, 100);
  if (a) return `${kind} from ${a}`.slice(0, 100);
  if (b) return `${kind} to ${b}`.slice(0, 100);
  return `${kind}, ${today}`;
}

// ------------------------------------------------------------ routes from other features and stored drafts
/** Check a {name, profile, points} from outside. Throws with a readable reason. One point is fine: a start. */
export function clean(d) {
  const pts = d?.points;
  if (!Array.isArray(pts) || !pts.length) throw new Error('no points');
  if (pts.length > MAX_POINTS) throw new Error(`more than ${MAX_POINTS} points`);
  for (const p of pts) {
    if (!Number.isFinite(p?.lat) || !Number.isFinite(p?.lon) || Math.abs(p.lat) > 85 || Math.abs(p.lon) > 180) throw new Error('bad coordinates');
  }
  return {
    name: String(d.name ?? '').replace(/\s+/g, ' ').trim().slice(0, 100),
    profile: PROFILES.some(p => p.key === d.profile) ? d.profile : 'hike',
    points: tidy(pts.map(p => ({ ...p, name: typeof p.name === 'string' ? p.name.replace(/\s+/g, ' ').trim().slice(0, 80) : '' }))),
  };
}

/** Planner profile for an activity's type. */
export function profileFor(type, category) {
  if (/mountain_biking|downhill_biking/.test(type)) return 'mtb';
  if (/gravel|cyclocross/.test(type)) return 'gravel';
  return { ride: 'road', run: 'run', ski: 'ski' }[category] || 'hike';
}
