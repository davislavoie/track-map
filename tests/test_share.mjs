import test from 'node:test';
import assert from 'node:assert/strict';
import { lineHash, placeHash, readHash } from '../static/features/_share.js';

test('a link opens what it was made for', () => {
  assert.deepEqual(readHash(placeHash(44.54391, -72.81423, 13.96)), { at: [44.54391, -72.81423, 14] });
  assert.deepEqual(readHash(lineHash('44.5439_72.8142')), { line: '44.5439_72.8142' });
});
test('anything else is ignored', () => {
  for (const h of ['', '#/a/123', '#/at/x,y', '#/at/99,0,3', '#/line/', '#/line/<b>', '#/line/%E0%A4%A']) assert.equal(readHash(h), null, h);
});
