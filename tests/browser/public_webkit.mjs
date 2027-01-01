// The PUBLIC map on an iPhone 15 in WebKit (Safari's engine): the tab set, the Weather tab at the middle size for Radar and Snowfall
// (layers row, windows row, play + time, slider, legend: all whole above the tab row, nothing cut), full Weather (now, totals, hourly
// graph), Sun & Moon at the middle size and full. Screenshots into $SHOTS (v6-*.png) when set; DARK=1 for dark mode.
// docker run --rm --network host -e TZ=America/New_York [-e DARK=1] [-e SHOTS=/out -v <dir>:/out] -v $PWD:/w:ro \
//   -v ~/.cache/lightcraft-build/pw/node_modules:/nm/node_modules:ro -w /w mcr.microsoft.com/playwright:v1.56.0-noble \
//   sh -c 'cp tests/browser/public_webkit.mjs /nm/t.mjs && node /nm/t.mjs'
import { webkit, devices } from 'playwright';
const url = process.argv[2] || 'http://100.107.153.41:8096/', SHOTS = process.env.SHOTS, sfx = process.env.DARK ? '-dark' : '';
const fails = [], errors = [];
const check = (ok, what) => { console.log(ok ? 'ok  ' : 'FAIL', what); if (!ok) fails.push(what); };
const b = await webkit.launch();
const c = await b.newContext({ ...devices['iPhone 15'], colorScheme: process.env.DARK ? 'dark' : 'light' });
await c.addInitScript(() => { localStorage.clear(); const set = () => { if (!document.documentElement) return false; document.documentElement.dataset.public = ''; return true; };
  if (!set()) new MutationObserver((m, o) => { if (set()) o.disconnect(); }).observe(document, { childList: true }); });
const g = await c.newPage();
g.on('pageerror', e => errors.push(`${String(e).slice(0, 200)} @ ${(e.stack || '').split('\n').slice(3, 8).join(' < ')}`));
g.on('response', r => { if (r.status() >= 400 && r.url().includes('100.107.153.41')) errors.push(`HTTP ${r.status()} ${r.url().replace(/^https?:\/\/[^/]+/, '').slice(0, 100)}`); });
const wait = ms => g.waitForTimeout(ms);
const settle = () => g.evaluate(() => new Promise(res => { let last = '', same = 0, n = 0; const f = () => {
  const t = document.getElementById('panel').style.transform; same = t === last ? same + 1 : 0; last = t; if (same >= 10 || ++n > 600) res(); else requestAnimationFrame(f); }; requestAnimationFrame(f); }));
const detent = () => g.evaluate(() => ['down', 'peek', 'full'].findIndex(x => document.getElementById('panel').classList.contains(`sheet-${x}`)));
const whole = sel => g.evaluate(sel => { const t = document.getElementById('tabbar').getBoundingClientRect().top, p = document.getElementById('panel').getBoundingClientRect().top;
  const e = [...document.querySelectorAll(sel)].find(x => x.offsetHeight); if (!e) return false; const r = e.getBoundingClientRect(); return r.top >= p - 1 && r.bottom <= t + 1; }, sel);
// nothing straddles the top edge of the tab row
const cutList = sel => g.evaluate(sel => { const t = document.getElementById('tabbar').getBoundingClientRect().top;
  return [...document.querySelectorAll(sel)].filter(e => e.offsetHeight).filter(e => { const r = e.getBoundingClientRect(); return !(r.bottom <= t + 1 || r.top >= t - 1); })
    .map(e => `${e.className || e.tagName}:${Math.round(e.getBoundingClientRect().top)}-${Math.round(e.getBoundingClientRect().bottom)}/${Math.round(t)}`).slice(0, 4).join(' '); }, sel);
const uncut = async sel => !(await cutList(sel));
const shot = async name => { if (SHOTS) await g.screenshot({ path: `${SHOTS}/v6-${name}${sfx}.png` }); };
const toTab = async id => { await g.tap(`#tabbar [data-tab=${id}]`); await settle(); if (await detent() !== 1) { await g.tap(`#tabbar [data-tab=${id}]`); await settle(); } };

await g.goto(url);
await g.waitForFunction(() => document.querySelectorAll('#tabbar button').length >= 4, null, { timeout: 30000 }); await wait(2500);
{ const ok = g.locator('button', { hasText: 'I understand' }).first(); if (await ok.count() && await ok.isVisible()) { await ok.click(); await wait(800); } }   // first-visit card
const labels = (await g.$$eval('#tabbar button', bs => bs.map(x => x.textContent.trim())));
check(labels.join() === 'Ski,Weather,Resorts,Routes,Sun & Moon', `public tabs: ${labels.join(' | ')}`);
check(await g.evaluate(() => [...document.querySelectorAll('#tabbar button span')].every(s => s.scrollWidth <= s.clientWidth + .5 && parseFloat(getComputedStyle(s).fontSize) >= 10.5)), 'tab labels whole, >= 10.5 px');

await toTab('weather');
check(await whole('.wx-start .wx-layers') && await whole('.wx-hint') && await uncut('.wx-start, .wx-start *'), 'Weather, nothing on: layer chips + hint whole at the middle size');
check(!(await g.evaluate(() => !!window.tm.getLayer('snow-img'))), 'opening Weather draws nothing');
await shot('weather-pick');
for (const [layer, name] of [['snow-radar', 'radar'], ['snow-fall', 'snowfall']]) {
  const chip = (await g.isVisible('.wx-start')) ? `.wx-start [data-pick=${layer}]` : `#sheet-dock .wx-layers [data-pick=${layer}]`;
  await g.tap(chip); await wait(3500); await settle();
  check(await g.evaluate(() => { const l = document.querySelector('#sheet-dock .wx-layers'), w = document.querySelector('#sheet-dock .wx-wins'); return !!l && !!w && l.getBoundingClientRect().bottom <= w.getBoundingClientRect().top; }), `${name}: layers row above the windows row`);
  for (const [sel, what] of [['#sheet-dock .wx-layers', 'layer chips'], ['#sheet-dock .wx-wins', 'window chips'], ['.wx-now-row', 'play + time'], ['.wx-track', 'slider'], ['.wx-scale .wx-lg', 'legend']])
    check(await whole(sel), `${name} at the middle size: ${what} whole above the tabs`);
  { const l = await cutList('#sheet-dock .wx-dock *'); check(!l, `${name} at the middle size: nothing cut by the tab row ${l}`); }
  check(await g.evaluate(() => [...document.querySelectorAll('.wx-dock button, .wx-lg-n span, .wx-ticks b, .wx-tag')].filter(e => e.offsetHeight).every(e => parseFloat(getComputedStyle(e).fontSize) >= 11)), `${name}: labels at least 11 px`);
  await shot(`weather-${name}`);
}
await g.tap('#handle'); await wait(4000); await settle();
check(await detent() === 2 && await g.evaluate(() => !!document.querySelector('.wx-hours svg') && document.querySelectorAll('.wx-tiles > div').length >= 3), 'full Weather: totals and the hourly graph');
await shot('weather-full');
await g.tap('#handle'); await settle();
await toTab('sky'); await wait(2500); await settle();
check(await whole('#sheet-dock .sky-row') && await whole('#sheet-dock .sky-dock canvas') && await uncut('#sheet-dock .sky-dock *'), 'Sun & Moon at the middle size: times row + day graph whole, nothing cut');
await shot('sky');
await g.tap('#handle'); await wait(1500); await settle();
check(await detent() === 2 && await g.evaluate(() => [...document.querySelectorAll('.sky-spots li')].length >= 0 && !!document.querySelector('#tab-sky .sky-spots')), 'Sun & Moon full: the best places list');
await shot('sky-full');
check(!errors.length, 'no page errors or HTTP errors' + (errors.length ? ': ' + errors.join(' | ') : ''));
await b.close();
console.log(fails.length ? `\n${fails.length} failed` : '\nall passed');
process.exit(fails.length ? 1 : 0);
