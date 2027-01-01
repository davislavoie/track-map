// The phone sheet in WebKit (Safari's engine) as an iPhone 15: tabs, detents, map buttons, and search with an iOS-like keyboard.
// docker run --rm --network host -v $PWD:/w:ro -v ~/.cache/lightcraft-build/pw/node_modules:/w/node_modules:ro -w /w \
//   mcr.microsoft.com/playwright:v1.56.0-noble sh -c 'cp tests/browser/phone_webkit.mjs /nm/t.mjs && node /nm/t.mjs'   (mount node_modules at /nm/node_modules)
import { webkit, devices } from 'playwright';

const url = process.argv[2] || 'http://100.107.153.41:8096/';
const fails = [], errors = [];
const check = (ok, what) => { console.log(ok ? 'ok  ' : 'FAIL', what); if (!ok) fails.push(what); };

const b = await webkit.launch();
const c = await b.newContext({ ...devices['iPhone 15'], colorScheme: process.env.DARK ? 'dark' : 'light' });
const SHOTS = process.env.SHOTS, sfx = process.env.DARK ? '-dark' : '';   // a folder: phone screenshots of each tab at the middle size
await c.addInitScript(() => {
  localStorage.clear();
  // iOS keyboard: visualViewport shrinks; the page is scrolled only if the focused field would be covered; it rises over ~300 ms
  const fake = new EventTarget(); let kb = 0;
  Object.defineProperties(fake, { height: { get: () => innerHeight - kb }, width: { get: () => innerWidth }, offsetTop: { get: () => scrollY },
    offsetLeft: { get: () => 0 }, pageTop: { get: () => scrollY }, scale: { get: () => 1 } });
  Object.defineProperty(window, 'visualViewport', { value: fake, configurable: true });
  window.__kb = h => { kb = h; fake.dispatchEvent(new Event('resize')); };
  window.__iosScrolled = 0;
  addEventListener('scroll', () => fake.dispatchEvent(new Event('scroll')));
  document.addEventListener('focusin', e => {
    if (!e.target.matches('input')) return; clearTimeout(window.__hide); if (window.__kbUp) return; window.__kbUp = 1; const r = e.target.getBoundingClientRect(), K = 291;   // iPhone, Safari 26 (Davis's debug log: vv 635 -> 344)
    if (r.bottom > innerHeight - K) { document.documentElement.style.minHeight = '200vh'; window.__iosScrolled = Math.round(r.bottom - (innerHeight - K) + 12); scrollTo(0, __iosScrolled); }
    let i = 0; const up = () => { __kb(Math.round(K * Math.min(1, ++i / 10))); if (i < 10) setTimeout(up, 30); }; setTimeout(up, 60);
  });
  document.addEventListener('focusout', e => { if (e.target.matches('input')) window.__hide = setTimeout(() => { window.__kbUp = 0; __kb(0); document.documentElement.style.minHeight = ''; }, 400); });   // iOS: focus moving to another field keeps the keyboard   // iOS: the keyboard leaves a moment later
});
const g = await c.newPage();
g.on('pageerror', e => errors.push(`${String(e).slice(0, 200)} @ ${(e.stack || '').split('\n').slice(3, 9).join(' < ')}`));
await g.goto(url);
await g.waitForFunction(() => document.querySelectorAll('#tabbar button').length >= 4, null, { timeout: 30000 });
await g.waitForTimeout(2500);
const wait = ms => g.waitForTimeout(ms);
// the sheet has come to rest: same transform for 10 frames in a row (WebKit headless draws slowly, so fixed waits lie)
const settle = () => g.evaluate(() => new Promise(res => { let last = '', same = 0, n = 0; const f = () => {
  const t = document.getElementById('panel').style.transform + document.getElementById('sheet-wrap').style.top;
  same = t === last ? same + 1 : 0; last = t; if (same >= 10 || ++n > 600) res(); else requestAnimationFrame(f); }; requestAnimationFrame(f); }));
const detent = () => g.evaluate(() => ['down', 'peek', 'full'].findIndex(x => document.getElementById('panel').classList.contains(`sheet-${x}`)));
const fixed = () => g.evaluate(() => JSON.stringify(['layers-btn', 'locate', 'terrain', 'compass', 'pill-create-route', 'tabbar', 'map'].map(id => {
  const r = document.getElementById(id)?.getBoundingClientRect(); return r && [r.x, r.y, r.width, r.height].map(Math.round); })));

const vp = g.viewportSize();
console.log('viewport', vp, await g.evaluate(() => document.getElementById('panel').dataset.detents));
check(await detent() === 1, 'first launch: the middle (third) detent');
const base = await fixed();
// the three detents via the grabber, map buttons and tab row identical at each
for (const want of [2, 1]) { await g.tap('#handle'); await settle(); check(await detent() === want, `grabber tap -> detent ${want}`); check(await fixed() === base, `buttons + tab row unchanged at detent ${want}`); }
await g.tap('#tabbar button:has-text("Ski")'); await settle();
check(await detent() === 0, 'tapping the open tab collapses'); check(await fixed() === base, 'buttons + tab row unchanged collapsed');
check(await g.isVisible('#search-btn') && !(await g.isVisible('#search')), 'collapsed: grabber + tabs only; the search button sits on the map');
check(await g.evaluate(() => { const b = document.getElementById('pill-create-route'), r = b?.getBoundingClientRect(); return !!r && r.width > 30 && r.right > innerWidth - 60 && document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)?.closest('#pill-create-route') === b; }), 'collapsed: Create route shows, bottom right, tappable');
await g.tap('#tabbar button:has-text("Resorts")'); await settle();
check(await detent() === 1 && (await g.textContent('#sheet-title')) === 'Resorts', 'collapsed + another tab: opens a third on it');
await g.tap('#tabbar button:has-text("Ski")'); await settle();

// drags with real-timed touch events (WebKit has Touch/TouchEvent with iPhone emulation): slow drags settle near, flicks go one step
// WebKit on Linux can't build Touch objects: drags go through the sheet's pointer path (same physics), with real timing
const drag = (y0, y1, ms, steps = 12) => g.evaluate(async ([y0, y1, ms, steps]) => {   // timed inside the page: no driver lag before release
  const x = 196, el = document.elementFromPoint(x, y0), o = y => ({ bubbles: true, cancelable: true, pointerId: 7, pointerType: 'mouse', isPrimary: true, clientX: x, clientY: y, buttons: 1 });
  el.dispatchEvent(new PointerEvent('pointerdown', o(y0)));
  for (let i = 1; i <= steps; i++) { await new Promise(r => setTimeout(r, ms / steps)); window.dispatchEvent(new PointerEvent('pointermove', o(y0 + (y1 - y0) * i / steps))); }
  window.dispatchEvent(new PointerEvent('pointerup', { ...o(y1), buttons: 0 }));
}, [y0, y1, ms, steps]);
const grabY = () => g.evaluate(() => document.getElementById('handle').getBoundingClientRect().top + 6);
const canTouch = true;
if (canTouch) {
  const tr = async (y0, y1, ms, want, what) => { await drag(y0, y1, ms, ms < 200 ? 3 : 12); await settle(); const d = await detent(); check(d === want, `${what}: detent ${d}, want ${want}`); check(await fixed() === base, `${what}: buttons + tab row unchanged`); };
  await tr(await grabY(), (await grabY()) - 300, 900, 2, 'slow drag up from a third');
  await tr(await grabY(), (await grabY()) + 120, 900, 2, 'small slow drag down at full: stays full');
  await tr(await grabY(), (await grabY()) + 80, 90, 1, 'flick down from full: a third');
  await tr(await grabY(), (await grabY()) + 60, 80, 0, 'flick down from a third: collapsed');
  await tr(await grabY(), (await grabY()) - 60, 80, 1, 'flick up from collapsed: a third');
  await tr(await grabY(), (await grabY()) - 50, 70, 2, 'flick up from a third: full');
  const ty = await g.evaluate(() => document.getElementById('tabbar').getBoundingClientRect().top + 20);
  // the tab row is a touch-only grab (mouse drags skip buttons); tests/browser_phone.py covers it with real touch events in Chromium
  void ty;
  // the motion itself: sample the card every frame during a flick; it must only travel one way and never jump
  await g.evaluate(() => { window.__m = []; const t0 = performance.now(); const f = () => { __m.push(Math.round(document.getElementById('panel').getBoundingClientRect().top)); if (performance.now() - t0 < 1100) requestAnimationFrame(f); }; requestAnimationFrame(f); });
  await drag(await grabY(), (await grabY()) - 60, 80, 3); await settle();
  const m = await g.evaluate(() => __m), steps = m.slice(1).map((v, i) => v - m[i]);
  const back = steps.filter(d => d > 3).reduce((a, d) => a + d, 0), jump = Math.max(...steps.map(Math.abs));
  check(back <= 30, `flick up: overshoot at most a small spring (${back}px back)`);
  check(jump < 120, `flick up: no frame jumps more than 120px (max ${jump})`);
  console.log('   motion:', m.filter((v, i) => i % 3 === 0).join(' '));
  if (await detent() !== 1) { await g.tap('#handle'); await settle(); }
}

// search, then flick down: ends search and goes back
// search from the middle detent and from collapsed
for (const start of [1, 0]) {
  if (await detent() !== start) { await g.tap('#tabbar button:has-text("Ski")'); await settle(); }
  if (await detent() !== start) { await g.tap('#handle'); await settle(); }
  check(await detent() === start, `search test starts at detent ${start}`);
  await g.evaluate(() => { window.__tr = []; const t0 = performance.now(); const f = () => {
    const r = document.getElementById('search').getBoundingClientRect(), w = document.getElementById('sheet-wrap').getBoundingClientRect();
    __tr.push([Math.round(performance.now() - t0), Math.round(r.top), scrollY, Math.round(visualViewport.offsetTop + visualViewport.height - w.bottom), document.body.classList.contains('searching')]);
    if (performance.now() - t0 < 1400) requestAnimationFrame(f); }; requestAnimationFrame(f); });
  await g.tap('#search-btn'); await wait(1500);
  const tr = await g.evaluate(() => __tr), tops = tr.filter(t => t[4]).map(t => t[1]), gaps = tr.filter(t => t[4]).map(t => t[3]);
  const moves = tops.slice(1).filter((t, i) => t !== tops[i]).length;
  check(await g.evaluate(() => document.activeElement?.id === 'search' && !document.getElementById('search').readOnly), `from ${start}: the field has focus (keyboard asked for)`);
  check(await g.evaluate(() => __iosScrolled) === 0 && await g.evaluate(() => scrollY) === 0, `from ${start}: iOS had no reason to scroll the page`);
  { const st = tops.slice(1).map((v, k) => v - tops[k]), back = st.filter(d => d > 0).reduce((a, d) => a + d, 0), uniq = new Set(tops).size;
    check(back <= 14, `from ${start}: the field rises in one direction (spring overshoot ${back}px)`);
    check(uniq >= 6, `from ${start}: it glides, not jumps (${uniq} positions on the way: ${[...new Set(tops)].slice(0, 10)})`);
    check(Math.max(...st.map(Math.abs)) < 160, `from ${start}: no frame jumps 160px or more (max ${Math.max(...st.map(Math.abs))}; ${JSON.stringify(tr.filter(t => t[4]).slice(0, 8).map(t => [t[0], t[1]]))})`);
    void moves; }
  await settle();   // headless WebKit draws slowly: judge the landing once the spring is done, not at a fixed time
  { const a = await g.evaluate(() => Math.round(document.getElementById('search').getBoundingClientRect().top)); await wait(300);
    const z = await g.evaluate(() => Math.round(document.getElementById('search').getBoundingClientRect().top));
    check(a === z && z < 60, `from ${start}: it lands under the top and holds (${a}, ${z})`); }
  check(Math.max(...gaps) <= 1, `from ${start}: no map between sheet and keyboard on any frame (${[...new Set(gaps)]})`);
  const wb = await g.evaluate(() => document.getElementById('sheet-wrap').getBoundingClientRect().bottom), vh = await g.evaluate(() => visualViewport.height);
  check(await g.evaluate(() => [10, 30, 56].every(d => document.getElementById('sheet-wrap').contains(document.elementFromPoint(innerWidth / 2, visualViewport.height + d)))),
    `from ${start}: the band under the visual viewport (Safari 26's address pill, then the keyboard) shows sheet, not map`);
  check(!(await g.isVisible('#tabbar')) && await g.isVisible('#search-cancel'), `from ${start}: tabs hidden, Cancel shown`);
  check(await g.evaluate(() => [[2, visualViewport.height - 2], [innerWidth - 2, visualViewport.height - 2]].every(([x, y]) => document.getElementById('sheet-wrap').contains(document.elementFromPoint(x, y)))), `from ${start}: bottom corners above the keyboard are sheet, not map`);
  await g.type('#search', 'mansfield', { delay: 30 }); await wait(2500);
  const r = await g.evaluate(() => { const b = document.querySelector('#places:not([hidden]) .place'); return b && [b.textContent.trim().slice(0, 30), Math.round(b.getBoundingClientRect().bottom)]; });
  check(!!r, `from ${start}: results show (${r})`);
  const lastRow = await g.evaluate(() => { const s = [...document.querySelectorAll('#panel > section')].find(x => x.offsetHeight && getComputedStyle(x).display !== 'none'); if (!s) return null;
    s.scrollTop = s.scrollHeight; const rows = s.querySelectorAll('.place, li, button'); const l = rows[rows.length - 1]; return l && Math.round(l.getBoundingClientRect().bottom); });
  await wait(200); check(lastRow !== null && lastRow <= vh + 2, `from ${start}: the last result scrolls clear of the keyboard (${lastRow} <= ${vh})`);
  await g.evaluate(() => { const s = [...document.querySelectorAll('#panel > section')].find(x => x.offsetHeight); if (s) s.scrollTop = 0; });
  check(await fixed() !== null && JSON.parse(await fixed()).slice(0, 4).join() === JSON.parse(base).slice(0, 4).join(), `from ${start}: map buttons unchanged while searching`);
  // Cancel: the card goes down once, in one direction; the keyboard leaving 400 ms later moves nothing
  await g.evaluate(() => { window.__c = []; const t0 = performance.now(); const f = () => { __c.push(Math.round(document.getElementById('panel').getBoundingClientRect().top)); if (performance.now() - t0 < 1600) requestAnimationFrame(f); }; requestAnimationFrame(f); });
  await g.tap('#search-cancel'); await wait(1700); await settle();
  { const c = await g.evaluate(() => __c), st = c.slice(1).map((v, k) => v - c[k]); const ups = st.filter(d => d < -2), endAt = c.length - 1 - [...st].reverse().findIndex(d => d !== 0);
    check(!ups.length, `from ${start}: Cancel moves the card down only (${ups.length} upward frames; ${[...new Set(c)].slice(0, 12)})`);
    check(st.filter((d, k) => d !== 0 && st.slice(0, k).some(x => x !== 0) && st.slice(Math.max(0, k - 8), k).every(x => x === 0)).length === 0, `from ${start}: Cancel is one motion, no second move after it stopped`); void endAt; }
  check(await detent() === start && await g.isVisible('#tabbar') && !(await g.evaluate(() => document.body.classList.contains('searching'))), `from ${start}: Cancel goes back to detent ${start}`);
  check(await fixed() === base, `from ${start}: buttons + tab row back where they were`);
  check(await g.evaluate(() => document.getElementById('search').readOnly), `from ${start}: field readonly again (no stray keyboard)`);
}
// swipe down from search: one motion, back where it started
{ const before = await detent();
  await g.tap('#search-btn'); await settle(); await wait(500);
  await g.evaluate(() => { window.__c = []; const t0 = performance.now(); const f = () => { __c.push(Math.round(document.getElementById('panel').getBoundingClientRect().top)); if (performance.now() - t0 < 1600) requestAnimationFrame(f); }; requestAnimationFrame(f); });
  await drag(await grabY(), (await grabY()) + 160, 120, 4); await wait(1700); await settle();
  const c = await g.evaluate(() => __c), st = c.slice(1).map((v, k) => v - c[k]);
  check(!(await g.evaluate(() => document.body.classList.contains('searching'))) && await detent() === before, `swipe down from search: search over, back at detent ${before}`);
  check(st.filter((d, k) => d !== 0 && st.slice(0, k).some(x => x !== 0) && st.slice(Math.max(0, k - 8), k).every(x => x === 0)).length === 0, `swipe down from search: one motion (${[...new Set(c)].slice(0, 14)})`);
}
// a place result drops a pin with a name and ×; one tap on × removes it
await g.tap('#search-btn'); await settle(); await g.type('#search', 'camels hump', { delay: 30 }); await wait(2500);
await g.tap('#places .place'); await wait(2200);
check(await g.isVisible('.place-pin'), 'result: pin with its name on the map');
await g.tap('.pin-x'); await wait(500);
check(!(await g.isVisible('.place-pin')), 'one tap on × removes the pin');
await g.evaluate(() => { const i = document.getElementById('search'); i.value = ''; i.dispatchEvent(new Event('input')); });
// letters typed while the sheet is still rising go to the hidden field and carry over to the real one
await g.tap('#search-btn'); await g.keyboard.type('bo', { delay: 20 }); await settle(); await wait(400);
check(await g.evaluate(() => document.activeElement?.id === 'search' && document.getElementById('search').value === 'bo'), `typed during the spring: kept (${await g.evaluate(() => document.getElementById('search').value)})`);
await g.keyboard.type('lton valley', { delay: 20 }); await wait(2500);
// iOS sends mouseover + mousemove to the touched row before the click: if that changes the page, the first tap is lost
{ const ok = await g.evaluate(() => { const b = document.querySelector('#places .place:nth-child(1), #places li:nth-child(2) .place') || document.querySelector('#places .place');
    const o = { bubbles: true, cancelable: true, clientX: 100, clientY: 100 };
    for (const t of ['pointerover', 'mouseover', 'pointermove', 'mousemove']) b.dispatchEvent(t.startsWith('pointer') ? new PointerEvent(t, { ...o, pointerType: 'touch' }) : new MouseEvent(t, o));
    return b.isConnected; });
  check(ok, 'iOS hover events leave the touched result in place (one tap is enough)'); }
await g.tap('#search-cancel'); await settle();
// a resort from search opens its page in the Resorts tab, in one tap; no '0 activities' noise while searching
await g.tap('#search-btn'); await settle(); await g.keyboard.type('jay peak', { delay: 20 }); await wait(1500);
{ const rows = await g.evaluate(() => [...document.querySelectorAll('#places .place')].map(b => b.innerText.replace(/\s+/g, ' ').trim()));
  check(rows.length && /Ski resort/.test(rows[0]), `jay peak: the resort first (${rows[0]})`);
  check(rows.filter(r => /Ski resort/.test(r)).length === 1 && !rows.some(r => /Parking/.test(r)), `jay peak: one resort row, no resort parking (${rows.length} rows)`);
  check(!(await g.isVisible('#totals')) && !(await g.evaluate(() => /No activities match/.test(document.getElementById('list')?.textContent || ''))), 'searching: no "0 activities" line or "no match" row'); }
await g.tap('#places .place'); await wait(2500); await settle();
check(await g.evaluate(() => !document.body.classList.contains('searching') && document.getElementById('sheet-title')?.textContent.trim() === 'Resorts'), 'resort result: the Resorts tab');
check(await g.evaluate(() => /Jay Peak/.test([...document.querySelectorAll('#panel section')].find(x => x.offsetHeight)?.innerText || '')), 'resort result: its page is open (Jay Peak)');
await g.evaluate(() => { const i = document.getElementById('search'); i.value = ''; i.dispatchEvent(new Event('input')); });
await g.tap('#tabbar button:has-text("Ski")'); await settle();
// a result tap
await g.tap('#search-btn'); await settle(); await g.type('#search', 'stowe', { delay: 30 }); await wait(2500);
await g.tap('#places .place'); await wait(1500);
check(!(await g.evaluate(() => document.body.classList.contains('searching'))) && await g.isVisible('#tabbar') && await g.evaluate(() => scrollY) === 0, 'result tap: search closes, tabs back, no scroll');

// ---------------------------------------------------------------- every tab at the middle size (Davis lives there, 1 Jan)
const toTab = async id => { await g.tap(`#tabbar [data-tab=${id}]`); await settle(); if (await detent() !== 1) { await g.tap(`#tabbar [data-tab=${id}]`); await settle(); } };
const whole = sel => g.evaluate(sel => { const t = document.getElementById('tabbar').getBoundingClientRect().top, p = document.getElementById('panel').getBoundingClientRect().top;
  const e = [...document.querySelectorAll(sel)].find(x => x.offsetHeight); if (!e) return false; const r = e.getBoundingClientRect(); return r.top >= p - 1 && r.bottom <= t + 1; }, sel);
await g.evaluate(() => { const i = document.getElementById('search'); if (i.value) { i.value = ''; i.dispatchEvent(new Event('input')); } });
for (const id of ['ski', 'weather', 'resorts']) await toTab(id);
check(await detent() === 1 && !(await g.evaluate(() => !!window.tm.getLayer('snow-img'))), 'Ski -> Weather -> Resorts, nothing picked: no weather layer on the map');
await toTab('weather');
check(await whole('.wx-start [data-pick=snow-radar]') && await g.isVisible('.wx-hint'), 'Weather, nothing on: layer choices + hint at the middle size');
if (SHOTS) await g.screenshot({ path: `${SHOTS}/v5-weather-pick${sfx}.png` });
await g.tap('.wx-start [data-pick=snow-radar]'); await wait(3500); await settle();
check(await g.evaluate(() => document.querySelector('.wx-wins [aria-pressed=true]')?.dataset.win) === 'next6', 'radar opens on Next 6 h');
{ const [a, n, z] = (await g.evaluate(() => document.querySelector('.wx-dock').dataset.span)).split(' ').map(Number);
  check(Math.abs((n - a) / 36e5 - 2) < 0.25 && (z - n) / 36e5 > 4.5 && (z - n) / 36e5 <= 6.1, `radar window: ${((n - a) / 36e5).toFixed(2)} h back, ${((z - n) / 36e5).toFixed(2)} h ahead`); }
check(/^NOW/.test(await g.textContent('.wx-tag')) && (await g.$$eval('.wx-ticks b', x => x.length)) >= 6, 'radar: NOW and hour ticks');
for (const [sel, what] of [['#sheet-dock .wx-layers', 'layer chips'], ['#sheet-dock .wx-wins', 'window chips'], ['.wx-now-row', 'play + time'], ['.wx-track', 'slider'], ['.wx-scale .wx-lg', 'legend']]) check(await whole(sel), `Weather at the middle size: ${what} whole above the tabs`);
check(await g.evaluate(() => [...document.querySelectorAll('.wx-lg-n span, .wx-ticks b')].every(e => parseFloat(getComputedStyle(e).fontSize) >= 11)), 'legend and tick labels at least 11 px');
if (SHOTS) await g.screenshot({ path: `${SHOTS}/v5-weather${sfx}.png` });
await g.tap('.wx-wins [data-win=next72]'); await wait(2500); await settle();
if (SHOTS) await g.screenshot({ path: `${SHOTS}/v5-weather-72h${sfx}.png` });
for (const [id, sel, what] of [['ski', '.spot', 'first ski pick'], ['ski', '.spots-modes', 'ski modes'], ['resorts', '.rs-item', 'first resort'], ['plan', '.rt-acts', 'Create route'], ['activities', '#list li', 'first activity']]) {
  await toTab(id); await wait(1500);
  if (id === 'resorts' && await g.isVisible('#rs-detail [data-back]')) { await g.tap('#rs-detail [data-back]'); await wait(800); }   // a search result left a resort open
  check(await whole(sel), `${id} at the middle size: ${what} whole above the tabs`);
  if (SHOTS && what !== 'ski modes') await g.screenshot({ path: `${SHOTS}/v5-${id}${sfx}.png` });
}
check(await fixed() === base, 'buttons + tab row unchanged after the tab tour');
await g.screenshot({ path: '/tmp/out-webkit.png' }).catch(() => {});
// a source/layer added while the style is loading must not throw, and must appear once it's loaded
{ const r = await g.evaluate(async () => { const m = window.tm; m.setStyle(m.getStyle(), { diff: false }); let threw = null;
    try { m.addSource('zz-test', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } }); m.addLayer({ id: 'zz-test', type: 'circle', source: 'zz-test' }); } catch (e) { threw = e.message; }
    for (let i = 0; i < 80 && !(m.getSource('zz-test') && m.getLayer('zz-test')); i++) await new Promise(r => setTimeout(r, 100));
    return { threw, ok: !!(m.getSource('zz-test') && m.getLayer('zz-test')) }; });
  check(!r.threw && r.ok, `adding map layers while the style loads: no error, added once ready (${JSON.stringify(r)})`); }
check(!errors.length, 'no page errors' + (errors.length ? ': ' + errors.join(' | ') : ''));
await b.close();
console.log(fails.length ? `\n${fails.length} failed` : '\nall passed');
process.exit(fails.length ? 1 : 0);
