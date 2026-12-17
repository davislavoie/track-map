// docker run --rm -v $PWD:/w:ro node:22-alpine node /w/tests/test_orbit.mjs   (the static file is copied as .mjs first)
// turn() moves the camera around the point under the mouse during a right-drag. Vectors are (east, north, up) from that point.
import assert from 'node:assert';
import fs from 'node:fs';
fs.copyFileSync('/w/static/orbit.js', '/tmp/orbit.mjs');
const { turn } = await import('/tmp/orbit.mjs');
const near = (a, b, msg) => a.forEach((x, i) => assert(Math.abs(x - b[i]) < 1e-9, `${msg}: ${a} vs ${b}`));
const len = v => Math.hypot(...v);

const cam = [0.3, -1, 0.8];                                   // south of the pivot and above it
near(turn(turn(cam, 10, 10, 0), -10, 0, 0), cam, 'turning right then left comes back');
near(turn(turn(cam, 0, 0, 7), 0, 0, -7), cam, 'tilting down then up comes back');
assert(Math.abs(len(turn(cam, 33, 33, 12)) - len(cam)) < 1e-9, 'the camera stays the same distance from the pivot');
near(turn([1, 0, 0], 90, 90, 0), [0, -1, 0], 'a +90 turn moves the camera clockwise seen from above: east to south');
const lower = turn([0, -1, 1], 0, 0, 10);                     // looking north; more pitch = closer to the horizon
assert(lower[2] < 1 && lower[1] < -1, `tilting toward the horizon lowers the camera: ${lower}`);
console.log('orbit ok');
