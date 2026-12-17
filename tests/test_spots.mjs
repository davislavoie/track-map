// docker run --rm -v $PWD:/w:ro node:22-alpine node /w/tests/test_spots.mjs   (the static files are copied as .mjs first)
import assert from 'node:assert';
import fs from 'node:fs';
fs.copyFileSync('/w/static/features/_spots_text.js', '/tmp/t.mjs');
const T = await import('/tmp/t.mjs');
const h = { elev: m => `${m} m`, dist: m => `${m} m`, snow: c => `${c} cm` };
const s = { forest: { 1: .9, 5: 0 }, open: .85, open_lo: .7, src: 1, height: 15, top: 900, steep30: 0, slope: [1, 2, 30], access: { 1: 1 }, land: [], parking: [{ lat: 1, lon: 2, distance_m: 5 }],
  line: Array.from({ length: 50 }, (_, i) => [i, -i]), trail_top: null, parts: { sx: 12 }, snow: { wind: { strength: 'strong', from: 'W' }, fresh_cm: 12, crust: 'rain crust', fc48_cm: 20 } };
for (const steep30 of [0, .05, .4]) for (const top of [900, 1700]) for (const height of [0, 15]) {
  const t = T.avalancheText({ ...s, steep30, top, height });
  assert(!/\bsafe/i.test(t.text), t.text); assert(steep30 < .15 || t.level === 2);
}
assert.equal(T.avalancheText({ ...s, top: 1500, max_near: 40 }).level, 2);
assert.match(T.coverText(10, 0, h), /not skiable/); assert.match(T.coverText(null, 0, h), /unknown/); assert.match(T.coverText(35, 1, h), /smooth/);
assert.match(T.windText(s), /sheltered.*slabs/); assert.equal(T.windText({ ...s, snow: { wind: null } }), null);
assert.match(T.freshText(s, false, h), /12 cm of new snow since the last thaw, by the weather model, on top of a rain crust\. 20 cm more/);
assert.match(T.accessText({ ...s, access: { 4: 1 } }), /ask the owner/);
const t = T.tour(s);
assert.deepEqual([t[0].lat, t.at(-1).lat, t[0].straight, t[1].straight], [1, 1, false, true]); assert(t.length <= 18);
assert.deepEqual([t.at(-2).lon, t.at(-2).lat], [49, -49]);      // reaches the bottom
assert.equal(T.tour({ ...s, trail_top: { distance_m: 20 } })[1].straight, false);
assert.equal(T.facing(350), 'north'); assert.equal(T.facing(null), null);
console.log('spots text ok');
