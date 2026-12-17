// Route planner: everything that doesn't touch the page, so node can test it (tests/test_routes.mjs).
// A route is a list of points {lat, lon, straight}. `straight` describes the leg arriving at the point:
// true = go straight there (off-trail), false = follow trails and roads. The first point's is always false.

export const PROFILES = [
  { key: 'hike', label: 'Hike' },
  { key: 'run', label: 'Run' },
  { key: 'ski', label: 'Ski tour' },
  { key: 'road', label: 'Road bike' },
  { key: 'gravel', label: 'Gravel' },
  { key: 'mtb', label: 'Mountain bike' },
];
export const MAX_POINTS = 500;

const tidy = pts => pts.map((p, i) => ({ lat: p.lat, lon: p.lon, straight: i > 0 && !!p.straight }));

// ------------------------------------------------------------ editing: each returns a new list
export const append = (pts, p) => tidy([...pts, p]);
export const move = (pts, i, { lat, lon }) => tidy(pts.map((p, k) => (k === i ? { ...p, lat, lon } : p)));
/** Put p into the leg that arrives at point i; both halves keep that leg's kind. */
export const insert = (pts, i, { lat, lon }) => tidy([...pts.slice(0, i), { lat, lon, straight: pts[i].straight }, ...pts.slice(i)]);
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
    points: tidy(pts),
  };
}

/** Planner profile for an activity's type. */
export function profileFor(type, category) {
  if (/mountain_biking|downhill_biking/.test(type)) return 'mtb';
  if (/gravel|cyclocross/.test(type)) return 'gravel';
  return { ride: 'road', run: 'run', ski: 'ski' }[category] || 'hike';
}
