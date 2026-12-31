// docker run --rm -e TZ=America/New_York -v $PWD:/w:ro node:22-alpine node /w/tests/test_snow_text.mjs
import assert from 'node:assert';
import fs from 'node:fs';
fs.copyFileSync('/w/static/features/_snow_text.js', '/tmp/snow_text.mjs');
const T = await import('/tmp/snow_text.mjs');
const day = (date, o = {}) => ({ date, snow_cm: 0, rain_mm: 0, tmin: -8, tmax: -3, gust_max: 8, forecast: true, partial: false, ...o });
const mtn = (name, obs72, fc72, days, extra = {}) => ({ name, obs: { 24: obs72 / 3, 72: obs72 }, forecast: { NBM: { 72: fc72 }, NWS: { 72: fc72 } }, summit: { days, analysis: { crusts: [] } }, ...extra });
const now = new Date('2026-12-31T08:00:00-05:00');

let w = T.writeUp({ mountains: [mtn('Jay Peak', 30, 0, [day('2026-12-31')]), mtn('Mount Mansfield', 50, 0, [day('2026-12-31')])] }, 'imperial', now);
assert.equal(w.head, 'Fresh snow up high');
assert.match(w.lines[0], /12 in to 20 in on the summits, most on Mount Mansfield/);
assert.match(w.lines[1], /Little or no new snow/);
assert.match(w.lines[2], /Staying below freezing/);

w = T.writeUp({ mountains: [mtn('Jay Peak', 0, 30, [day('2027-01-01', { snow_cm: 25 }), day('2027-01-02', { rain_mm: 6, tmax: 3 })])] }, 'imperial', now);
assert.equal(w.head, 'More snow on the way');
assert.match(w.lines[1], /about 12 in, most on Jay Peak, mainly tomorrow/);   // one summit: not "12 in to 12 in"
assert.match(w.lines[2], /Rain up to the summits Saturday/);

w = T.writeUp({ mountains: [mtn('Mount Washington', 0, 0, [day('2027-01-01', { gust_max: 40 })]), mtn('Jay Peak', 0, 0, [day('2027-01-01')])] }, 'imperial', now);
assert(!w.lines.some(l => /Strong wind/.test(l)), 'Mount Washington alone does not make it windy');
assert.equal(T.writeUp({ mountains: [] }, 'imperial', now), null);
console.log('snow text ok');
