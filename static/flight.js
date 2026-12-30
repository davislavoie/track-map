/* 3D fly-through: a camera on rails along a track, and the small player under it.

   import { createFlight } from './flight.js';                 // the stylesheet flight.css is loaded by the module
   const fly = createFlight({
     map,                                    // MapLibre map
     onState(state, info) {},                // 'preparing' | 'flying' | 'paused' | 'stopped'; info = {line, finished}
     onTick([lon, lat], progress, info) {},  // about 15 times a second; progress 0..1 of the distance, info = {d, ele, seconds}
     color: category => '#22d36b',           // the moving dot (accent green)
     fmt: { dist: m => '', elev: m => '' },  // text in the player
     terrain: () => ({ source: 'dem', exaggeration: 1.3 }),   // what to fly over; the module calls map.setTerrain once, before it starts
     phone: () => false,                     // fewer pixels, smaller tile cache
     mount(el) {}, unmount(el) {},           // where the player goes; default: fixed at the bottom of the page
     hide: layer => undefined,               // true/false overrules which layers are hidden in flight, undefined = the usual choice
     adaptive: true,                         // lower the resolution when frames are slow
   });
   await fly.play(line)     line = {coords: [[lon, lat], ...], category, style} or {track: {lon: [], lat: [], d: []}, category, style}
                            style 'ski' = low, close behind, down the fall line; 'tour' = higher and calmer. Default: ski if under 8 km and it goes down.
                            resolves to false when it was cancelled or there is nothing to fly along
   fly.pause()  fly.resume()  fly.toggle()  fly.seek(0..1)  fly.speed(1 | 2)  fly.stop()  fly.destroy()
   fly.state, fly.active (preparing, flying or paused), fly.progress

   How it stays smooth. The whole camera path is worked out before the start: the track is cleaned, resampled and smoothed, the heading and the
   height are smoothed over time in both directions (no lag, no chasing), and the camera is kept clear of the ground. In flight a frame is one
   table lookup. The zoom never changes, so tile levels don't switch and MapLibre can keep the ground pictures it has already drawn. The map runs
   one long easeTo and we only tell it where the camera is (transformCameraUpdate): so there is one movestart and one moveend per flight, not
   one per frame. The dot is drawn in the same frame by a custom layer, without touching any source. */

const R = 6371008.8, RAD = Math.PI / 180, M = R * RAD, EARTH = 2 * Math.PI * R;
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const mix = (a, b, f) => a + (b - a) * f;
const ease = x => { x = clamp(x, 0, 1); return x * x * x * (x * (6 * x - 15) + 10); };
const turn = (a, b) => ((b - a + 540) % 360 + 360) % 360 - 180;       // shortest way round, degrees
const mercX = lon => (lon + 180) / 360, mercY = lat => .5 - Math.log(Math.tan(Math.PI / 4 + lat * RAD / 2)) / (2 * Math.PI);

// ------------------------------------------------------------ the path (no browser needed, see tests/test_flight.mjs)
/** Gaussian smoothing, sigma in samples. The ends stay where they are (the series is mirrored through them). */
export function smooth(a, sigma) {
  const n = a.length, r = Math.min(n - 1, Math.ceil(sigma * 3));
  if (r < 1 || sigma < .3) return Float64Array.from(a);
  const k = new Float64Array(r + 1); let sum = 0;
  for (let i = 0; i <= r; i++) { k[i] = Math.exp(-i * i / (2 * sigma * sigma)); sum += i ? 2 * k[i] : k[i]; }
  const at = i => (i < 0 ? 2 * a[0] - a[-i] : i >= n ? 2 * a[n - 1] - a[2 * n - 2 - i] : a[i]);
  return Float64Array.from(a, (v, i) => { let s = v * k[0]; for (let j = 1; j <= r; j++) s += k[j] * (at(i - j) + at(i + j)); return s / sum; });
}
/** Highest value within r samples: smoothing this afterwards stays (nearly) above the original. */
function highest(a, r) {
  const out = new Float64Array(a.length), q = [];
  for (let i = 0, j = 0; i < a.length; i++) {
    for (; j < a.length && j <= i + r; j++) { while (q.length && a[q.at(-1)] <= a[j]) q.pop(); q.push(j); }
    while (q[0] < i - r) q.shift();
    out[i] = a[q[0]];
  }
  return out;
}
/** Cubic B-spline through evenly spaced samples: position, speed and acceleration are all continuous. */
function spline(a, x) {
  const n = a.length, i = clamp(Math.floor(x), 0, n - 2), f = clamp(x - i, 0, 1), g = 1 - f;
  const p0 = i ? a[i - 1] : 2 * a[0] - a[1], p3 = i + 2 < n ? a[i + 2] : 2 * a[n - 1] - a[n - 2];
  return (g * g * g * p0 + (3 * f * f * f - 6 * f * f + 4) * a[i] + (3 * g * g * g - 6 * g * g + 4) * a[i + 1] + f * f * f * p3) / 6;
}
const lookup = (xs, ys, x, from = 0) => { let i = from; while (i < xs.length - 2 && xs[i + 1] < x) i++; const w = xs[i + 1] - xs[i]; return [w > 0 ? mix(ys[i], ys[i + 1], clamp((x - xs[i]) / w, 0, 1)) : ys[i], i]; };
const resample = (xs, ys, at) => { let i = 0, v; return Float64Array.from(at, x => { [v, i] = lookup(xs, ys, x, i); return v; }); };
const lengths = (x, y) => { const d = new Float64Array(x.length); for (let i = 1; i < d.length; i++) d[i] = d[i - 1] + Math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]); return d; };

export const STYLES = {
  // back: metres behind the dot. height: above it. clear: above the ground under the camera. turn: degrees a second at most.
  // metres: film speed. Times in seconds of film.
  ski: { metres: 42, min: 14, max: 75, back: 430, height: 210, clear: 95, rise: 1.5, turn: 20, calm: 1.1, look: 3, lift: 12 },
  tour: { metres: 190, min: 26, max: 110, back: 1150, height: 720, clear: 320, rise: 1.6, turn: 14, calm: 1.7, look: 4, lift: 11 },
};
const STEP = 1 / 20;   // seconds between samples of the path

/** Metres east and north of the middle of the track. */
export function frame(coords) {
  const lons = coords.map(c => c[0]), lats = coords.map(c => c[1]), mid = a => (a.reduce((m, v) => Math.min(m, v), Infinity) + a.reduce((m, v) => Math.max(m, v), -Infinity)) / 2;
  const lon0 = mid(lons), lat0 = mid(lats), kx = M * Math.cos(lat0 * RAD);
  return { lon0, lat0, to: (lon, lat) => [(lon - lon0) * kx, (lat - lat0) * M], from: (x, y) => [lon0 + x / kx, lat0 + y / M] };
}

/** coords: [[lon, lat]...], ground(x, y): height in metres, exaggeration included. aspect: width / height of the map. Null when too short. */
export function buildPath(coords, { ground = () => 0, style = 'tour', aspect = 1.5, fov = 36.87, d: given = null } = {}) {
  const o = STYLES[style];
  const ok = coords.map((c, i) => [c[0], c[1], i]).filter(c => Number.isFinite(c[0]) && Number.isFinite(c[1]));
  if (ok.length < 2) return null;
  const at = frame(ok), raw = ok.map(c => [...at.to(c[0], c[1]), c[2]]);
  // standing still draws little balls of noise: only points 12 m apart count
  const pts = [raw[0]];
  for (const p of raw) if (Math.hypot(p[0] - pts.at(-1)[0], p[1] - pts.at(-1)[1]) >= 12) pts.push(p);
  if (pts.length > 1) pts[pts.length - 1] = raw.at(-1);
  const x0 = pts.map(p => p[0]), y0 = pts.map(p => p[1]), d0 = lengths(x0, y0), total0 = d0.at(-1);
  if (pts.length < 2 || total0 < 40) return null;
  const recorded = given ? pts.map(p => given[p[2]]) : d0;

  // the dot: the track without the shaking, then measured again so it moves at a steady speed
  const n0 = clamp(Math.ceil(total0 / 4), 40, 6000), ds = total0 / n0, even = Float64Array.from({ length: n0 + 1 }, (_, i) => i * ds);
  const sig = Math.max(style === 'ski' ? 12 : 16, total0 / 3500) / ds;
  const px = smooth(resample(d0, x0, even), sig), py = smooth(resample(d0, y0, even), sig), pd = resample(d0, recorded, even);
  const len = lengths(px, py), total = len.at(-1);
  const ramp = 1.8, seconds = clamp(total / o.metres, o.min, o.max) * (style === 'tour' && total < 25000 ? mix(.75, 1, total / 25000) : 1) + ramp, v = total / (seconds - ramp);
  const run = t => { const f = u => { u = clamp(u, 0, 1); return ramp * (u ** 3 - u ** 4 / 2); }, r = t => (t < ramp ? f(t / ramp) : ramp / 2 + t - ramp); return v * (t < seconds / 2 ? r(t) : seconds - ramp - r(seconds - t)); };
  const n = Math.ceil(seconds / STEP) + 1, step = seconds / (n - 1), s = Float64Array.from({ length: n }, (_, i) => run(i * step));
  const x = resample(len, px, s), y = resample(len, py, s), d = resample(len, pd, s), g = sec => sec / step;

  // what the camera follows: the same line, calmer
  const ax = smooth(x, g(o.calm)), ay = smooth(y, g(o.calm));
  let vx = new Float64Array(n), vy = new Float64Array(n);
  const reach = o.look * v;
  for (let i = 0, a = 0, b = 0; i < n; i++) {   // from a little behind to well ahead
    while (a < i && s[i] - s[a] > reach * .35) a++;
    while (b < n - 1 && s[b] - s[i] < reach) b++;
    vx[i] = ax[b] - ax[a]; vy[i] = ay[b] - ay[a];
  }
  vx = smooth(vx, g(.8)); vy = smooth(vy, g(.8));
  let h = new Float64Array(n), was = Math.atan2(vx[0], vy[0]) / RAD;
  for (let i = 0; i < n; i++) { if (Math.hypot(vx[i], vy[i]) > reach * .02) was += turn(was, Math.atan2(vx[i], vy[i]) / RAD); h[i] = was; }
  const fastest = a => { let m = 0; for (let i = 1; i < n; i++) m = Math.max(m, Math.abs(a[i] - a[i - 1]) / step); return m; };
  const want = h;
  for (let sec = 1; ; sec *= 1.3) { h = smooth(want, g(sec)); if (fastest(h) <= o.turn || sec > 6) break; }
  if (fastest(h) > o.turn) {   // hairpin after hairpin: turn as fast as allowed and no faster, then round it off
    for (let i = 1; i < n; i++) h[i] = h[i - 1] + clamp(h[i] - h[i - 1], -o.turn * step, o.turn * step);
    h = smooth(h, g(1.2));
  }

  // far enough back to keep the dot in a narrow (phone) picture
  const side = Math.tan(fov * RAD / 2) * aspect, off = Float64Array.from(x, (v, i) => Math.abs((v - ax[i]) * Math.cos(h[i] * RAD) - (y[i] - ay[i]) * Math.sin(h[i] * RAD))).sort()[Math.floor(n * .97)];
  const grow = clamp(off / (side * .6) / o.back, aspect < .8 ? 1.25 : 1, 2.2), back = o.back * grow, height = o.height * grow;

  const zDot = Float64Array.from(x, (v, i) => ground(v, y[i])), za = smooth(zDot, g(o.calm * 1.2));
  const cx = Float64Array.from(ax, (v, i) => v - back * Math.sin(h[i] * RAD)), cy = Float64Array.from(ay, (v, i) => v - back * Math.cos(h[i] * RAD));
  const need = Float64Array.from(za, (z, i) => {
    let top = z + height;
    for (let f = .2; f < .95; f += .15) top = Math.max(top, z + (ground(mix(ax[i], cx[i], f), mix(ay[i], cy[i], f)) + o.clear * (.25 + .3 * f) - z) / f);   // nothing between it and the dot
    return Math.max(Math.min(top, z + back * o.rise), ground(cx[i], cy[i]) + o.clear);
  });
  const cz = smooth(highest(need, g(2.2)), g(1.9));
  // look a little over the dot, so it sits in the lower part of the picture and there is something to see ahead
  const down = smooth(Float64Array.from(cz, (z, i) => clamp(Math.atan2(z - za[i], back) / RAD - o.lift, 13, 72)), g(.6));
  const alt = Float64Array.from(d, (_, i) => zDot[i]);
  const ahead = Math.hypot(back, height);
  const series = { x: cx, y: cy, z: cz, heading: h, pitch: down.map(v => 90 - v), dotX: x, dotY: y, d, alt };
  const of = (name, t) => spline(series[name], clamp(t / step, 0, n - 1));
  return {
    at, style, seconds, total, distance: d[n - 1] - d[0], back, ahead, speed: v, series, step,
    /** Camera and dot at t seconds. */
    pose: t => ({ x: of('x', t), y: of('y', t), z: of('z', t), heading: of('heading', t), pitch: of('pitch', t) }),
    dot: t => ({ x: of('dotX', t), y: of('dotY', t), alt: of('alt', t), d: of('d', t) }),
    /** Seconds <-> share of the distance. */
    progress: t => clamp((of('d', t) - d[0]) / (d[n - 1] - d[0] || 1), 0, 1),
    time(p) { const w = d[0] + clamp(p, 0, 1) * (d[n - 1] - d[0]); let a = 0, b = n - 1; while (b - a > 1) { const m = (a + b) >> 1; if (d[m] <= w) a = m; else b = m; } return p >= 1 ? seconds : (a + (d[b] > d[a] ? (w - d[a]) / (d[b] - d[a]) : 0)) * step; },
  };
}

// ------------------------------------------------------------ which tiles will be needed
/** MapLibre's own rule for the zoom of a tile by its distance (createCalculateTileZoomFunction(9.314, 3)), so we ask for the same ones. */
export function tileZoom(zoom, dist2d, dz, dist3d, fov) {
  const C = Math.log2, TOP = 89.25, levels = 9.314, ratio = 3;
  const integral = (p, a, b) => { let r = 0; const w = (b - a) / 10; for (let i = 0; i < 10; i++) r += w * Math.cos(a + (i + .5) / 10 * (b - a)) ** p; return r; };
  const s = 2 * ((levels - 1) / C(Math.cos((TOP - fov) * RAD) / Math.cos(TOP * RAD)) - 1);
  const c = Math.acos(clamp(dz / dist3d, -1, 1)), l = 2 * integral(s - 1, 0, fov * RAD / 2), u = Math.min(TOP * RAD, c + fov * RAD / 2), d = Math.min(u, c - fov * RAD / 2), f = integral(s - 1, d, u);
  return zoom + C(dist3d / Math.hypot(dist2d, dz) / Math.max(.5, Math.cos(fov * RAD / 2))) + s * C(Math.cos(Math.atan(dist2d / dz))) / 2 - C(Math.max(1, f / l / ratio)) / 2;
}
/** Tiles in view. view: {lon, lat, z, heading, pitch, centre distance, zoom, fov, aspect, low, high}; source: {tileSize, minzoom, maxzoom, round, bias, bounds} */
export function tilesInView(view, source) {
  const k = EARTH * Math.cos(view.lat * RAD), X = mercX(view.lon), Y = mercY(view.lat), H = view.heading * RAD, P = view.pitch * RAD;   // metres in one world
  const f = [Math.sin(P) * Math.sin(H), Math.sin(P) * Math.cos(H), -Math.cos(P)], r = [Math.cos(H), -Math.sin(H), 0], u = [Math.cos(P) * Math.sin(H), Math.cos(P) * Math.cos(H), Math.sin(P)];
  const ty = Math.tan(view.fov * RAD / 2), tx = ty * view.aspect, dz = Math.cos(P) * view.distance, out = [];
  const base = view.zoom + Math.log2(512 / source.tileSize) - (source.bias || 0), fit = source.round ? Math.round : Math.floor;
  const stack = [[0, 0, 0]];
  while (stack.length && out.length < 400) {
    const [z, tileX, tileY] = stack.pop(), w = 1 / 2 ** z, x0 = (tileX * w - X) * k, x1 = x0 + w * k, y1 = (Y - tileY * w) * k, y0 = y1 - w * k;
    let n = 0, l = 0, rr = 0, t = 0, b = 0;
    for (const cx of [x0, x1]) for (const cy of [y0, y1]) for (const h of [view.low - view.z, view.high - view.z]) {
      const a = cx * f[0] + cy * f[1] + h * f[2], s = cx * r[0] + cy * r[1], up = cx * u[0] + cy * u[1] + h * u[2];
      n += a < 1; l += s < -a * tx; rr += s > a * tx; t += up > a * ty; b += up < -a * ty;
    }
    if (n === 8 || l === 8 || rr === 8 || t === 8 || b === 8) continue;
    const near = Math.hypot(Math.max(x0, 0, -x1), Math.max(y0, 0, -y1));
    const level = Math.min(Math.max(0, fit(tileZoom(base, near, dz, view.distance, view.fov))), source.maxzoom);
    if (z >= level) { if (z >= (source.minzoom || 0)) out.push({ z, x: tileX, y: tileY, near }); continue; }
    for (let i = 0; i < 4; i++) stack.push([z + 1, tileX * 2 + (i & 1), tileY * 2 + (i >> 1)]);
  }
  const b = source.bounds, inside = t => !b || !(mercX(b[0]) * 2 ** t.z >= t.x + 1 || mercX(b[2]) * 2 ** t.z <= t.x || mercY(b[3]) * 2 ** t.z >= t.y + 1 || mercY(b[1]) * 2 ** t.z <= t.y);
  return out.filter(inside).sort((a, b) => a.near - b.near);
}

// ------------------------------------------------------------ heights, from the same tiles as the 3D ground
const HEIGHTS = new Map();   // url -> Promise<Float32Array | null>
async function heightTile(url, signal) {
  const res = await fetch(url, { signal });
  if (!res.ok) throw new Error(res.status);
  const img = await createImageBitmap(await res.blob(), { premultiplyAlpha: 'none', colorSpaceConversion: 'none' });
  const c = Object.assign(document.createElement('canvas'), { width: img.width, height: img.height }), g = c.getContext('2d', { willReadFrequently: true });
  g.drawImage(img, 0, 0);
  const p = g.getImageData(0, 0, c.width, c.height).data, out = new Float32Array(c.width * c.height);
  for (let i = 0; i < out.length; i++) out[i] = p[i * 4] * 256 + p[i * 4 + 1] + p[i * 4 + 2] / 256 - 32768;
  img.close?.();
  return Object.assign(out, { size: c.width });
}
async function loadGround(at, coords, margin, template, maxzoom, exaggeration, signal, onStep) {
  const corners = [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1], [.7, .7], [-.7, .7], [.7, -.7], [-.7, -.7]], dLat = margin / M, dLon = dLat / Math.cos(at.lat0 * RAD);
  let z = Math.min(14, maxzoom), keys;
  for (; z > 8; z--) {
    keys = new Set();
    for (const [lon, lat] of coords) for (const [i, j] of corners) keys.add(`${Math.floor(mercX(lon + i * dLon) * 2 ** z)}/${Math.floor(mercY(lat + j * dLat) * 2 ** z)}`);
    if (keys.size <= 30) break;
  }
  const tiles = new Map(); let done = 0;
  await Promise.all([...keys].map(async key => {
    const url = template.replace('{z}', z).replace('{x}', key.split('/')[0]).replace('{y}', key.split('/')[1]);
    if (!HEIGHTS.has(url)) { HEIGHTS.set(url, heightTile(url, signal).catch(() => { HEIGHTS.delete(url); return null; })); if (HEIGHTS.size > 90) HEIGHTS.delete(HEIGHTS.keys().next().value); }
    const t = await HEIGHTS.get(url);
    if (t) tiles.set(key, t);
    onStep(++done / keys.size);
  }));
  const N = 2 ** z; let low = Infinity;
  for (const t of tiles.values()) for (let i = 0; i < t.length; i += 37) low = Math.min(low, t[i]);
  const pixel = (px, py, size) => {
    const X = Math.floor(px / size), Y = Math.floor(py / size), t = tiles.get(`${X}/${Y}`);
    return t ? t[(py - Y * size) * size + px - X * size] : null;
  };
  return tiles.size ? (x, y) => {
    const [lon, lat] = at.from(x, y), size = 256, X = mercX(lon) * N * size - .5, Y = mercY(lat) * N * size - .5, i = Math.floor(X), j = Math.floor(Y), f = X - i, g = Y - j;
    const a = pixel(i, j, size) ?? low, b = pixel(i + 1, j, size) ?? a, c = pixel(i, j + 1, size) ?? a, d = pixel(i + 1, j + 1, size) ?? a;
    return mix(mix(a, b, f), mix(c, d, f), g) * exaggeration;
  } : null;
}

// ------------------------------------------------------------ the dot
/** Drawn in the map's own frame: never late, and no source changes. Its place is worked out in doubles, so it doesn't shake. */
function dotLayer(id, color) {
  const rgb = [1, 3, 5].map(i => parseInt(color.slice(i, i + 2), 16) / 255);
  let program, vao, place, size, tint;
  return {
    id, type: 'custom', renderingMode: '3d', at: null, ratio: 1,
    onAdd(_map, gl) {
      const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; };
      program = gl.createProgram();
      gl.attachShader(program, sh(gl.VERTEX_SHADER, '#version 300 es\nuniform vec4 p; uniform float s; void main() { gl_Position = p; gl_PointSize = s; }'));
      gl.attachShader(program, sh(gl.FRAGMENT_SHADER, `#version 300 es
        precision mediump float; uniform vec3 c; out vec4 o;
        void main() {
          float d = length(gl_PointCoord - .5) * 2., e = fwidth(d);
          float ring = 1. - smoothstep(.62 - e, .62 + e, d), fill = 1. - smoothstep(.43 - e, .43 + e, d), shade = .38 * (1. - smoothstep(.5, 1., d));
          o = vec4(mix(vec3(1.), c, fill) * ring, max(ring, shade));
        }`));
      gl.linkProgram(program);
      vao = gl.createVertexArray();
      [place, size, tint] = ['p', 's', 'c'].map(n => gl.getUniformLocation(program, n));
    },
    onRemove(_map, gl) { gl.deleteProgram(program); gl.deleteVertexArray(vao); },
    render(gl, args) {
      if (!this.at) return;
      const m = args.defaultProjectionData.mainMatrix, { lon, lat, z } = this.at, x = mercX(lon), y = mercY(lat), h = z / (EARTH * Math.cos(lat * RAD));
      const p = [0, 1, 2, 3].map(i => m[i] * x + m[4 + i] * y + m[8 + i] * h + m[12 + i]);
      if (p[3] <= 0) return;
      gl.useProgram(program); gl.bindVertexArray(vao);
      gl.uniform4f(place, p[0] / p[3], p[1] / p[3], 0, 1); gl.uniform1f(size, 34 * this.ratio); gl.uniform3fv(tint, rgb);
      gl.disable(gl.DEPTH_TEST); gl.disable(gl.STENCIL_TEST); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.drawArrays(gl.POINTS, 0, 1);
      gl.bindVertexArray(null);
    },
  };
}

// ------------------------------------------------------------ the player
const ICON = {
  play: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M8 5.5v13l10.5-6.5z" fill="currentColor"/></svg>',
  pause: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M7 5.5h3.4v13H7zM13.6 5.5H17v13h-3.4z" fill="currentColor"/></svg>',
  again: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M12 5a7 7 0 1 1-6.6 4.7M12 5H7.5M12 5l-3-3M12 5 9 8" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  close: '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
};
function buildPlayer(on) {
  if (!document.querySelector('link[data-flight]')) document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: new URL('flight.css', import.meta.url).href }));
  document.querySelector('link[href$="flight.css"]').dataset.flight = '';
  const el = document.createElement('div');
  el.className = 'flight'; el.setAttribute('role', 'group'); el.setAttribute('aria-label', 'Fly-through');
  el.innerHTML = `<button type="button" class="flight-play" aria-label="Pause">${ICON.pause}</button>
    <div class="flight-track"><svg preserveAspectRatio="none" viewBox="0 0 1000 100" aria-hidden="true"><path class="rest"/><path class="done"/></svg><i class="flight-head"></i>
      <input type="range" min="0" max="1000" step="1" value="0" aria-label="Place along the track"></div>
    <div class="flight-text"><b></b><span></span></div>
    <button type="button" class="flight-speed" aria-label="Speed">1×</button>
    <button type="button" class="flight-close" aria-label="Close the fly-through">${ICON.close}</button>
    <div class="flight-wait" role="status"><span>Getting the mountains ready…</span><i></i></div>`;
  const q = s => el.querySelector(s), range = q('input'), head = q('.flight-head'), done = q('.done'), bar = q('.flight-wait i'), b = q('.flight-text b'), span = q('.flight-text span');
  let last = -1;
  q('.flight-play').addEventListener('click', on.toggle); q('.flight-close').addEventListener('click', on.close); q('.flight-speed').addEventListener('click', on.speed);
  range.addEventListener('input', () => on.seek(range.value / 1000));
  return {
    el,
    state(s, ended) { el.dataset.state = s; const p = q('.flight-play'); p.innerHTML = s === 'paused' ? (ended ? ICON.again : ICON.play) : ICON.pause; p.setAttribute('aria-label', s === 'paused' ? (ended ? 'Fly again' : 'Play') : 'Pause'); },
    speed: v => { q('.flight-speed').textContent = `${v}×`; },
    wait: f => { bar.style.transform = `scaleX(${f.toFixed(3)})`; },
    profile(path) {
      const n = 160, e = Array.from({ length: n + 1 }, (_, i) => path.dot(path.time(i / n)).alt), lo = Math.min(...e), hi = Math.max(...e), w = Math.max(hi - lo, 30);
      const shape = `M0 100 ${e.map((v, i) => `L${(i / n * 1000).toFixed(1)} ${(92 - (v - lo) / w * 80).toFixed(1)}`).join(' ')} L1000 100Z`;
      el.querySelectorAll('path').forEach(p => p.closest('.flight-track') && p.setAttribute('d', shape));
    },
    tick(p, strong, small) {
      if (Math.abs(p - last) > .0012 || p === 0 || p === 1) { last = p; head.style.transform = `translateX(${(p * 100).toFixed(2)}cqw)`; done.style.clipPath = `inset(0 ${(100 - p * 100).toFixed(2)}% 0 0)`; if (document.activeElement !== range || !range.matches(':active')) range.value = Math.round(p * 1000); }
      if (b.textContent !== strong) b.textContent = strong;
      if (span.textContent !== small) span.textContent = small;
    },
  };
}

// ------------------------------------------------------------ flying
const DOT = 'flight-dot';
export function createFlight({ map, onState = () => {}, onTick = () => {}, color = () => '#22d36b', terrain = () => ({ source: 'dem', exaggeration: 1.3 }), phone = () => false, hide = () => undefined, adaptive = true, mount, unmount,
  fmt = { dist: m => `${(m / 1000).toFixed(1)} km`, elev: m => `${Math.round(m)} m` } }) {
  let now = null, player = null, state = 'stopped', rate = 1, ours = false;   // now = the flight
  const clock = () => document.timeline?.currentTime ?? performance.now();    // the time of this frame: the same for everyone in it
  const set = (s, info = {}) => { state = s; player?.state(s, now?.ended); onState(s, { line: now?.line, finished: false, ...info }); };

  // ---- camera. A pose is {x, y, z (camera, metres), heading, pitch}; a view is {x, y, z (the point looked at), distance, heading, pitch}.
  const lens = () => ({ fov: map.getVerticalFieldOfView(), height: map.getContainer().clientHeight || 1, width: map.getContainer().clientWidth || 1 });
  const focal = l => l.height / 2 / Math.tan(l.fov * RAD / 2);
  const distanceAt = (zoom, lat, l) => focal(l) * EARTH * Math.cos(lat * RAD) / (512 * 2 ** zoom);
  const zoomAt = (distance, lat, l) => Math.log2(focal(l) * EARTH * Math.cos(lat * RAD) / (512 * distance));
  const direction = v => { const p = v.pitch * RAD, h = v.heading * RAD; return [Math.sin(p) * Math.sin(h), Math.sin(p) * Math.cos(h), -Math.cos(p)]; };
  function viewOf(pose, f) {
    const [dx, dy, dz] = direction(pose); let D = f.distance;
    for (let i = 0; i < 2; i++) D = distanceAt(f.zoom, f.path.at.from(0, pose.y + dy * D)[1], f.lens);   // so that the zoom comes out exactly the same every frame
    return { x: pose.x + dx * D, y: pose.y + dy * D, z: pose.z + dz * D, distance: D, heading: pose.heading, pitch: pose.pitch };
  }
  function viewNow(f) {
    const c = map.getCenter(), [x, y] = f.path.at.to(c.lng, c.lat);
    return { x, y, z: map.getCenterElevation(), distance: distanceAt(map.getZoom(), c.lat, f.lens), heading: map.getBearing(), pitch: map.getPitch() };
  }
  const camera = (f, v, zoom = null) => { const [lon, lat] = f.path.at.from(v.x, v.y); return { center: new (map.getCenter().constructor)(lon, lat), elevation: v.z, zoom: zoom ?? zoomAt(v.distance, lat, f.lens), bearing: v.heading, pitch: clamp(v.pitch, 0, map.getMaxPitch()) }; };
  /** From view a to view b: move, zoom and turn together, the way a zoom feels even. */
  function between(a, b, e) {
    const k = Math.log(a.distance / b.distance), u = Math.abs(k) < .05 ? e : (1 - Math.exp(-k * e)) / (1 - Math.exp(-k));
    return { x: mix(a.x, b.x, u), y: mix(a.y, b.y, u), z: mix(a.z, b.z, u), distance: a.distance * Math.exp(-k * e), heading: a.heading + turn(a.heading, b.heading) * e, pitch: mix(a.pitch, b.pitch, e) };
  }

  // ---- one frame. The map asks for the camera while its one long easeTo runs.
  function advance(f) {
    const t = clock(), dt = f.last == null ? 0 : clamp((t - f.last) / 1000, 0, .1);
    if (f.frame === t && f.cam) return f.cam;
    f.frame = f.last = t;
    if (dt && f.moving) f.watch?.(dt);
    if (f.hold && f.ready && (!f.blend || f.blend.t > .72)) f.hold = false;
    const go = f.hold ? 0 : rate;
    f.rate += clamp(go - f.rate, -dt / .4, dt / .4);
    f.t = Math.min(f.path.seconds, f.t + dt * f.rate);
    const target = viewOf(f.path.pose(f.t), f);
    if (f.blend) {
      f.blend.t += dt / f.blend.seconds;
      const e = ease(f.blend.t);
      f.cam = camera(f, between(f.blend.from, target, e));
      if (f.blend.t >= 1) f.blend = null;
    } else f.cam = camera(f, target, f.zoom);
    moveDot(f, dt);
    if (f.t >= f.path.seconds) queueMicrotask(() => now === f && finish());
    return f.cam;
  }
  function moveDot(f, dt) {
    const p = f.path.dot(f.t), [lon, lat] = f.path.at.from(p.x, p.y), shown = map.queryTerrainElevation([lon, lat]);
    // the ground as drawn gets sharper while tiles load: follow it softly
    if (shown != null) f.lift = f.lift == null ? shown - p.alt : f.lift + (shown - p.alt - f.lift) * Math.min(1, dt * 6);
    f.dot.at = { lon, lat, z: p.alt + (f.lift || 0) + 1 };
    if (f.frame - (f.told ?? -1e9) < 66 && f.t < f.path.seconds) return;
    f.told = f.frame; f.place = [lon, lat]; f.progress = f.path.progress(f.t);
    const ele = p.alt / f.exaggeration;
    player.tick(f.progress, fmt.dist(p.d - f.path.dot(0).d), fmt.elev(ele));
    onTick(f.place, f.progress, { d: p.d, ele, seconds: f.t });
  }
  /** Let go of the map or take hold of it. */
  function drive(f) {
    f.last = null; f.moving = true;
    f.lens = lens();
    map.setCenterClampedToGround(false);
    map.setTransformCameraUpdate(() => (now === f && f.moving ? advance(f) : {}));
    ours = true; map.easeTo({ center: map.getCenter(), duration: 3.6e6, easing: t => t, essential: true, freezeElevation: true }); ours = false;
  }
  function release(f) {
    if (!f.moving) return;
    f.moving = false;
    ours = true; map.stop(); ours = false;
    map.setTransformCameraUpdate(null);
    settle(f);
  }
  /** The point we looked at may be in the air. Put it on the ground along the same line of sight, so that the picture stays and dragging works. */
  function settle(f) {
    const v = viewNow(f), [dx, dy, dz] = direction(v), eye = { x: v.x - dx * v.distance, y: v.y - dy * v.distance, z: v.z - dz * v.distance };
    const high = s => eye.z + dz * s - f.ground(eye.x + dx * s, eye.y + dy * s);
    let a = 0, b = v.distance * .05;
    while (high(b) > 0 && b < v.distance * 8) { a = b; b *= 1.08; }
    if (high(b) <= 0) {
      for (let i = 0; i < 20; i++) { const m = (a + b) / 2; if (high(m) > 0) a = m; else b = m; }
      ours = true; map.jumpTo(camera(f, { ...v, x: eye.x + dx * b, y: eye.y + dy * b, z: eye.z + dz * b, distance: b })); ours = false;
    }
    map.setCenterClampedToGround(true);
  }

  // ---- what is shown meanwhile
  const picture = l => l.type === 'raster' && ['base', 'beyond'].includes(l.source);
  function usually(l) {   // true = hide
    if (l.id === DOT || l.type === 'background' || picture(l) || l.id.startsWith('sel-')) return false;
    if (['symbol', 'circle', 'heatmap', 'raster', 'color-relief', 'fill-extrusion'].includes(l.type)) return true;
    if (/^(c-|tracks|n-border)|-hit$|-shadow$/.test(l.id)) return true;
    return l.source === 'osm' && !!map.getLayer('base');   // roads and trails over a photo: the photo already shows them
  }
  function strip(f) {
    const p = terrain() || {}; let on = map.getTerrain();
    f.exaggeration = p.exaggeration ?? on?.exaggeration ?? 1.3;
    if (!on || Math.abs(on.exaggeration - f.exaggeration) > .01) { map.setTerrain({ source: p.source || 'dem', exaggeration: f.exaggeration }); on = map.getTerrain(); }
    f.dem = on.source;
    f.hidden = [];
    for (const l of map.getStyle().layers) {
      if (l.layout?.visibility === 'none' || !(hide(l) ?? usually(l))) continue;
      map.setLayoutProperty(l.id, 'visibility', 'none'); f.hidden.push(l.id);
    }
    f.fades = [];
    for (const l of map.getStyle().layers) if (picture(l)) { f.fades.push([l.id, map.getPaintProperty(l.id, 'raster-fade-duration')]); map.setPaintProperty(l.id, 'raster-fade-duration', 0); }
    // 512 px pictures drawn at 256: in motion one level less looks the same and is a quarter of the work
    f.sources = [];
    for (const id of new Set([...f.fades.map(x => map.getLayer(x[0]).source), f.dem])) {
      const s = map.getSource(id); if (!s?.tiles?.length) continue;
      const bias = id !== f.dem && /\/api\/winter\//.test(s.tiles[0]) ? 1 : 0;
      f.sources.push({ id, tiles: s.tiles, tileSize: id === f.dem ? 512 : s.tileSize, real: s.tileSize, minzoom: s.minzoom, maxzoom: s.maxzoom, bounds: s.tileBounds?.bounds ? [s.tileBounds.bounds.getWest(), s.tileBounds.bounds.getSouth(), s.tileBounds.bounds.getEast(), s.tileBounds.bounds.getNorth()] : null, round: id !== f.dem, bias, terrain: id === f.dem, before: s.calculateTileZoom });
      if (bias) s.calculateTileZoom = (zoom, ...a) => tileZoom(zoom, ...a) - bias;
      const tm = map.style?.tileManagers?.[id];   // not public: a longer memory for tiles, where there is room
      if (tm && !phone() && '_maxTileCacheZoomLevels' in tm) tm._maxTileCacheZoomLevels = 12;
    }
    document.documentElement.classList.add('flying');
    const dpr = window.devicePixelRatio || 1;
    f.ratio = Math.min(dpr, 2);
    if (f.ratio !== dpr) { map.setPixelRatio(f.ratio); map.redraw(); }
    f.dot = dotLayer(DOT, color(f.line.category)); f.dot.ratio = f.ratio;
    map.addLayer(f.dot);
    if (adaptive) f.watch = watcher(f, f.ratio);
  }
  function restore(f, styleGone) {
    document.documentElement.classList.remove('flying');
    if (!f.hidden) return;
    if (f.ratio !== (window.devicePixelRatio || 1)) { map.setPixelRatio(undefined); }
    if (styleGone) return;
    if (map.getLayer(DOT)) map.removeLayer(DOT);
    for (const id of f.hidden) if (map.getLayer(id) && map.getLayoutProperty(id, 'visibility') === 'none') map.setLayoutProperty(id, 'visibility', 'visible');
    for (const [id, v] of f.fades) if (map.getLayer(id)) map.setPaintProperty(id, 'raster-fade-duration', v);
    for (const s of f.sources) {
      const src = map.getSource(s.id), tm = map.style?.tileManagers?.[s.id];
      if (src && s.bias) src.calculateTileZoom = s.before;
      if (tm && '_maxTileCacheZoomLevels' in tm) tm._maxTileCacheZoomLevels = map._maxTileCacheZoomLevels ?? 5;
    }
  }
  /** Slow frames: fewer pixels. If that doesn't help (a phone saving power runs at 30 on purpose), take them back and leave it. */
  function watcher(f, top) {
    const floor = Math.max(.7, top * .45); let frames = [], first = null, tries = 0, off = false, good = 0, raised = false;
    const go = r => { f.ratio = f.dot.ratio = r; frames = []; queueMicrotask(() => { if (now === f) { map.setPixelRatio(r); map.redraw(); } }); };
    return dt => {
      if (off || f.blend) return;
      frames.push(dt); if (frames.length < 50) return;
      const ms = frames.sort((a, b) => a - b).slice(5, 45).reduce((s, v) => s + v, 0) / 40 * 1000; frames = [];
      first ??= ms;
      if (ms > 21) {
        good = 0;
        if (tries >= 2 && ms > first * .9) { off = true; return go(top); }
        if (f.ratio > floor + .01) { tries++; go(Math.max(floor, f.ratio * .78)); }
      } else if (ms < 17.5 && f.ratio < top && !raised && ++good >= 6) { raised = true; go(Math.min(top, f.ratio / .78)); }
    };
  }

  // ---- tiles ahead of time
  function route(f) {
    const { path, lens: l } = f, seen = new Set(), out = [], aspect = l.width / l.height;
    const steps = clamp(Math.ceil(path.total / (path.ahead * .45)), 6, 60);
    for (let i = 0; i <= steps; i++) {
      const pose = path.pose(i / steps * path.seconds), [lon, lat] = path.at.from(pose.x, pose.y), v = viewOf(pose, f), below = f.ground(v.x, v.y);
      const view = { lon, lat, z: pose.z, heading: pose.heading, pitch: pose.pitch, distance: v.distance, zoom: f.zoom, fov: l.fov, aspect, low: below - 250, high: below + 350 };
      for (const s of f.sources) for (const t of tilesInView(view, s)) {
        const z = s.terrain ? Math.max(0, t.z - 1) : t.z, d = t.z - z, key = `${s.id}/${z}/${t.x >> d}/${t.y >> d}`;
        if (!seen.has(key)) { seen.add(key); out.push({ at: i / steps, url: s.tiles[(t.x + t.y) % s.tiles.length].replace('{z}', z).replace('{x}', t.x >> d).replace('{y}', t.y >> d) }); }
      }
    }
    return out.slice(0, phone() ? 450 : 900);
  }
  /** Into the browser's cache. Six at a time from one place; calls step(share of the first part that is here). */
  function fetchAhead(f, list, step) {
    const hosts = new Map(), first = list.filter(t => t.at <= .34).length || 1; let got = 0;
    f.ahead = { total: list.length, done: 0 }; f.wanted = list;
    for (const t of list) { const h = new URL(t.url, location.href).host; hosts.set(h, [...(hosts.get(h) || []), t]); }
    for (const queue of hosts.values()) for (let i = 0; i < 6; i++) (async () => {
      for (let t; (t = queue.shift()) && !f.abort.signal.aborted;) {
        try { await (await fetch(t.url, { signal: f.abort.signal, priority: t.at <= .34 ? 'auto' : 'low', headers: { accept: 'image/webp,*/*' } })).arrayBuffer(); } catch { /* the map asks again by itself */ }
        f.ahead.done++;
        if (t.at <= .34) step(++got / first);
      }
    })();
  }

  // ---- controls
  async function play(line) {
    stop();
    const coords = line.coords || line.track.lon.map((x, i) => [x, line.track.lat[i]]), given = line.coords ? null : line.track.d;
    const usable = coords.filter(c => Number.isFinite(c?.[0]) && Number.isFinite(c?.[1]));
    if (usable.length < 2) return false;
    const f = now = { line, abort: new AbortController(), t: 0, rate: 0, hold: true, ready: false, progress: 0, lens: lens(), frame: -1 };
    rate = 1;
    player ??= buildPlayer({ toggle, close: () => stop(), seek, speed: () => speed(rate === 1 ? 2 : 1) });
    player.speed(1); player.wait(0);
    if (mount) mount(player.el); else { player.el.classList.add('flight-fixed'); document.body.append(player.el); }
    set('preparing');
    try {
      strip(f);
      const at = frame(usable), dem = map.getSource(f.dem), len = lengths(...[0, 1].map(k => Float64Array.from(usable, c => at.to(c[0], c[1])[k]))).at(-1);
      const thin = usable.filter((_, i) => i % Math.ceil(usable.length / 1500) === 0 || i === usable.length - 1);
      const late = new Promise(r => setTimeout(r, 12000));   // the heights are needed to keep the camera out of the hills: wait for them unless they don't come
      const flat = { g: null };
      await Promise.race([loadGround(at, thin, len < 8000 ? 1000 : 2200, dem.tiles[0], dem.maxzoom, f.exaggeration, f.abort.signal, p => now === f && player.wait(p * .4)).then(g => { flat.g = g; }), late]);
      if (now !== f) return false;
      f.ground = flat.g || ((x, y) => map.queryTerrainElevation(at.from(x, y)) ?? 0);
      const [a, b] = [usable[0], usable.at(-1)].map(c => f.ground(...at.to(...c)) / f.exaggeration);
      const style = line.style || (len < 8000 && a - b > len * .08 ? 'ski' : 'tour');
      f.path = buildPath(coords, { ground: f.ground, style, aspect: f.lens.width / f.lens.height, fov: f.lens.fov, d: given });
      if (!f.path) { stop(); return false; }
      f.zoom = Math.min(zoomAt(f.path.ahead, f.path.at.lat0, f.lens), map.getMaxZoom()); f.distance = f.path.ahead;
      player.profile(f.path);
      const go = () => { if (now === f && !f.ready) { f.ready = true; if (state === 'preparing') set('flying'); } };
      const list = route(f), start = performance.now();
      setTimeout(go, 3400);
      fetchAhead(f, list, p => { if (now === f && !f.ready) { player.wait(.4 + p * .6); if (p >= .9) setTimeout(go, Math.max(0, 500 - (performance.now() - start))); } });
      f.blend = { from: viewNow(f), t: 0, seconds: 2.4 };
      drive(f);
      return true;
    } catch (e) { console.error('fly-through', e); if (now === f) stop(); return false; }
  }
  function pause() {
    const f = now; if (!f?.path || !f.moving) return;
    release(f); f.ready = true; f.rate = 0; f.hold = false; f.blend = null; set('paused');
  }
  function resume() {
    const f = now; if (!f?.path || f.moving) return;
    if (f.t >= f.path.seconds) { f.t = 0; f.ended = false; }
    f.rate = 0; f.hold = true; f.ready = true; f.lens = lens();
    const from = viewNow(f), to = viewOf(f.path.pose(f.t), f), far = Math.hypot(from.x - to.x, from.y - to.y, from.z - to.z) / f.distance + Math.abs(turn(from.heading, to.heading)) / 90 + Math.abs(Math.log2(from.distance / to.distance));
    f.blend = { from, t: 0, seconds: clamp(.5 + far * .5, .5, 2.4) };
    set('flying'); drive(f);
  }
  const toggle = () => (state === 'preparing' && now?.path ? (now.ready = true, set('flying')) : now?.moving ? pause() : resume());
  function seek(p) {
    const f = now; if (!f?.path) return;
    f.t = f.path.time(p); f.ended = false; f.told = null; f.ready = true; f.hold = false; f.blend = null;
    if (state === 'preparing') set('flying');
    f.frame = performance.now();
    if (!f.moving) {   // paused: show the place, stay paused
      f.lens = lens(); map.setCenterClampedToGround(false);
      const v = viewOf(f.path.pose(f.t), f);
      ours = true; map.jumpTo(camera(f, v, f.zoom)); ours = false; settle(f);
      moveDot(f, 1); map.triggerRepaint();
    }
  }
  function speed(v) { if (v) { rate = v; player?.speed(v); } return rate; }
  function finish() { const f = now; f.ended = true; release(f); f.progress = 1; set('paused', { finished: true }); }
  function stop(info = {}, styleGone = false) {
    const f = now; if (!f) return;
    f.abort.abort();
    if (f.path && !styleGone) release(f); else { f.moving = false; map.setTransformCameraUpdate(null); map.setCenterClampedToGround(true); }
    restore(f, styleGone);
    now = null; f.ground = f.path = null;
    if (unmount) unmount(player.el); else player.el.remove();
    state = 'stopped'; onState('stopped', { line: f.line, finished: !!f.ended, ...info });
  }

  // ---- the map under your fingers: touching it pauses
  let swallow = false;
  const box = map.getContainer(), inMap = e => map.getCanvasContainer().contains(e.target);
  const touch = e => { swallow = false; if (now?.moving && now.path && inMap(e)) { swallow = e.type !== 'wheel'; pause(); } };
  const click = e => { if (swallow && inMap(e)) { swallow = false; e.stopPropagation(); } };   // that tap was for us, not for what is under it
  const key = e => {
    if (!now || e.metaKey || e.ctrlKey || e.altKey || document.querySelector('dialog[open]')) return;
    const t = e.target, mine = player.el.contains(t);
    if (!mine && t.closest?.('input, textarea, select, [contenteditable]')) return;
    if (e.key === 'Escape') stop();
    else if (e.key === ' ' && !(mine && t.tagName === 'BUTTON')) toggle();
    else if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && !mine && now.path) seek(now.progress + (e.key === 'ArrowLeft' ? -.04 : .04));
    else return;
    e.preventDefault(); e.stopPropagation();
  };
  const interrupted = () => { const f = now; if (f?.moving && !ours && !map.isMoving()) { f.moving = false; map.setTransformCameraUpdate(null); settle(f); f.rate = 0; f.blend = null; f.hold = false; set('paused'); } };   // someone else moved the map
  const restyled = () => now && stop({}, true);
  const resized = () => { if (now?.path) now.lens = lens(); };
  const hidden = () => { if (document.hidden) pause(); };
  box.addEventListener('pointerdown', touch, true); box.addEventListener('wheel', touch, { capture: true, passive: true }); box.addEventListener('click', click, true);
  window.addEventListener('keydown', key, true); document.addEventListener('visibilitychange', hidden);
  map.on('moveend', interrupted); map.on('style.load', restyled); map.on('resize', resized);
  return {
    play, pause, resume, toggle, seek, speed, stop: () => stop(),
    destroy() { stop(); box.removeEventListener('pointerdown', touch, true); box.removeEventListener('wheel', touch, true); box.removeEventListener('click', click, true); window.removeEventListener('keydown', key, true); document.removeEventListener('visibilitychange', hidden); map.off('moveend', interrupted); map.off('style.load', restyled); map.off('resize', resized); },
    get state() { return state; }, get active() { return !!now; }, get progress() { return now?.progress ?? 0; },
    get debug() { return now; },
  };
}
