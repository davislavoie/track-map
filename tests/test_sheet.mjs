// docker run --rm -v $PWD:/w:ro node:22-alpine node /w/tests/test_sheet.mjs   (the static file is copied as .mjs first)
// The phone sheet's release rules and spring (static/sheet.js), against research.md §2.
import assert from 'node:assert';
import fs from 'node:fs';
fs.copyFileSync('/w/static/sheet.js', '/tmp/sheet.mjs');
const S = await import('/tmp/sheet.mjs');
const ds = [78, 203, 786];   // collapsed (grabber + tabs), quarter, full on a 390x844 phone

// slow release: the nearest detent to where it was let go
assert.equal(S.pickDetent(250, 0, ds, 1), 1);
assert.equal(S.pickDetent(560, 200, ds, 1), 2);
assert.equal(S.pickDetent(120, -100, ds, 1), 0);
// a fling moves one detent its way, even a short one
assert.equal(S.pickDetent(220, 400, ds, 1), 2);
assert.equal(S.pickDetent(190, -400, ds, 1), 0);
assert.equal(S.pickDetent(700, -600, ds, 2), 1);
// under 2000 px/s: one step from where the gesture began; above: may go to the end
assert.equal(S.pickDetent(120, 1900, ds, 0), 1);
assert.equal(S.pickDetent(120, 3500, ds, 0), 2);
assert.equal(S.pickDetent(740, -1900, ds, 2), 1);
assert.equal(S.pickDetent(740, -4000, ds, 2), 0);
// at the ends it stays
assert.equal(S.pickDetent(786, 3000, ds, 2), 2);
assert.equal(S.pickDetent(78, -3000, ds, 0), 0);

// velocity: from the last 100 ms; a rested finger is 0
const smp = [{ t: 0, y: 500 }, { t: 50, y: 450 }, { t: 100, y: 400 }];
assert.equal(Math.round(S.velocity(smp, 105)), 1000);
assert.equal(S.velocity(smp, 200), 0);

// rubber band: grows slower than the pull, never past the dimension
assert(S.rubber(100, 844) < 100 && S.rubber(100, 844) > 50);
assert(S.rubber(1e6, 844) < 844);

// springs settle on the target within 2 s; the fling spring (ζ .85) overshoots more than the tap spring (ζ 1)
const peak = p => { const s = { x: 78, v: 1200 }; let max = 0, n = 0;
  while (!S.springStep(s, 203, 1 / 60, p) && n++ < 600) max = Math.max(max, s.x);
  assert.equal(s.x, 203); assert(n < 120, `settles within 2 s (${n})`); return max; };
assert(peak(S.FLING) > peak(S.TAP));
// the release velocity carries: seeded upward it moves further up first
const a = { x: 203, v: 2000 }, b = { x: 203, v: 0 };
S.springStep(a, 786, 1 / 60, S.FLING); S.springStep(b, 786, 1 / 60, S.FLING);
assert(a.x > b.x + 20);
console.log('sheet ok');
