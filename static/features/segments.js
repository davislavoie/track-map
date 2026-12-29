// Segments: time yourself on the same stretch every time you pass. A tab with all of them, and a card in an
// activity's panel with how that outing ranked and a way to make a new one from it. Matching is in segments.py.
import { lineChart, loadCss, send } from './stats.js';

const FOOT = new Set(['run', 'hike']);
const CATS = { ride: 'Ride', run: 'Run', hike: 'Hike & walk', ski: 'Ski', water: 'Water', other: 'Other' };

export const ordinal = n => `${n}${n % 100 > 10 && n % 100 < 14 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th'}`;

/** Axis ticks that read well as clock times. */
export function timeTicks(min, max, count = 3) {
  const raw = Math.max(1, max - min) / count;
  const step = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14_400, 28_800, 86_400].find(s => s >= raw) || Math.ceil(raw / 86_400) * 86_400;
  const out = [];
  for (let v = Math.floor(min / step) * step; v < max + step; v += step) out.push(v);
  return out.length > 1 ? out : [out[0], out[0] + step];
}

/** Which point of the track a tap means. px: distance in pixels per point. Where the track passes twice, `after`
    (the chosen start, or -1) decides: the first pass beyond it. Returns null when the tap is too far off. */
export function snap(px, after = -1, reach = 30, slack = 10) {
  let best = Infinity;
  for (const p of px) if (p < best) best = p;
  if (best > reach) return null;
  const passes = []; // closest point of each separate pass near the tap
  let cur = null;
  px.forEach((p, i) => {
    if (p > best + slack) { if (cur != null) passes.push(cur); cur = null; } else if (cur == null || p < px[cur]) cur = i;
  });
  if (cur != null) passes.push(cur);
  return passes.find(i => i > after) ?? passes.at(-1);
}

export function init(ctx) {
  loadCss();
  const { map, state, fmt, esc, num, $, EMPTY, PHONE } = ctx;
  const json = { segments: null, suggestions: null };
  let open = null;        // segment shown in the tab, with its efforts
  let idea = null;        // suggestion being looked at
  let kind = null;        // which type's efforts are listed
  let pick = null;        // {id, start, end, side} while making a new one
  let shown = null;       // coordinates on the map
  let focus = null;       // segment to highlight once the activity we go to has loaded
  let cardFor = null, message = '';

  // ---------------------------------------------------------- on the map
  function draw(coords) {
    shown = coords && coords.length > 1 ? coords : null;
    const src = map.getSource('segment');
    if (!src) return;
    src.setData(shown ? { type: 'FeatureCollection', features: [
      { type: 'Feature', properties: { kind: 'line' }, geometry: { type: 'LineString', coordinates: shown } },
      { type: 'Feature', properties: { kind: 'end' }, geometry: { type: 'Point', coordinates: shown.at(-1) } },
      { type: 'Feature', properties: { kind: 'start' }, geometry: { type: 'Point', coordinates: shown[0] } },
    ] } : EMPTY);
  }
  ctx.onStyle(() => {
    if (map.getSource('segment')) return;
    map.addSource('segment', { type: 'geojson', data: EMPTY });
    const width = (a, b) => ['interpolate', ['linear'], ['zoom'], 8, a, 16, b], layout = { 'line-join': 'round', 'line-cap': 'round' };
    const line = ['==', ['get', 'kind'], 'line'], color = ctx.darkBase() ? '#ffffff' : '#191919';
    map.addLayer({ id: 'segment-casing', type: 'line', source: 'segment', filter: line, layout, paint: { 'line-color': ctx.darkBase() ? '#0b0b0b' : '#ffffff', 'line-width': width(8, 13) } });
    map.addLayer({ id: 'segment-line', type: 'line', source: 'segment', filter: line, layout, paint: { 'line-color': color, 'line-width': width(4, 6) } });
    map.addLayer({ id: 'segment-ends', type: 'circle', source: 'segment', filter: ['!', line],
      paint: { 'circle-radius': 7, 'circle-color': ['match', ['get', 'kind'], 'start', '#ffffff', '#191919'], 'circle-stroke-color': ['match', ['get', 'kind'], 'start', '#191919', '#ffffff'], 'circle-stroke-width': 3 } });
    draw(shown);
  });
  function fit(coords) {
    const x = coords.map(c => c[0]), y = coords.map(c => c[1]);
    ctx.fitTo([Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)]);
  }

  // ---------------------------------------------------------- words
  const pace = (e, cat) => (FOOT.has(cat) ? `${fmt.pace(e.speed)} ${fmt.paceUnit()}` : `${fmt.speed(e.speed)} ${fmt.speedUnit()}`);
  const short = t => new Date(t * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: '2-digit' });
  const shape = s => [fmt.dist(s.length), s.gain != null && s.gain >= 5 && `${fmt.elev(s.gain)} up`, s.loss != null && s.loss >= 5 && `${fmt.elev(s.loss)} down`].filter(Boolean).join(' · ');
  const rank = e => (e.rank === 1 ? (e.of === 1 ? 'Only time' : `Best of ${e.of}`) : `${ordinal(e.rank)} of ${e.of}`);
  const times = n => `${n} ${n === 1 ? 'time' : 'times'}`;

  // ---------------------------------------------------------- the tab
  const el = ctx.addTab({ id: 'segments', label: 'Segments',
    onShow() { if (PHONE.matches) ctx.setSheet('half'); render(); load(); if (open) draw(open.coords); },
    onHide() { draw(null); idea = null; } });
  const visible = () => !el.hidden;

  async function load() {
    try {
      json.segments = (await ctx.json('api/segments')).segments;
      json.suggestions = await ctx.json('api/segments/suggestions');
      message = '';
      if (open) open = await ctx.json(`api/segments/${open.id}`).catch(() => null);
    } catch (e) { message = `Segments aren't available right now (${e.message}).`; }
    if (visible() && !el.contains(document.activeElement?.closest('input'))) render();
    if (visible() && (!json.suggestions?.ready || message)) setTimeout(() => visible() && !open && !idea && load(), 4000);
  }

  function render() {
    if (open) return renderOne();
    if (idea) return renderIdea();
    const list = json.segments, ideas = json.suggestions;
    el.innerHTML = `${message ? `<p class="st-note" role="alert">${esc(message)}</p>` : ''}
      ${!list ? '<p class="empty">Loading…</p>' : list.length ? `<ol class="sg-list">${list.map(s => `<li><button class="item" data-segment="${s.id}" style="--c:var(--c-${s.category})">
        <span class="bar"></span><span class="name">${esc(s.name)}</span><span class="when">${s.best ? fmt.clock(s.best.elapsed) : '–'}</span>
        <span class="sub">${shape(s)} · ${times(s.efforts)}</span></button></li>`).join('')}</ol>`
        : '<p class="st-note">No segments yet. Open an activity and choose “New segment” to time a stretch of it on every outing, or start from a climb below.</p>'}
      ${ideas?.items.length ? `<div class="st-card"><div class="card-head"><h3>Climbs you repeat</h3></div><ol class="sg-list">${ideas.items.map((s, i) => `<li>
        <button class="item" data-idea="${i}" style="--c:var(--c-${s.category})"><span class="bar"></span><span class="name">${fmt.elev(s.gain)} in ${fmt.dist(s.length)}</span>
        <span class="when">${s.outings} outings</span><span class="sub">As on ${esc(s.from)}</span></button></li>`).join('')}</ol></div>`
        : list && ideas && !ideas.ready ? '<p class="st-note">Looking for climbs you repeat…</p>' : ''}`;
  }

  const back = '<button class="back" data-back><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M15 5l-7 7 7 7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>All segments</button>';

  function renderIdea() {
    el.innerHTML = `${back}<h2>Repeated climb</h2><p class="st-note">${fmt.dist(idea.length)} · ${fmt.elev(idea.gain)} up · on ${idea.outings} outings, ${times(idea.efforts)} in all</p>
      <form class="sg-form" data-form="idea"><label>Name<input type="text" name="name" maxlength="80" required value="${esc(`Climb on ${idea.from}`.slice(0, 80))}"></label>
      <div class="sg-buttons"><button class="action">Save as a segment</button></div><p class="st-note" role="alert"></p></form>`;
  }

  function renderOne() {
    const s = open, kinds = [...new Set(s.list.map(e => e.category))];
    if (!kinds.includes(kind)) kind = kinds.includes(s.category) ? s.category : kinds[0];
    const list = s.list.filter(e => e.category === kind), best = list[0], last = [...list].sort((a, b) => b.start - a.start)[0];
    const climbs = s.gain >= 50;
    const rate = e => `${num(s.gain * (state.units === 'imperial' ? 3.28084 : 1) / e.elapsed * 3600)} ${fmt.elevUnit()}/h`;
    el.innerHTML = `${back}<h2>${esc(s.name)}</h2><p class="st-note">${shape(s)}</p>
      ${kinds.length > 1 ? `<div class="chips">${kinds.map(k => `<button class="chip" data-kind="${k}" aria-pressed="${k === kind}" style="--c:var(--c-${k})"><span class="dot"></span>${esc(CATS[k])}<span class="n">${s.list.filter(e => e.category === k).length}</span></button>`).join('')}</div>` : ''}
      ${best ? `<dl class="st-tiles"><div><dt>Best</dt><dd>${fmt.clock(best.elapsed)}</dd><small>${fmt.date(best.start)} · ${pace(best, kind)}${climbs ? ` · ${rate(best)}` : ''}</small></div>
        <div><dt>Latest</dt><dd>${fmt.clock(last.elapsed)}</dd><small>${fmt.date(last.start)} · ${rank(last)}</small></div></dl>
        ${list.length > 1 ? '<div class="st-card"><div class="card-head"><h3>Over time</h3></div><div id="sg-trend" class="chart"></div></div>' : ''}
        <div class="st-scroll"><table><thead><tr><th>#</th><th>Date</th><th>Time</th><th>${FOOT.has(kind) ? 'Pace' : 'Speed'}</th><th>Avg HR</th></tr></thead><tbody>${list.map(e => `
        <tr><td class="sg-rank ${e.rank === 1 ? 'best' : ''}">${e.rank}</td><td><button class="st-link" data-open="${esc(e.activity)}" title="${esc(e.name)}">${short(e.start)}</button></td>
        <td>${fmt.clock(e.elapsed)}</td><td>${pace(e, kind)}</td><td>${e.hr ? num(e.hr) : '–'}</td></tr>`).join('')}</tbody></table></div>` : '<p class="st-note">No activity matches this segment any more.</p>'}
      <p class="st-note">Time includes stops. Counted when a track stays within about ${state.units === 'imperial' ? '80 ft' : '25 m'} of the line, in the same direction.</p>
      <div class="sg-buttons"><button class="pill" data-rename>Rename</button><button class="pill" data-delete>Delete</button></div>${message ? `<p class="st-note" role="alert">${esc(message)}</p>` : ''}`;
    if (list.length > 1) trend(list);
  }

  function trend(list) {
    const es = [...list].sort((a, b) => a.start - b.start), ts = es.map(e => e.elapsed), x0 = es[0].start, x1 = es.at(-1).start;
    const color = `var(--c-${kind})`, pad = Math.max(3600, (x1 - x0) * 0.02), long = x1 - x0 > 200 * 86_400;
    const label = t => new Date(t * 1000).toLocaleDateString(undefined, long ? { month: 'short', year: '2-digit' } : { month: 'short', day: 'numeric' });
    lineChart(el.querySelector('#sg-trend'), {
      label: 'Time of each effort by date', series: [{ color, pts: es.map(e => [e.start, e.elapsed]), dots: true }], x: [x0 - pad, x1 + pad],
      ticks: timeTicks(Math.min(...ts), Math.max(...ts)), yFmt: fmt.clock,
      xTicks: (x1 - x0 > 2 * 86_400 ? [x0, (x0 + x1) / 2, x1] : [x0]).map(t => [t, label(t)]),
      tip: v => {
        const e = es.reduce((a, b) => (Math.abs(b.start - v) < Math.abs(a.start - v) ? b : a));
        return { x: e.start, dots: [[e.start, e.elapsed, color]], html: `<b>${fmt.clock(e.elapsed)}</b> · ${fmt.date(e.start)}<br>${rank(e)} · ${pace(e, kind)}${e.hr ? ` · ${num(e.hr)} bpm` : ''}` };
      },
    });
  }

  async function show(id) {
    message = '';
    try { open = await ctx.json(`api/segments/${id}`); } catch (e) { message = e.message; return render(); }
    idea = kind = null;
    ctx.showTab('segments');
    ctx.reveal?.();
    render();
    el.scrollTop = 0;
    draw(open.coords);
    fit(open.coords);
  }

  el.addEventListener('click', async e => {
    const b = e.target.closest('button');
    if (!b) return;
    const d = b.dataset;
    if (d.segment) return show(d.segment);
    if (d.idea) { idea = json.suggestions.items[d.idea]; render(); draw(idea.coords); return fit(idea.coords); }
    if ('back' in d) { open = idea = null; message = ''; draw(null); render(); return load(); }
    if (d.kind) { kind = d.kind; return render(); }
    if (d.open) { focus = open.id; return ctx.navigate(d.open); }
    try {
      if ('rename' in d) {
        const name = prompt('Name of this segment', open.name)?.trim();
        if (name) { open = await send(ctx, 'PATCH', `api/segments/${open.id}`, { name }); render(); }
      } else if ('delete' in d && confirm(`Delete the segment “${open.name}”? Your activities stay as they are.`)) {
        await send(ctx, 'DELETE', `api/segments/${open.id}`);
        open = null; draw(null); render(); load();
      }
    } catch (err) { message = err.message; render(); }
  });
  el.addEventListener('submit', async e => {
    e.preventDefault();
    const { activity_id, start, end } = idea, note = e.target.querySelector('[role="alert"]');
    try {
      const s = await send(ctx, 'POST', 'api/segments', { name: new FormData(e.target).get('name'), activity_id, start, end });
      idea = null;
      show(s.id);
    } catch (err) { note.textContent = `Not saved: ${err.message}`; }
  });

  // ---------------------------------------------------------- the card in an activity's panel
  const card = document.createElement('div');
  card.id = 'd-segments'; card.className = 'card';
  $('d-profile').after(card);
  let efforts = [];

  async function loadCard(id) {
    try { efforts = (await ctx.json(`api/segments/activity/${encodeURIComponent(id)}`)).efforts; } catch { efforts = []; }
    if (state.selected !== id) return;
    renderCard();
    if (focus != null) highlight(focus);
    focus = null;
  }
  async function highlight(id) {
    const s = json.segments?.find(x => x.id === +id) || await ctx.json(`api/segments/${id}`).catch(() => null);
    if (!s || !state.selected || pick) return;
    draw(s.coords);
    card.querySelectorAll('.item').forEach(x => x.classList.toggle('on', +x.dataset.effort === s.id));
  }
  function renderCard() {
    if (pick) return renderPick();
    card.innerHTML = `<div class="card-head"><h3>Segments</h3><button class="pill" data-new>New segment</button></div>
      ${efforts.length ? `<ol class="sg-list">${efforts.map(e => `<li><button class="item" data-effort="${e.segment}"><span class="bar"></span><span class="name">${esc(e.segment_name)}</span>
        <span class="when">${fmt.clock(e.elapsed)}</span><span class="sub"><span class="sg-rank ${e.rank === 1 ? 'best' : ''}">${rank(e)}</span>${e.rank > 1 ? ` · ${fmt.clock(e.elapsed - e.best)} behind your best` : ''} · ${pace(e, e.category)}</span></button></li>`).join('')}</ol>`
        : '<p class="st-note">None of your segments on this one. Make one to time a stretch of it on every outing.</p>'}`;
  }

  function renderPick() {
    const t = state.detail.track, n = t.lon.length;
    const end = (k, label) => `<button type="button" data-side="${k}" aria-pressed="${pick.side === k}">${label}<small>${pick[k] == null ? 'not set' : `${fmt.dist(t.d[pick[k]])} in`}</small></button>`;
    const both = pick.start != null && pick.end != null;
    card.innerHTML = `<div class="card-head"><h3>New segment</h3></div><form class="sg-form">
      <p class="st-note">Tap the track on the map, or the profile above, to set the ${pick.side === 'start' ? '<b>start</b>' : '<b>end</b>'}.</p>
      <div class="sg-ends">${end('start', 'Start')}${end('end', 'End')}</div>
      <label>Fine-tune the start<input type="range" name="start" min="0" max="${n - 1}" value="${pick.start ?? 0}"></label>
      <label>Fine-tune the end<input type="range" name="end" min="0" max="${n - 1}" value="${pick.end ?? n - 1}"></label>
      <p class="st-note" data-sum></p>
      <input type="text" name="name" maxlength="80" required placeholder="Name" aria-label="Name" value="${esc(pick.name)}">
      <div class="sg-buttons"><button class="pill" ${both ? '' : 'disabled'}>Save</button><button type="button" class="pill" data-cancel>Cancel</button></div>
      <p class="st-note" role="alert">${esc(pick.error)}</p></form>`;
    preview();
  }
  function preview() {
    const t = state.detail.track, { start: a, end: b } = pick, sum = card.querySelector('[data-sum]');
    band();
    if (a == null || b == null) {
      draw(null);
      const i = a ?? b;
      map.getSource('cursor')?.setData(i == null ? EMPTY : { type: 'Feature', properties: { category: state.detail.category }, geometry: { type: 'Point', coordinates: [t.lon[i], t.lat[i]] } });
      return;
    }
    map.getSource('cursor')?.setData(EMPTY);
    draw(t.lon.slice(a, b + 1).map((x, i) => [x, t.lat[a + i]]));
    if (sum) sum.textContent = `${fmt.dist(t.d[b] - t.d[a])} · ${fmt.clock(t.t[b] - t.t[a])} this time`;
  }
  /** Shade the chosen part of the profile. Uses drawChart's margins: 38 left, 8 right, 10 top, 20 bottom. */
  function band() {
    const svg = $('d-chart').querySelector('svg');
    svg?.querySelector('.sg-band')?.remove();
    if (!svg || !pick || (pick.start == null && pick.end == null)) return;
    const { width: W, height: H } = svg.viewBox.baseVal, d = state.detail.track.d, X = i => 38 + d[i] / (d.at(-1) || 1) * (W - 46);
    const a = X(pick.start ?? pick.end), b = X(pick.end ?? pick.start), r = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    Object.entries({ class: 'sg-band', x: a, y: 10, width: Math.max(2, b - a), height: H - 30 }).forEach(([k, v]) => r.setAttribute(k, v));
    svg.prepend(r);
  }
  function set(i) {
    pick.error = '';
    pick[pick.side] = i;
    if (pick.start != null && pick.end != null && pick.start > pick.end) [pick.start, pick.end] = [pick.end, pick.start]; // always in the direction travelled
    pick.side = pick.side === 'start' && pick.end == null ? 'end' : pick.side;
    renderPick();
  }
  function stop() { pick = null; draw(null); band(); map.getSource('cursor')?.setData(EMPTY); }

  ctx.onMapClick(e => {
    if (!pick || !state.detail) return false;
    const t = state.detail.track;
    const px = t.lon.map((x, i) => { const p = map.project([x, t.lat[i]]); return Math.hypot(p.x - e.point.x, p.y - e.point.y); });
    const i = snap(px, pick.side === 'end' ? pick.start ?? -1 : -1, PHONE.matches ? 44 : 30);
    if (i == null) { pick.error = 'That is too far from the track.'; renderPick(); } else set(i);
    return true;
  });
  $('d-chart').addEventListener('click', e => {
    const svg = $('d-chart').querySelector('svg');
    if (!pick || !svg) return;
    const r = svg.getBoundingClientRect(), W = svg.viewBox.baseVal.width, d = state.detail.track.d;
    const want = ((e.clientX - r.left) / r.width * W - 38) / (W - 46) * d.at(-1);
    let best = 0;
    d.forEach((v, i) => { if (Math.abs(v - want) < Math.abs(d[best] - want)) best = i; });
    set(best);
  });
  card.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    if ('new' in b.dataset) { pick = { id: state.selected, start: null, end: null, side: 'start', name: '', error: '' }; renderPick(); }
    else if ('cancel' in b.dataset) { stop(); renderCard(); }
    else if (b.dataset.side) { pick.side = b.dataset.side; renderPick(); }
    else if (b.dataset.effort) {
      if (b.classList.contains('on')) show(b.dataset.effort); else highlight(b.dataset.effort); // first tap: on the map, second: its page
    }
  });
  card.addEventListener('input', e => {
    if (!pick) return;
    if (e.target.name === 'name') { pick.name = e.target.value; return; }
    const other = e.target.name === 'start' ? 'end' : 'start', i = +e.target.value, n = state.detail.track.lon.length;
    pick[other] ??= other === 'end' ? n - 1 : 0;
    pick[e.target.name] = e.target.name === 'start' ? Math.min(i, pick.end - 1) : Math.max(i, pick.start + 1);
    card.querySelectorAll('[data-side]').forEach(b => { b.querySelector('small').textContent = `${fmt.dist(state.detail.track.d[pick[b.dataset.side]])} in`; });
    card.querySelector('form .pill').disabled = false;
    preview();
  });
  card.addEventListener('submit', async e => {
    e.preventDefault();
    const { id, start, end, name } = pick;
    try {
      const s = await send(ctx, 'POST', 'api/segments', { name, activity_id: id, start, end });
      json.segments = null;
      if (state.selected !== id) return;
      stop();
      focus = s.id;
      loadCard(id);
    } catch (err) { if (pick) { pick.error = `Not saved: ${err.message}`; renderPick(); } }
  });

  // app.js has no "activity opened" event, but it always rewrites these when one opens, closes or is redrawn.
  new MutationObserver(() => {
    const d = state.detail;
    if (!d) return;
    if (cardFor !== d.id) {
      cardFor = d.id;
      pick = null; efforts = [];
      draw(null);
      renderCard();
      loadCard(d.id);
    } else renderCard(); // units changed
  }).observe($('d-stats'), { childList: true });
  new MutationObserver(() => {
    if (!$('detail-view').hidden || cardFor == null) return;
    cardFor = null;
    pick = null;
    if (!visible()) draw(null);
  }).observe($('detail-view'), { attributes: true, attributeFilter: ['hidden'] });
  new MutationObserver(() => pick && band()).observe($('d-chart'), { childList: true });
  let units = state.units, timer;
  new MutationObserver(() => { if (state.units !== units) { units = state.units; if (visible()) render(); } }).observe($('list'), { childList: true });
  addEventListener('resize', () => { clearTimeout(timer); timer = setTimeout(() => visible() && open && render(), 150); });
}
