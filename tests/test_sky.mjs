// docker run --rm -v $PWD:/w:ro node:22-alpine node /w/tests/test_sky.mjs   (the static file is copied as .mjs first)
// Expected values from ephem 4.2 (an established astronomy library) for the summit of Mount Mansfield.
import assert from 'node:assert';
import fs from 'node:fs';
fs.copyFileSync('/w/static/features/_sky_math.js', '/tmp/sky.mjs');
const S = await import('/tmp/sky.mjs');
const LAT = 44.5439, LON = -72.8143;
const minutes = (a, b) => Math.abs(a - new Date(b)) / 60000;

const day = S.dayAt(LAT, LON, new Date('2026-12-17T05:00:00Z'), new Date('2026-12-18T05:00:00Z'));
const at = n => day.find(e => e.name === n).t;
assert(minutes(at('Sunrise'), '2026-12-17T12:22:23Z') < 1, `sunrise ${at('Sunrise').toISOString()}`);
assert(minutes(at('Sunset'), '2026-12-17T21:12:26Z') < 1, `sunset ${at('Sunset').toISOString()}`);
assert(minutes(at('Civil dusk'), '2026-12-17T21:45:54Z') < 1);
assert(minutes(at('Moonrise'), '2026-12-17T16:52:22Z') < 6, `moonrise ${at('Moonrise').toISOString()}`);
assert.deepStrictEqual(day.map(e => e.t), [...day.map(e => e.t)].sort((a, b) => a - b), 'events in time order');

const t = new Date('2026-12-17T20:30:00Z'), sun = S.sun(t, LAT, LON), moon = S.moon(t, LAT, LON);
assert(Math.abs(sun.alt - 5.38) < .2 && Math.abs(sun.az - 229.53) < .3, JSON.stringify(sun));
assert(Math.abs(moon.alt - 35.71) < 1.5 && Math.abs(moon.az - 126.5) < 1.5, JSON.stringify(moon));

const full = S.phase(new Date('2026-12-24T05:00:00Z')), q = S.phase(new Date('2026-12-17T20:30:00Z'));
assert(full.lit > .99 && full.name === 'Full moon', JSON.stringify(full));
assert(Math.abs(q.lit - .565) < .02 && q.waxing, JSON.stringify(q));

const [lon, lat] = S.destination(LON, LAT, 90, 10000);   // 10 km due east stays on the same latitude, near enough
assert(Math.abs(lat - LAT) < .001 && lon > LON + .12 && lon < LON + .13, `${lon} ${lat}`);
console.log('sky ok');
