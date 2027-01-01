// Click through everything and collect page errors, console errors and failed requests of our own.
// node sweep.mjs <webkit|chromium> <phone|desktop> [public] [url]
import { webkit, chromium, devices } from 'playwright';
const [eng = 'webkit', form = 'phone', pub = '', url = 'http://100.107.153.41:8096/'] = process.argv.slice(2);
const b = await (eng === 'webkit' ? webkit : chromium).launch(eng === 'chromium' ? { args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] } : {});
const c = await b.newContext(form === 'phone' ? { ...devices['iPhone 15'] } : { viewport: { width: 1440, height: 900 } });
await c.addInitScript(p => { localStorage.clear(); if (p) { const set = () => { if (!document.documentElement) return false; document.documentElement.dataset.public = ''; return true; };
  if (!set()) new MutationObserver((m, o) => { if (set()) o.disconnect(); }).observe(document, { childList: true }); } }, !!pub);
const g = await c.newPage(), probs = [];
let step = 'load';
g.on('pageerror', e => probs.push(`[${step}] PAGE ERROR ${String(e).slice(0, 220)}`));
g.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) probs.push(`[${step}] console ${m.text().slice(0, 200)}`); });
g.on('response', r => { const u = r.url(); if (r.status() >= 400 && u.includes('100.107.153.41')) probs.push(`[${step}] HTTP ${r.status()} ${u.replace(/^https?:\/\/[^/]+/, '').slice(0, 120)}`); });
const wait = ms => g.waitForTimeout(ms);
const tryStep = async (name, fn) => { step = name; try { await fn(); } catch (e) { const m = String(e.message || e); probs.push(`[${name}] STEP FAILED ${m.split('\n')[0].slice(0, 120)}${(m.match(/\n.*intercepts pointer events/) || [''])[0].trim().slice(0, 200).replace(/^/, ' | ')}`); } };
const clickAll = async (sel, each = 600, max = 12) => { const n = Math.min(max, await g.locator(sel).count()); for (let i = 0; i < n; i++) { const l = g.locator(sel).nth(i); if (await l.isVisible()) { await l.click({ timeout: 4000 }); await wait(each); } } return n; };
await g.goto(url); await wait(6000);
{ const ok = g.locator('button', { hasText: 'I understand' }).first(); if (await ok.count() && await ok.isVisible()) { await ok.click(); await wait(800); } }   // public: first-visit card
if (form === 'desktop') { const show = g.locator('#panel-handle button').first(); if (await show.count()) { await show.click(); await wait(1000); } }   // the panel starts folded
const phone = form === 'phone';
const tabSel = phone ? '#tabbar button' : '#tabs button:not([hidden])';
const tabs = await g.locator(tabSel).allInnerTexts();
console.log(eng, form, pub ? 'public' : 'private', 'tabs:', tabs.map(t => t.trim()).join(' | '));
for (const t of tabs) {
  const name = t.trim(); if (!name) continue;
  await tryStep(`tab ${name}`, async () => { await g.locator(tabSel, { hasText: name }).first().click(); await wait(2500); });
  if (/Weather/.test(name)) {
    await tryStep('weather: each layer', async () => { const n = await clickAll('.wx-start-chips button, .wx-layers button', 2500, 8); if (!n) throw new Error('no layer chips'); });
    await tryStep('weather: radar + each window + play', async () => {
      const r = g.locator('.wx-start-chips button, .wx-layers button', { hasText: 'Radar' }).first(); if (await r.count() && await r.isVisible()) { await r.click(); await wait(2500); }
      await clickAll('[data-win]', 2500, 6);
      const play = g.locator(phone ? '#sheet-dock .wx-play' : '#dock .wx-play').first(); if (await play.count() && await play.isVisible()) { await play.click(); await wait(3000); await play.click(); }
    });
  }
  if (/Sun/.test(name)) await tryStep('sun & moon: play the day', async () => { const p = g.locator('.sky-dock [data-play]').first(); if (await p.count() && await p.isVisible()) { await p.click(); await wait(2500); await p.click(); } });
  if (/Resorts/.test(name)) await tryStep('resort page', async () => { const r = g.locator('#rs-list [data-id]').first(); await r.click(); await wait(4000); const back = g.locator('#rs-detail button').first(); if (await back.isVisible()) await back.click(); await wait(800); });
  if (/Ski/.test(name)) await tryStep('ski: first pick', async () => { const p = g.locator('.spot, [data-spot], .pick').first(); if (await p.count() && await p.isVisible()) { await p.click(); await wait(3000); await g.keyboard.press('Escape'); await wait(600); } });
  if (/Activities/.test(name)) await tryStep('activity detail', async () => { await g.locator('#list .item').first().click(); await wait(4000); const back = g.locator('#back'); if (await back.isVisible()) await back.click(); await wait(800); });
  if (/Routes|Plan/.test(name)) await tryStep('create route + cancel', async () => { await (phone ? g.locator('#panel button', { hasText: 'Create route' }).first() : g.locator('#pill-create-route')).click(); await wait(2500); await g.mouse.click(700 / (phone ? 2 : 1), 300); await wait(800); await g.keyboard.press('Escape'); await wait(800); const cancel = g.locator('button[aria-label*="Close the route"], #toolbar button:has-text("Cancel")').first(); if (await cancel.count() && await cancel.isVisible()) await cancel.click(); await wait(800); });
}
// the raised sheet covers the map buttons (by design): put it down first, as a person would
const collapse = async () => { if (!phone) return; for (let i = 0; i < 3; i++) { const d = await g.evaluate(() => ['down', 'peek', 'full'].findIndex(x => document.getElementById('panel').classList.contains(`sheet-${x}`)));
  if (d <= 0) return; await g.locator('#tabbar button[aria-selected=true]').first().click(); await wait(900); } };
await tryStep('layers menu', async () => { await collapse(); await g.locator('#layers-btn').click(); await wait(1200); await clickAll('#settings .tile', 1500, 6); await g.locator('#layers-btn').click({ force: true }); await wait(800); });
await tryStep('search', async () => {
  await collapse();
  if (phone) await g.locator('#search-btn, [aria-label="Search"]').first().click(); else await g.locator('#mini-search').click();
  await wait(900); await g.keyboard.type('stowe', { delay: 30 }); await wait(2000); await g.locator('#places .place').first().click(); await wait(3000);
});
await tryStep('press and hold on the map', async () => { await g.mouse.move(700 / (phone ? 2 : 1), 300); await g.mouse.down(); await wait(900); await g.mouse.up(); await wait(1500); });
await b.close();
const uniq = [...new Set(probs)];
console.log(uniq.length ? uniq.join('\n') : 'no problems');
