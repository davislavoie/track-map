// docker run --rm -e TZ=America/New_York -v $PWD:/w:ro node:22-alpine node /w/tests/test_wx_time.mjs   (copied as .mjs first)
// The weather bar's radar windows, slider ticks and labels (static/features/_wx_time.js).
import assert from 'node:assert';
import fs from 'node:fs';
process.env.TZ = 'America/New_York';
fs.copyFileSync('/w/static/features/_wx_time.js', '/tmp/wx.mjs');
const W = await import('/tmp/wx.mjs');
const iso = ms => new Date(ms).toISOString();
const now = Date.parse('2026-12-31T22:40:00Z');   // 5:40p in Vermont
const past = []; for (let m = 6 * 60; m >= 0; m -= 10) past.push({ id: `p${m}`, time: iso(now - m * 6e4) });
const fc = []; for (let h = 1; h <= 72; h += h < 48 ? 1 : 3) fc.push({ id: `f${h}`, time: iso(Date.parse('2026-12-31T22:00:00Z') + h * 36e5), model: h <= 48 ? 'HRRR' : 'GFS' });

// default window: 2 h back (10-minute frames) and 6 h ahead (hourly forecast)
const n6 = W.radarWindow(past, fc, 'next6');
assert.equal(W.RADAR_WINDOWS[0][0], 'next6');
assert.equal(n6.frames[0].time, iso(now - 2 * 36e5));
assert.equal(n6.frames[n6.now].id, 'p0');
assert.equal(n6.now, 12);
assert(n6.frames.slice(n6.now + 1).every(f => f.model === 'HRRR'));
assert(Date.parse(n6.frames.at(-1).time) <= now + 6 * 36e5 + 60e3 && Date.parse(n6.frames.at(-1).time) > now + 5 * 36e5);
// next 72 h: now, then every forecast frame; the past ones: measured only
const n72 = W.radarWindow(past, fc, 'next72');
assert.equal(n72.now, 0); assert.equal(n72.frames.length, 1 + fc.length);
const p24 = W.radarWindow(past, fc, 'past24');
assert(p24.frames.every(f => !f.model)); assert.equal(p24.now, p24.frames.length - 1);
assert.equal(W.radarHours('past72'), 72); assert.equal(W.radarHours('next6'), 6);
assert.deepEqual(W.radarWindow([], fc, 'next6'), { frames: [], now: 0 });

// labels
assert.equal(W.clockLabel(new Date(now)), 'Thu 5:40p');
assert.equal(W.hourLabel(new Date('2027-01-01T05:00:00Z')), '12a');
// ticks: hourly over 8 h (4p 5p … like weather.com), days over 3 days
const t = W.ticks(now - 2 * 36e5, now + 6 * 36e5);
assert.deepEqual(t.filter(x => x.label).map(x => x.label), ['4p', '5p', '6p', '7p', '8p', '9p', '10p', '11p']);
const d = W.ticks(now, now + 72 * 36e5);
assert.deepEqual(d.filter(x => x.label).map(x => x.label), ['Fri', 'Sat', 'Sun']);
assert(d.some(x => !x.label));
const m = W.ticks(now - 24 * 36e5, now);
assert(m.filter(x => x.label).length >= 7 && m.filter(x => x.label).length <= 9 && m.some(x => x.label === 'Thu'));

// slider positions by time; nearest step skips missing ones
assert.deepEqual(W.positions([0, 10, 40]), [0, .25, 1]);
assert.deepEqual(W.positions([null, null, null]), [0, .5, 1]);
assert.equal(W.nearestStep([0, .25, 1], .3), 1);
assert.equal(W.nearestStep([0, .25, 1], .3, [true, false, true]), 0);
console.log('wx time ok');
