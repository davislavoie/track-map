// Ski spot finder: the top of the Ski tab. Places and scores come from /api/spots (app/features/spots.py).
import * as T from './_spots_text.js';
import { snow as snowText, ago } from './_snow_text.js';
import { lineHash, readHash, share } from './_share.js';

// Found lines wear a sunset: gold at the top, plum at the bottom. No track looks like that, and it shows which way is down.
const SUNSET = ['interpolate', ['linear'], ['line-progress'], 0, '#ffc53d', .3, '#f5761a', .65, '#d4386c', 1, '#7a2b8f'];
const MODES = [['today', 'Today'], ['storm', 'Storm'], ['powder', 'Powder'], ['terrain', 'Terrain']];
const LOOKS = [['tree-gaps', 'Tree gaps'], ['terrain-slope', 'Slope angle'], ['land-parking', 'Parking']];   // layers worth a look on one spot
const RATINGS = [['', 'No rating'], ['great', 'Great'], ['good', 'Good'], ['thick', 'Too thick'], ['skip', 'Not worth it']];
const PARTS = { stash: 'Powder stash', cover: 'Cover', fresh: 'New snow', terrain: 'Terrain', near: 'Short walk', shade: 'Shade', shelter: 'Wind shelter' };

export async function init(ctx) {
  const { map, maplibregl, esc, fmt, state } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/spots.css' }));
  const host = document.getElementById('ski-spots');
  if (!host) return console.error('spots: the Ski tab is missing');
  const h = { elev: m => fmt.elev(m), dist: m => fmt.dist(m), snow: cm => snowText(cm, state.units) };
  let filtersOpen = false;
  const want = { mode: 'today', steep: 'any', tree: 'any', drop: 0, walk: 0,  limit: 12,
    ...JSON.parse(localStorage.getItem('spots') || '{}'), limit: 12 };
  if (typeof want.tree !== 'string') want.tree = 'any';   // an older page saved the tree choice as NaN (stored as null)
  if (typeof want.steep !== 'string') want.steep = 'any';
  let data = null, error = null, open = null, asked = 0, markers = [], loadedAt = 0, waiting = false;
  const visible = () => ctx.currentTab() === 'ski';
  let notes = [];              // the own map only: app/features/notes.py
  const modes = ctx.MINE ? [...MODES, ['saved', 'Saved']] : MODES;
  if (!modes.some(([k]) => k === want.mode)) want.mode = 'today';
  const noteOf = s => notes.find(n => n.id === s.id || n.spot.id === s.id);
  const loadNotes = async () => { if (ctx.MINE) notes = await ctx.json('api/notes'); };

  // ------------------------------------------------------------ data
  async function load() {
    const me = ++asked, q = new URLSearchParams({ mode: want.mode, steep: want.steep, tree: want.tree, min_drop: want.drop, max_walk: want.walk, private: true, skied: !!ctx.MINE, avalanche: ctx.MINE || !!want.avalanche,   // always shown; their cards and tags say so
      limit: want.limit });
    { const b = map.getBounds(); q.set('bbox',   // always the map view: zoom out to find more
       [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map(x => x.toFixed(4)).join()); }
    localStorage.setItem('spots', JSON.stringify(want));
    waiting = true; render();
    try {
      if (want.mode === 'saved') await loadNotes();
      const d = want.mode === 'saved' ? { spots: notes.map(n => n.spot), total: notes.length } : await ctx.json(`api/spots?${q}`);
      if (me !== asked) return;
      data = d; error = null; loadedAt = Date.now();
    } catch (e) { if (me !== asked) return; data = null; error = e.message; }
    waiting = false;
    if (!data?.spots.some(s => s.id === open)) open = null;
    render(); draw();
  }

  // ------------------------------------------------------------ map
  const line = s => ({ type: 'Feature', properties: { id: s.id, on: s.id === open ? 1 : 0 }, geometry: { type: 'LineString', coordinates: s.line } });
  ctx.onStyle(() => {
    if (!map.getSource('spots')) map.addSource('spots', { type: 'geojson', lineMetrics: true, data: ctx.EMPTY });
    const layout = { 'line-join': 'round', 'line-cap': 'round' }, w = (a, b) => ['interpolate', ['linear'], ['zoom'], 8, ['case', ['==', ['get', 'on'], 1], a + 1, a], 15, ['case', ['==', ['get', 'on'], 1], b + 3, b]];
    if (!map.getLayer('spots-casing')) map.addLayer({ id: 'spots-casing', type: 'line', source: 'spots', layout, paint: { 'line-color': ctx.darkBase() ? '#17181b' : '#fff', 'line-width': w(4, 9) } });
    if (!map.getLayer('spots-line')) map.addLayer({ id: 'spots-line', type: 'line', source: 'spots', layout, paint: { 'line-gradient': SUNSET, 'line-width': w(2, 5) } });
    draw();
  });
  function draw() {
    const list = visible() && data ? data.spots : [];
    map.getSource('spots')?.setData({ type: 'FeatureCollection', features: list.map(line) });
    markers.forEach(m => m.remove());
    markers = list.map((s, i) => {
      const el = document.createElement('button');
      el.type = 'button'; el.className = 'spot-n spot-marker'; el.textContent = i + 1; el.title = s.name;
      el.addEventListener('click', e => { e.stopPropagation(); ctx.reveal?.(); select(s.id, { scroll: true }); });
      return new maplibregl.Marker({ element: el }).setLngLat(s.line[0]).addTo(map);
    });
  }
  const box = lines => { const x = lines.flat().map(p => p[0]), y = lines.flat().map(p => p[1]); return [Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)]; };
  function select(id, { scroll = false, fly = true } = {}) {
    open = open === id && !scroll ? null : id;
    render(); draw();
    const s = data.spots.find(x => x.id === open);
    if (!s) return;
    if (ctx.PHONE.matches) ctx.setSheet('half');
    if (fly) ctx.fitTo(box([s.line]));
    if (scroll) host.querySelector('.spot.on')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
  let moved = 0;
  map.on('moveend', () => { if (visible() && !open && want.mode !== 'saved') { clearTimeout(moved); moved = setTimeout(() => load(), 500); } });

  // ------------------------------------------------------------ page
  const sel = (k, label, opts) => `<select data-k="${k}" aria-label="${label}">${opts.map(([v, t]) => `<option value="${v}" ${String(want[k]) === String(v) ? 'selected' : ''}>${t}</option>`).join('')}</select>`;

  function state0() { // what the snow allows, before any list of places
    if (want.mode === 'saved') return '';
    const r = data?.readiness;
    if (want.mode === 'powder') return '<div class="spots-note spots-snow">Where wind-blown snow collects and stays soft after a storm: lee slopes just under a ridge, from last winter\'s winds and the terrain. The same places build wind slabs.</div>';
    if (!r || want.mode === 'terrain') return want.mode === 'terrain' ? '<div class="spots-note spots-snow">Ignores the snow: where the hills, trees and walk in look best once there is good cover. Good for scouting.</div>' : '';
    const high = r.depth_high_cm == null ? '' : ` Typical depth on the higher lines: ${h.snow(r.depth_high_cm)}${r.storm_high_cm >= 2 ? `, with ${h.snow(r.storm_high_cm)} forecast in 48 h` : ''}.`;
    const n = want.mode === 'storm' ? r.ready_storm : r.ready, when = want.mode === 'storm' ? 'after the next 48 h' : 'right now';
    const head = n === 0 ? `None of these places has enough snow ${when}.` : n < 150 ? `Only ${n} of ${fmt0(r.all)} places have enough snow ${when}.` : `${fmt0(n)} of ${fmt0(r.all)} places have enough snow ${when}.`;
    return `<div class="spots-note spots-snow"><b>${head}</b>${high}${n < 150 ? ' The list below is the least bad. Try Best terrain to scout for later.' : ''}</div>`;
  }
  const fmt0 = n => n.toLocaleString();

  function profile(s) {
    const e = s.profile.map(p => p[1]), lo = Math.min(...e), hi = Math.max(...e), L = s.profile.at(-1)[0] || 1;
    const pts = s.profile.map(([d, z]) => `${(d / L * 100).toFixed(1)},${(4 + (1 - (z - lo) / (hi - lo || 1)) * 52).toFixed(1)}`).join('L');
    return `<svg class="spot-profile" viewBox="0 0 100 60" preserveAspectRatio="none" role="img" aria-label="Profile from ${h.elev(hi)} down to ${h.elev(lo)}"><path d="M0,60L${pts}L100,60Z"/></svg>`;
  }

  function body(s) {
    const storm = want.mode === 'storm', av = T.avalancheText(s), mid = s.line[s.line.length >> 1];
    const rows = [
      T.isPrivate(s) && ['Private', `<span class="warn">${esc(T.privateWarning(s))}</span>`],
      want.mode !== 'terrain' && s.snow && ['Cover', esc(T.coverText(s.snow.depth_cm, s.forest['5'] || 0, h))],
      want.mode !== 'terrain' && ['New snow', esc(T.freshText(s, storm, h) || 'Unknown right now.')],
      want.mode !== 'terrain' && T.windText(s, storm) && ['Wind', esc(T.windText(s, storm))],
      ['Hazard', `<span class="${['', 'some', 'warn'][av.level]}">${esc(av.text)}</span>`],
      ['Trees', esc(T.treesText(s))],
      ['Slope', `Faces ${esc(T.facing(s.aspect) || 'several ways')}, typically ${Math.round(s.slope[1])}°, steepest tenth over ${Math.round(s.slope[2])}°. ${esc(T.sunText(s))}`],
      ['Land', esc(T.accessText(s)) + (s.natural > .05 ? ' Partly a state natural area: no cutting.' : '')],
      s.trees?.top?.length && ['Species', esc(s.trees.top.map(([n, v]) => `${n} ${Math.round(v * 100)}%`).join(', ')) + ' <small>(share of trunks, from Forest Service plots)</small>'],
      ['Parking', esc(T.walkText(s, h))],
      ['Known?', esc(T.knownText(s, h)) + (s.skied >= .3 ? ' You have skied here.' : s.been >= .3 ? ' One of your other tracks (not logged as skiing) passes along it.' : '')],
    ].filter(Boolean);
    const [lon, lat] = mid, p = T.access(s)?.p;
    return `<div class="spot-body">${profile(s)}<ul>${rows.map(([a, b]) => `<li><span>${a}</span><span>${b}</span></li>`).join('')}</ul>
      <div class="spot-parts" aria-label="What the score is made of">${Object.entries(PARTS).filter(([k]) => s.parts[k] != null).map(([k, t]) => `<span>${t}</span><i style="--v:${Math.round(s.parts[k] * 100)}%" title="${Math.round(s.parts[k] * 100)} of 100"></i>`).join('')}</div>
      <div class="spot-show">Show ${LOOKS.map(([k, t]) => `<button type="button" class="chip" data-look="${k}" aria-pressed="${ctx.isLayerOn(k)}">${t}</button>`).join('')}</div>
      <div class="spot-acts"><button type="button" class="action" data-act="fly">Ski it in 3D</button>${ctx.MINE ? '<button type="button" class="action" data-act="plan">Plan this tour</button>' : ''}<button type="button" class="action" data-act="snow">Full snow report</button><button type="button" class="action" data-act="share">Share</button></div>${ctx.MINE ? noteForm(s) : ''}
      <div class="spots-links"><a href="https://caltopo.com/map.html#ll=${lat},${lon}&z=15" target="_blank" rel="noopener">CalTopo</a>
        ${p ? `<a href="https://www.google.com/maps/dir/?api=1&destination=${p.lat},${p.lon}" target="_blank" rel="noopener">Drive to parking</a>` : ''}
        <a href="https://www.google.com/maps/@${lat},${lon},900m/data=!3m1!1e3" target="_blank" rel="noopener">Satellite photo</a>${ctx.MINE ? '' : '<button type="button" class="link" data-act="report">Report this line</button>'}</div></div>`;
  }

  function noteForm(s) {
    const n = noteOf(s);
    return `<div class="spot-note"><div><label><input type="checkbox" data-note="skied" ${n?.skied ? 'checked' : ''}> Skied it</label>
      <select data-note="rating" aria-label="Your rating">${RATINGS.map(([k, t]) => `<option value="${k}" ${(n?.rating || '') === k ? 'selected' : ''}>${t}</option>`).join('')}</select></div>
      <textarea data-note="note" rows="2" maxlength="2000" placeholder="Your notes" aria-label="Your notes">${esc(n?.note || '')}</textarea>
      ${n ? `${n.gone ? '<small>The finder no longer picks this line; this is how it was when you saved it.</small>' : ''}<button type="button" class="link" data-act="forget">Remove from saved</button>` : '<button type="button" class="link" data-act="save">Save this line</button>'}</div>`;
  }
  async function saveNote(s, el) {
    const f = k => el.querySelector(`[data-note="${k}"]`), n = noteOf(s);
    try {
      const got = await ctx.json(`api/notes/${encodeURIComponent(n?.id ?? s.id)}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ skied: f('skied').checked, rating: f('rating').value, note: f('note').value }) });
      notes = [got, ...notes.filter(x => x.id !== got.id)];
      ctx.toast('Saved');
      const at = document.activeElement?.dataset?.note;
      if (at !== 'note') { render(); if (at) host.querySelector(`[data-note="${at}"]`)?.focus(); }   // not while typing
    } catch (e) { ctx.toast(`Not saved: ${e.message}`); }
  }

  // lines on the same face often share a name (pipeline/spot_names.py): number them only within the list shown, best first
  function numbered(list) {
    const n = new Map(), k = new Map();
    for (const s of list) n.set(s.name, (n.get(s.name) || 0) + 1);
    for (const s of list) { k.set(s.name, (k.get(s.name) || 0) + 1); s.shown = n.get(s.name) > 1 && k.get(s.name) > 1 ? `${s.name} (${k.get(s.name)})` : s.name; }   // the best keeps the plain name
    return list;
  }

  function card(s, i) {
    const on = s.id === open, a = T.access(s), p = a?.p, n = noteOf(s), mark = n && [n.skied && 'Skied', RATINGS.find(([k]) => k && k === n.rating)?.[1]].filter(Boolean).join(' · ');
    return `<div class="spot ${on ? 'on' : ''}" data-id="${esc(s.id)}"><button type="button" class="spot-head" aria-expanded="${on}"><span class="spot-n">${i + 1}</span>
      <span><b>${esc(s.shown || s.name)}</b>${T.avalancheText(s).level === 2 ? '<em class="spot-tag">Avalanche terrain</em>' : ''}${T.isPrivate(s) ? '<em class="spot-tag private">Private land</em>' : ''}${n ? `<em class="spot-tag saved">${mark || 'Saved'}</em>` : ''}<small>${h.elev(s.drop)} down over ${h.dist(s.length)} · ${Math.round(s.slope[1])}° · faces ${esc(T.facing(s.aspect) || 'mixed')}${p ? ` · ${h.dist(p.distance_m)} from parking${a.top ? ' to the top' : ''}` : ''}</small></span>
      <span class="spot-score">${s.score}<small>of 100</small></span></button>${on ? body(s) : ''}</div>`;
  }

  function render() {
    const F = state.units === 'imperial', ft = (m, f) => (F ? f : `${m} m`);
    const nf = ['steep', 'tree'].filter(k => want[k] !== 'any').length + ['drop', 'walk'].filter(k => +want[k]).length;
    host.innerHTML = `<div class="spots${filtersOpen ? ' filters-open' : ''}"><h2>Find a new spot</h2>
      <p class="sub">Ski lines picked out by computer from terrain, tree spacing, land records and the snow. Nobody has checked them on the ground.${ctx.MINE ? '' : ' Beta: Vermont and the White Mountains, where tree spacing is a rougher estimate. Lines mostly on private land are marked: ask the owner before you go. <button type="button" class="link" data-act="about">Safety and sources</button>'}</p>
      <div class="spots-bar"><div class="spots-modes">${modes.map(([k, t]) => `<button type="button" data-mode="${k}" aria-pressed="${want.mode === k}">${t}</button>`).join('')}</div>
        <button type="button" class="spots-filter-btn" data-act="filters" aria-expanded="${filtersOpen}" aria-label="Filters${nf ? `, ${nf} on` : ''}"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/></svg>${nf ? `<i>${nf}</i>` : ''}</button></div>
      <div class="spots-filters">
        ${sel('steep', 'Steepness', [['any', 'Any steepness'], ['mellow', 'Mellow, under 16°'], ['medium', 'Medium, 14–22°'], ['steep', 'Steep, over 20°']])}
        ${sel('tree', 'Trees along the line', [['any', 'Any trees'], ['glade', 'Open hardwoods (glade-like)'], ['maple', 'Maple'], ['birch', 'Birch'], ['beech', 'Beech'], ['conifer', 'Conifers']])}
        ${sel('drop', 'Vertical', [[0, 'Any vertical'], [200, `Over ${ft(200, '650 ft')}`], [300, `Over ${ft(300, '1,000 ft')}`], [450, `Over ${ft(450, '1,500 ft')}`]])}
        ${sel('walk', 'Distance from parking to the bottom of the run', [[0, 'Any walk'], [1609, `Under ${F ? '1 mi' : '1.6 km'}`], [3219, `Under ${F ? '2 mi' : '3.2 km'}`], [4828, `Under ${F ? '3 mi' : '4.8 km'}`]])}
      </div>
      ${ctx.MINE ? '' : `<label class="spots-avy"><input type="checkbox" data-k="avalanche" ${want.avalanche ? 'checked' : ''}> Show avalanche terrain${data?.hidden_avalanche ? ` (${fmt0(data.hidden_avalanche)} hidden here)` : ''}</label>
        ${want.avalanche ? '<div class="spots-note"><b>These lines can kill.</b> Go only with avalanche training, a beacon, shovel and probe, partners, and today\'s forecast. A line without the tag is not a promise that it is safe.</div>' : ''}`}
      ${state0()}
      ${error ? `<div class="spots-note">${esc(error)}.</div>` : !data ? '<p class="sub">Looking…</p>' : data.spots.length ? `
        <p class="sub" aria-live="polite">${waiting ? 'Looking…' : data.shared ? 'The line from your link. Pick a list above for more.' : want.mode === 'saved' ? `${fmt0(data.total)} saved, newest first.` : `${fmt0(data.total)} in this map view. Zoom out for more. Best first.${data.updated ? ` Scored ${ago(data.updated)}.` : ''}`}</p>
        <div class="spots-cards">${numbered(data.spots).map(card).join('')}</div>
        ${want.mode !== 'saved' && data.spots.length === want.limit && want.limit < 60 ? '<button type="button" class="action spots-more">Show more</button>' : ''}` : `<div class="spots-note">${want.mode === 'saved' ? 'Nothing saved yet. Open a ski line and press Save this line.' : 'Nothing matches. Loosen a filter or move the map.'}</div>`}
      </div>`;
  }

  host.addEventListener('click', e => {
    if (e.target.closest('.spots-snow') && !e.target.closest('a, button')) e.target.closest('.spots-snow').classList.toggle('open');   // phone: two lines until tapped
    const b = e.target.closest('button'), id = e.target.closest('.spot')?.dataset.id, s = data?.spots.find(x => x.id === id);
    if (!b) return;
    if (b.dataset.act === 'filters') { filtersOpen = !filtersOpen; render(); return; }   // phone: the filters fold behind a button
    if (b.dataset.look) { const k = b.dataset.look; ctx.setLayer(k, !ctx.isLayerOn(k)); render(); }
    else if (b.dataset.act === 'about') ctx.about?.();
    else if (b.dataset.act === 'report') ctx.about?.(s);
    else if (b.dataset.mode) { want.mode = b.dataset.mode; want.limit = 12; open = null; load(); }
    else if (b.matches('.spots-more')) { want.limit = Math.min(60, want.limit + 12); load(); }
    else if (b.dataset.act === 'snow') ctx.snowReport?.(s.line[s.line.length >> 1][1], s.line[s.line.length >> 1][0], (s.top + s.bottom) / 2, s.name);
    else if (b.dataset.act === 'share') share(ctx, lineHash(s.id), s.name);
    else if (b.dataset.act === 'save') saveNote(s, b.closest('.spot-note'));
    else if (b.dataset.act === 'forget') {
      const n = noteOf(s);
      if (!confirm('Remove this line and your notes on it?')) return;
      ctx.json(`api/notes/${encodeURIComponent(n.id)}`, { method: 'DELETE', headers: { 'Content-Type': 'application/json' } })
        .then(() => { notes = notes.filter(x => x !== n); if (want.mode === 'saved') load(); else render(); }).catch(err => ctx.toast(`Not removed: ${err.message}`));
    }
    else if (b.dataset.act === 'fly') { ctx.fly({ coords: s.line, category: 'ski', bbox: box([s.line]) }); }
    else if (b.dataset.act === 'plan') dispatchEvent(new CustomEvent('trackmap:plan', { detail: { name: s.name, profile: 'ski', points: T.tour(s) } }));
    else if (b.matches('.spot-head')) select(id);
  });
  host.addEventListener('change', e => {
    if (e.target.dataset.note) { const s = data?.spots.find(x => x.id === open); if (s) saveNote(s, e.target.closest('.spot-note')); return; }
    const k = e.target.dataset.k;
    if (!k) return;
    want[k] = e.target.type === 'checkbox' ? e.target.checked : k === 'steep' || k === 'tree' ? e.target.value : +e.target.value;   // steep and tree are words
    want.limit = 12;
    load();
  });
  document.getElementById('units').addEventListener('click', render);
  // the Ski tab belongs to snow.js: follow it by its visibility
  const tabEl = host.closest('section');
  const follow = () => { if (!tabEl.hidden && Date.now() - loadedAt > 10 * 6e4 && !host.contains(document.activeElement)) load(); else draw(); };
  new MutationObserver(follow).observe(tabEl, { attributes: true, attributeFilter: ['hidden'] });
  // a shared link to one line: show it first, whatever the filters say
  async function arrive() {
    const id = readHash(location.hash)?.line;
    if (!id) return;
    const s = await ctx.json(`api/spots/line/${encodeURIComponent(id)}`).catch(e => ctx.toast(e.message));
    if (!s) return;
    ctx.showTab('ski'); ctx.reveal?.();
    asked++; waiting = false; error = null; loadedAt = Date.now();
    data = { spots: [s], total: 1, shared: true };
    open = null;
    select(s.id, { scroll: true });
  }
  addEventListener('hashchange', arrive);
  loadNotes().then(() => notes.length && render()).catch(() => {});
  render();
  if (readHash(location.hash)?.line) arrive(); else follow();
}
