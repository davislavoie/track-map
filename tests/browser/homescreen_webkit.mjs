// iOS home-screen app viewport bug (WebKit 313800): the page starts 59 pt shorter than the screen and may grow to full height
// a moment later (Davis's logs, 31 Dec: both happen). Simulated: the screen stays 718 tall while the page is first 659 (short),
// then 718 (full). The map must reach the screen's bottom and the sheet, tab row and Create route sit in the same place in both.
// Run like phone_webkit.mjs: sh -c 'cp tests/browser/homescreen_webkit.mjs /nm/t.mjs && node /nm/t.mjs'
import { webkit, devices } from 'playwright';

const url = process.argv[2] || 'http://100.107.153.41:8096/';
const fails = [], check = (ok, what) => { console.log(ok ? 'ok  ' : 'FAIL', what); if (!ok) fails.push(what); };
const SCREEN = 718;
const b = await webkit.launch(), c = await b.newContext({ ...devices['iPhone 15'] });
await c.addInitScript(H => {
  localStorage.clear();
  Object.defineProperty(navigator, 'standalone', { get: () => true });
  Object.defineProperty(screen, 'height', { get: () => H });
}, SCREEN);
const g = await c.newPage(); const errs = []; g.on('pageerror', e => errs.push(String(e)));
await g.goto(url); await g.waitForFunction(() => document.querySelectorAll('#tabbar button').length >= 4, null, { timeout: 30000 }); await g.waitForTimeout(2500);
await g.tap('#tabbar button:has-text("Ski")'); await g.waitForTimeout(1200);   // collapsed
const where = () => g.evaluate(H => { const r = id => document.getElementById(id).getBoundingClientRect();
  return { ih: innerHeight, map: Math.round(H - r('map').bottom), sheet: Math.round(H - r('sheet-wrap').bottom), tabs: Math.round(r('tabbar').top),
    create: Math.round(r('pill-create-route').top), panel: Math.round(r('panel').top) }; }, SCREEN);
const short = await where();
await g.setViewportSize({ width: 393, height: SCREEN }); await g.waitForTimeout(1200);   // iOS grows the page to full height
const full = await where();
console.log('short', JSON.stringify(short)); console.log('full ', JSON.stringify(full));
for (const [name, w] of [['short page', short], ['full page', full]]) {
  check(w.map === 0, `${name}: the map reaches the screen's bottom (${w.map}px short)`);
  check(w.sheet >= 0 && w.sheet <= 40, `${name}: the sheet sits just above the screen's bottom (${w.sheet}px)`);
}
check(short.tabs === full.tabs && short.create === full.create && short.panel === full.panel, 'tab row, sheet and Create route land in the same place either way');
// the three heights still fit on the screen
for (const t of [1, 2]) { await g.tap('#handle'); await g.waitForTimeout(1200); }
const top = await g.evaluate(() => Math.round(document.getElementById('panel').getBoundingClientRect().top));
check(top >= 0 && top <= 30, `full sheet top just under the top (${top})`);
check(!errs.length, 'no page errors' + (errs.length ? ': ' + errs.join(' | ') : ''));
await b.close();
// Safari (not the home-screen app) is untouched
const b2 = await webkit.launch(), c2 = await b2.newContext({ ...devices['iPhone 15'] }), g2 = await c2.newPage();
await g2.goto(url); await g2.waitForFunction(() => document.querySelectorAll('#tabbar button').length >= 4, null, { timeout: 30000 });
check(!(await g2.evaluate(() => document.documentElement.classList.contains('app-standalone'))), 'Safari: no home-screen layout');
await b2.close();
console.log(fails.length ? `\n${fails.length} failed` : '\nall passed');
process.exit(fails.length ? 1 : 0);
