// node tests/test_flight.mjs   (docker run --rm -v "$PWD":/w -w /w node:22-alpine node tests/test_flight.mjs)
// The camera path of the 3D fly-through on made-up noisy tracks over made-up hills: is it smooth, does it stay above the ground and in sight of the dot?
import assert from 'node:assert/strict';
import { buildPath, smooth, tilesInView, tileZoom, frame } from '../static/flight.js';

let seed = 7; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647), gauss = () => Math.sqrt(-2 * Math.log(rnd())) * Math.cos(2 * Math.PI * rnd());
const LON = -72, LAT = 44, KX = 111195 * Math.cos(LAT * Math.PI / 180), KY = 111195;
const bumps = Array.from({ length: 60 }, () => [(rnd() - .5) * 9000, (rnd() - .5) * 9000, 40 + rnd() * 160, (rnd() - .5) * 70]);
const hills = slope => (x, y) => { let z = 800 + slope * y + 12 * Math.sin(x / 45) * Math.cos(y / 38); for (const [a, b, r, h] of bumps) z += h * Math.exp(-((x - a) ** 2 + (y - b) ** 2) / (2 * r * r)); return z; };
/** A recording: points 3 to 110 m apart, 4 m of noise, a stop on the way. */
function record(fn, length) {
  const out = []; let s = 0;
  while (s < length) { const [x, y] = fn(s); out.push([LON + (x + gauss() * 4) / KX, LAT + (y + gauss() * 4) / KY]); s += rnd() < .12 ? 40 + rnd() * 70 : 3 + rnd() * 14; if (Math.abs(s - length / 2) < 10) for (let i = 0; i < 25; i++) out.push([LON + (x + gauss() * 4) / KX, LAT + (y + gauss() * 4) / KY]); }
  return out;
}
const tracks = {
  'ski line': { slope: .34, style: 'ski', coords: record(s => [70 * Math.sin(s / 120), 900 - s], 1900) },
  'long tour': { slope: .05, style: 'tour', coords: record(s => [2600 * Math.sin(s / 2200) + 60 * Math.sin(s / 90), 2300 * Math.sin(s / 3100)], 14000) },
  'out and back with switchbacks': { slope: .25, style: 'tour', coords: record(s => { const u = s < 3000 ? s : 6000 - s; return [140 * Math.asin(Math.sin(u / 90)), u * .6 - 900]; }, 6000) },
};

const RAD = Math.PI / 180, turn = (a, b) => ((b - a + 540) % 360 + 360) % 360 - 180;
/** What app.js did before: nearest points, straight lines, a heading that chases, 60 frames a second, the centre stuck to the bumps. */
function before(coords, ground, line) {
  const at = frame(coords), p = coords.map(c => at.to(...c)), d = [0];
  for (let i = 1; i < p.length; i++) d.push(d[i - 1] + Math.hypot(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1]));
  const total = d.at(-1), seconds = line ? Math.min(40, Math.max(12, total / 70)) : Math.min(45, Math.max(14, total / 600)), D = line ? 1530 : 3060, pitch = (line ? 70 : 66) * RAD, out = [];
  const way = (a, b) => Math.atan2(b[0] - a[0], b[1] - a[1]) / RAD;
  let i = 0, h = way(p[0], p[Math.min(p.length - 1, 15)]);
  for (let t = 0; t <= seconds; t += 1 / 60) {
    const s = t / seconds * total; while (i < p.length - 2 && d[i + 1] < s) i++;
    const f = d[i + 1] > d[i] ? (s - d[i]) / (d[i + 1] - d[i]) : 0, q = [p[i][0] + (p[i + 1][0] - p[i][0]) * f, p[i][1] + (p[i + 1][1] - p[i][1]) * f];
    let j = i; while (j < p.length - 1 && d[j] - d[i] < (line ? 160 : 250)) j++;
    h += turn(h, way(q, p[j])) * .04;
    const back = D * Math.sin(pitch);
    out.push({ x: q[0] - back * Math.sin(h * RAD), y: q[1] - back * Math.cos(h * RAD), z: ground(...q) + D * Math.cos(pitch), heading: h, pitch: 90 - pitch / RAD });
  }
  return out;
}
const now = path => Array.from({ length: Math.floor(path.seconds * 60) }, (_, i) => path.pose(i / 60));
const rms = a => Math.sqrt(a.reduce((s, v) => s + v * v, 0) / a.length), p99 = a => a.map(Math.abs).sort((x, y) => x - y)[Math.floor(a.length * .99)];
const diff = (a, k) => { for (; k; k--) a = a.slice(1).map((v, i) => (v - a[i]) * 60); return a; };
function shake(poses) {
  const mid = poses.slice(150, -150), jerk = ['x', 'y', 'z'].map(k => diff(mid.map(p => p[k]), 3)), bob = diff(mid.map(p => p.z), 2);
  return { jerk: rms(jerk[0].map((v, i) => Math.hypot(v, jerk[1][i], jerk[2][i]))), bob: rms(bob), turn: p99(diff(mid.map(p => p.heading), 1)), twist: rms(diff(mid.map(p => p.heading), 2)), nod: rms(diff(mid.map(p => p.pitch), 2)) };
}

for (const [name, t] of Object.entries(tracks)) {
  const ground = hills(t.slope), path = buildPath(t.coords, { ground, style: t.style }), o = shake(before(t.coords, ground, t.style === 'ski')), n = shake(now(path));
  console.log(`${name}: ${(path.total / 1000).toFixed(1)} km in ${path.seconds.toFixed(0)} s`);
  for (const [k, label] of Object.entries({ jerk: 'camera jerk, m/s³ rms', bob: 'up and down, m/s² rms', turn: 'turning, °/s p99', twist: 'turning, °/s² rms', nod: 'nodding, °/s² rms' })) console.log(`  ${label.padEnd(26)} ${o[k].toFixed(1).padStart(9)} -> ${n[k].toFixed(2)}`);
  assert(n.jerk < o.jerk / 20, 'much less jerk'); assert(n.bob < o.bob / 8); assert(n.turn <= 21); assert(n.twist < 25);

  const v = []; let low = Infinity, blocked = 0, out = 0, count = 0;
  for (let s = 0; s < path.seconds; s += .1) {
    const c = path.pose(s), q = path.dot(s), a = path.dot(Math.min(path.seconds, s + .1));
    if (s > 3 && s < path.seconds - 3) v.push(Math.hypot(a.x - q.x, a.y - q.y) / .1);
    low = Math.min(low, c.z - ground(c.x, c.y)); count++;
    for (let f = .1; f < 1; f += .05) if (q.alt + 4 + (c.z - q.alt - 4) * f < ground(q.x + (c.x - q.x) * f, q.y + (c.y - q.y) * f)) { blocked++; break; }
    // in the picture? 3:2 window, 36.87 degrees high
    const along = (q.x - c.x) * Math.sin(c.heading * RAD) + (q.y - c.y) * Math.cos(c.heading * RAD), side = (q.x - c.x) * Math.cos(c.heading * RAD) - (q.y - c.y) * Math.sin(c.heading * RAD);
    const under = Math.atan2(c.z - q.alt, along) / RAD - (90 - c.pitch);
    if (along < 0 || Math.abs(under) > 18 || Math.abs(Math.atan2(side, along)) / RAD > 25) out++;
  }
  console.log(`  steady speed: ${path.speed.toFixed(0)} m/s ± ${(rms(v.map(x => x / path.speed - 1)) * 100).toFixed(1)} %, lowest ${low.toFixed(0)} m above ground, dot hidden ${(blocked / count * 100).toFixed(1)} %, out of the picture ${(out / count * 100).toFixed(1)} %`);
  assert(rms(v.map(x => x / path.speed - 1)) < .08); assert(low > 40); assert(blocked / count < .03); assert.equal(out, 0);
  for (const p of [0, .25, .5, .9, 1]) assert(Math.abs(path.progress(path.time(p)) - p) < .01, 'seek');
}
// a phone: the dot stays in a narrow picture
{
  const t = tracks['out and back with switchbacks'], path = buildPath(t.coords, { ground: hills(t.slope), style: 'tour', aspect: 390 / 844 }); let out = 0, n = 0;
  for (let s = 0; s < path.seconds; s += .1, n++) { const c = path.pose(s), q = path.dot(s), h = c.heading * RAD, along = (q.x - c.x) * Math.sin(h) + (q.y - c.y) * Math.cos(h), side = (q.x - c.x) * Math.cos(h) - (q.y - c.y) * Math.sin(h); if (Math.abs(side / along) > Math.tan(18.43 * RAD) * 390 / 844) out++; }
  console.log(`phone: dot out of the picture ${(out / n * 100).toFixed(1)} %`); assert(out / n < .02);
}
assert.equal(buildPath([[LON, LAT]]), null); assert.equal(buildPath([[LON, LAT], [LON, LAT]]), null);
assert(buildPath([[LON, LAT], [LON + .003, LAT], [NaN, LAT], [LON + .006, LAT + .002]]), 'three points and a hole');
const flat = smooth(Array.from({ length: 50 }, (_, i) => i * 2), 4); assert(Math.abs(flat[0]) < 1e-9 && Math.abs(flat[25] - 50) < 1e-9 && Math.abs(flat[49] - 98) < 1e-9);
assert(Math.abs(tileZoom(15, 800, 600, 1000, 36.87) - 15) < 1.2);
const view = { lon: LON, lat: LAT, z: 1500, heading: 200, pitch: 60, distance: 1100, zoom: 15, fov: 36.87, aspect: 1.6, low: 500, high: 900 };
const tiles = tilesInView(view, { tileSize: 256, maxzoom: 19, round: true });
assert(tiles.length > 10 && tiles.length < 200); assert(tiles.every(t => Number.isInteger(t.x) && t.z <= 17));
const fewer = tilesInView(view, { tileSize: 256, maxzoom: 19, round: true, bias: 1 }); assert(fewer.length < tiles.length);
console.log(`tiles in one picture: ${tiles.length}, one level coarser ${fewer.length}\nall good`);
