// Planner logic. Run: node tests/test_routes.mjs   (or let pytest do it when node is installed)
import assert from 'node:assert/strict';
import test from 'node:test';
import * as L from '../static/features/_routes_logic.js';

const P = (n, straight = false) => ({ lat: n, lon: 0, straight });
const show = pts => pts.map(p => `${p.lat}${p.straight ? 's' : ''}`).join(' ');
const route = [P(0), P(1), P(2, true), P(3)];   // 0 -> 1 trail, 1 -> 2 straight, 2 -> 3 trail

test('append, and the first point never has a leg', () => {
  assert.equal(show(L.append([], P(5, true))), '5');
  assert.equal(show(L.append(route, P(4, true))), '0 1 2s 3 4s');
});
test('insert splits a leg into two of the same kind', () => {
  assert.equal(show(L.insert(route, 2, { lat: 1.5, lon: 0 })), '0 1 1.5s 2s 3');
  assert.equal(show(L.insert(route, 1, { lat: 0.5, lon: 0 })), '0 0.5 1 2s 3');
});
test('move changes only the place', () => assert.equal(show(L.move(route, 2, { lat: 9, lon: 1 })), '0 1 9s 3'));
test('remove joins legs: off-trail only if both were', () => {
  assert.equal(show(L.remove(route, 1)), '0 2 3');
  assert.equal(show(L.remove([P(0), P(1, true), P(2, true)], 1)), '0 2s');
  assert.equal(show(L.remove([P(0), P(1, true), P(2)], 0)), '1 2');
  assert.equal(show(L.remove(route, 3)), '0 1 2s');
});
test('reverse keeps each leg with its own pair of points', () => {
  assert.equal(show(L.reverse(route)), '3 2 1s 0');
  assert.deepEqual(L.reverse(L.reverse(route)), route);
  assert.deepEqual(L.reverse([]), []);
});
test('out and back', () => assert.equal(show(L.outAndBack(route)), '0 1 2s 3 2 1s 0'));
test('close loop once', () => {
  const loop = L.closeLoop(route, true);
  assert.equal(show(loop), '0 1 2s 3 0s');
  assert.equal(L.closeLoop(loop, true), loop);
  assert.equal(L.closeLoop([P(0)], false).length, 1);
});
test('undo and redo; a new edit drops the redo list', () => {
  let h = L.push(L.push(L.history('a'), 'b'), 'c');
  h = L.undo(h); assert.equal(h.now, 'b');
  h = L.undo(h); assert.equal(h.now, 'a');
  assert.equal(L.undo(h), h);
  h = L.redo(h); assert.equal(h.now, 'b');
  h = L.push(h, 'd'); assert.equal(L.redo(h), h);
  assert.equal(L.undo(h).now, 'b');
});
test('distance: a degree of latitude', () => assert.ok(Math.abs(L.distance(P(44), P(45)) - 111195) < 5));
test('simplify keeps corners and drops what is straight', () => {
  const line = [[0, 0], [0.001, 0], [0.002, 0], [0.002, 0.001], [0.002, 0.002]];
  assert.deepEqual(L.simplify(line, 1), [line[0], line[2], line[4]]);
});
test('simplify survives a closed line and a repeated point', () => {
  const loop = [[0, 0], [0.001, 0.001], [0.002, 0], [0, 0]];
  assert.equal(L.simplify(loop, 1).length, 4);
  assert.equal(L.simplify([[0, 0], [0, 0], [0, 0]], 1).length, 2);
});
test('a long wiggly track fits the limit and keeps its ends', () => {
  const line = Array.from({ length: 20000 }, (_, i) => [i * 1e-5, Math.sin(i / 70) * 2e-4]);
  const pts = L.fromLine(line);
  assert.ok(pts.length <= 300 && pts.length > 2);
  assert.deepEqual([pts[0].lon, pts.at(-1).lon], [0, line.at(-1)[0]]);
  assert.ok(!pts[0].straight && pts.slice(1).every(p => p.straight));
});
test('nearest vertex, east-west distances shortened by latitude', () => {
  const t = { lon: [0, 0.01, 0.0], lat: [60, 60, 60.008] };
  assert.equal(L.nearest(t, { lat: 60, lng: 0.009 }), 1);
  assert.equal(L.nearest({ lon: [0.01, 0], lat: [60, 60.008] }, { lat: 60, lng: 0 }), 0);
});
test('spread keeps both ends', () => {
  assert.deepEqual(L.spread(3, 10), [0, 1, 2]);
  const s = L.spread(1001, 5);
  assert.deepEqual(s, [0, 250, 500, 750, 1000]);
});
test('routes from outside are checked', () => {
  assert.deepEqual(L.clean({ name: ' a \n b ', profile: 'rocket', points: [{ lat: 1, lon: 2, straight: 1, x: 3 }] }),
    { name: 'a b', profile: 'hike', points: [{ lat: 1, lon: 2, straight: false }] });
  for (const bad of [null, {}, { points: [] }, { points: [{ lat: '1', lon: 2 }] }, { points: [{ lat: 99, lon: 2 }] },
    { points: [null] }, { points: Array(501).fill({ lat: 1, lon: 1 }) }]) assert.throws(() => L.clean(bad));
});
test('activity types', () => {
  assert.deepEqual([['mountain_biking', 'ride'], ['cycling', 'ride'], ['backcountry_skiing', 'ski'], ['snorkeling', 'water']].map(x => L.profileFor(...x)),
    ['mtb', 'road', 'ski', 'hike']);
});
