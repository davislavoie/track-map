// iOS home-screen app viewport bug (WebKit 313800): the page is shorter than the screen by the status bar. Simulated here
// (standalone + a screen 59 pt taller than the page): the map must reach the screen's bottom and the sheet sit just above it.
// Run like phone_webkit.mjs: sh -c 'cp tests/browser/homescreen_webkit.mjs /nm/t.mjs && node /nm/t.mjs'
import { webkit, devices } from 'playwright';
const url = process.argv[2] || 'http://100.107.153.41:8096/';
const res = {};
for (const mode of ['safari', 'homescreen']) {
  const b = await webkit.launch(), c = await b.newContext({ ...devices['iPhone 15'] });
  await c.addInitScript(m => { localStorage.clear(); if (m === 'homescreen') {
    Object.defineProperty(navigator, 'standalone', { get: () => true });
    window.__glitch = false;   // iOS during launch: one resize where the page briefly measures the full screen
    Object.defineProperty(screen, 'height', { get: () => innerHeight + (window.__glitch ? 0 : 59) }); } }, mode);
  const g = await c.newPage(); const errs = []; g.on('pageerror', e => errs.push(String(e)));
  await g.goto(url); await g.waitForFunction(() => document.querySelectorAll('#tabbar button').length >= 4, null, { timeout: 30000 }); await g.waitForTimeout(2500);
  await g.tap('#tabbar button:has-text("Ski")'); await g.waitForTimeout(1200);   // collapse
  if (mode === 'homescreen') { await g.evaluate(() => { window.__glitch = true; dispatchEvent(new Event('resize')); window.__glitch = false; }); await g.waitForTimeout(800); }
  res[mode] = await g.evaluate(() => { const r = id => document.getElementById(id).getBoundingClientRect(); const full = screen.height;
    return { screen: full, ih: innerHeight, vgap: getComputedStyle(document.documentElement).getPropertyValue('--vgap').trim(),
      mapGapToScreen: Math.round(full - r('map').bottom), sheetGapToScreen: Math.round(full - r('sheet-wrap').bottom),
      createToScreen: Math.round(full - r('pill-create-route').bottom), detents: document.getElementById('panel').dataset.detents }; });
  res[mode].errors = errs.length;
  if (mode === 'homescreen') {   // a third and full still fit on the real screen
    for (const t of [1, 2]) { await g.tap('#handle'); await g.waitForTimeout(1200);
      res[mode]['top' + t] = await g.evaluate(() => Math.round(document.getElementById('panel').getBoundingClientRect().top)); }
  }
  await b.close();
}
console.log(JSON.stringify(res, null, 1));
const h = res.homescreen, fails = [];
if (h.mapGapToScreen !== 0) fails.push(`map stops ${h.mapGapToScreen}px above the screen bottom`);
if (h.sheetGapToScreen > 40 || h.sheetGapToScreen < 0) fails.push(`sheet ${h.sheetGapToScreen}px above the screen bottom`);
if (h.top2 < 0 || h.top2 > 30) fails.push(`full sheet top at ${h.top2}`);
if (res.safari.vgap !== '0px') fails.push('Safari got a gap correction');
if (h.errors || res.safari.errors) fails.push('page errors');
console.log(fails.length ? 'FAIL ' + fails.join('; ') : 'all passed');
process.exit(fails.length ? 1 : 0);
