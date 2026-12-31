// Route builder: "Create route" and "My routes" at the top right. Tap the map, or type places; the server
// (app/features/routes.py) snaps the line to trails and measures it. Pure logic is in _routes_logic.js.
import * as L from './_routes_logic.js';

// Surface colors: two families, hard (grey, sand, brown) and what nobody mapped (muted), off-trail in the route's purple
const SURFACE = {
  paved: '#6f7b8a', gravel: '#c9a35b', natural: '#8a5a33', trail: '#4f9d69', track: '#9bbf6a', road: '#aab2bd',
  ferry: '#5aa9d6', off: 'var(--c-route)',
};
const JSON_HEADERS = { 'Content-Type': 'application/json' };
const PACES = { easy: ['Easy', 1.25], normal: ['Normal', 1], fast: ['Fast', 0.8] };

const svg = (d, size = 20) => `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const BIKE = '<circle cx="6" cy="16" r="3.6"/><circle cx="18" cy="16" r="3.6"/><path d="M6 16l3.8-6.500h5.400L12 16H6M9.800 9.500L12 16M18 16l-3.400-8.500';
const ICON = {
  ski: svg('<circle cx="13.500" cy="4.500" r="1.700"/><path d="M12 8.500l-2.500 4 3.800 2.200-1 4M12 8.500l3.200 2.700 2.800-.4M18.500 8.500L17 18M4 20.500l14.500-.5c1.200 0 2-.6 2.300-1.500"/>', 24),
  hike: svg('<path d="M7 4h5.500v6.500l5.500 2.300c1.300.5 2 1.600 2 3V18H4.500c.8-4.500 2.500-8 2.500-14zM4.500 18v2.500H20V18M12.500 7H10M12.500 10H9.800"/>', 24),
  run: svg('<path d="M3.500 9c2 1.200 4 .8 5-1.500l1.300-.8 5 5.300c1.200 1.200 5.700 1 5.700 4.200V18H3.500zM3.500 15h17M11.500 11l1.600-1.200M13.800 13l1.500-1.300"/>', 24),
  road: svg(`${BIKE}h3c1.500 0 1.700 2.200.2 2.200M8 9.500h3"/>`, 24),
  gravel: svg(`${BIKE}h2.500M8 9.500h3"/><path d="M3 22h.01M8 21.800h.01M12 22.200h.01M16.500 21.800h.01M21 22h.01" stroke-width="2.400"/>`, 24),
  mtb: svg(`${BIKE}h2.500M8 9.500h3"/><path d="M2.500 6.500l3-4 2 2.500 1.500-1.500 2 2.500" stroke-width="1.600"/>`, 24),
  create: svg('<path d="M4 20l1-4L16 5l3 3L8 19zM13.500 7.500l3 3M5 4v5M2.500 6.500h5"/>'),
  saved: svg('<path d="M6.500 4h11v16L12 15.800 6.500 20z"/>'),
  next: svg('<path d="M9.500 6l6 6-6 6"/>', 16),
  close: svg('<path d="M6 6l12 12M18 6L6 18"/>'),
  undo: svg('<path d="M8.500 5L4.500 9l4 4M4.500 9H14a5 5 0 0 1 0 10h-4"/>'),
  redo: svg('<path d="M15.500 5l4 4-4 4M19.500 9H10a5 5 0 0 0 0 10h4"/>'),
  reverse: svg('<path d="M4 8.500h15M15.500 5L19 8.500 15.500 12M20 15.500H5M8.500 12L5 15.500 8.500 19"/>'),
  back: svg('<circle cx="5.500" cy="18.500" r="2"/><path d="M8 17.500c4-1 1-9 7-11h4M16.500 3.500l3 3-3 3M10.500 20c6-1 4-6 9-7"/>'),
  loop: svg('<path d="M19.500 12a7.500 7.500 0 1 1-2.500-5.600M17.500 2.500v4h-4"/><circle cx="19.500" cy="12" r="1" fill="currentColor"/>'),
  clear: svg('<path d="M5 7h14M9.500 7V4.500h5V7M7 7l.8 12.500h8.400L17 7M10.300 10.500v5.500M13.700 10.500v5.500"/>'),
  locate: svg('<circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="1.600" fill="currentColor"/><path d="M12 2.500V6M12 18v3.500M2.500 12H6M18 12h3.500"/>'),
  pick: svg('<path d="M12 20.500c-.6-.7-6-7-6-11a6 6 0 0 1 12 0c0 4-5.400 10.300-6 11zM12 7v5M9.500 9.500h5"/>'),
  add: svg('<path d="M12 5.500v13M5.500 12h13"/>', 16),
  grip: svg('<path d="M9 7h.01M15 7h.01M9 12h.01M15 12h.01M9 17h.01M15 17h.01" stroke-width="2.800"/>'),
  trails: svg('<path d="M5 20.500c2.500-3.500 9-2 10-6s-7-3-6-7c.6-2.400 4-3 9.500-4"/>', 18),
  straight: svg('<path d="M6.500 17.500l11-11" stroke-dasharray="3 3.500"/><circle cx="5" cy="19" r="1.800"/><circle cx="19" cy="5" r="1.800"/>', 18),
  up: svg('<path d="M6 15l6-6 6 6"/>', 16),
  more: svg('<path d="M6 12h.01M12 12h.01M18 12h.01" stroke-width="3"/>'),
  import: svg('<path d="M12 4v11M7.500 10.500L12 15l4.500-4.500M5 19.500h14"/>', 18),
};

export async function init(ctx) {
  const { map, maplibregl, state, fmt, esc, num, EMPTY, PHONE, $ } = ctx;
  await new Promise(done => {   // the route color comes from here, so wait for it
    const l = document.createElement('link');
    l.rel = 'stylesheet'; l.href = 'features/routes.css'; l.onload = l.onerror = done;
    document.head.append(l);
  });

  let saved = [];            // list of saved routes
  let edit = null;           // {id, name, profile, hist, savedAs} while a route is open
  let plan = null;           // the server's answer for the points; while busy, for the points before the last change
  let view = 'list';         // what the Plan page shows: 'build' or 'list'
  let cameFrom = 'home';
  let mode = false;          // new points are off-trail
  let lastEnd = null;        // an end chosen before there is a start
  let picking = null;        // 'start' or 'end': the next tap on the map sets it
  let busy = false, error = '', call = null, drag = null, quietUntil = 0;
  let pace = PACES[localStorage.getItem('plan-pace')] ? localStorage.getItem('plan-pace') : 'normal';
  let showMarks = localStorage.getItem('plan-marks') !== '0';
  let openChart = localStorage.getItem('plan-chart') === '1';
  let stepShown = 0;         // miles or kilometres between the markers on the map now
  const legs = new Map();    // legs already routed: L.learn, L.recall

  const points = () => edit.hist.now.points;
  const profile = () => edit.hist.now.profile;
  const onPage = () => ctx.currentTab() === 'plan';
  const active = () => !!edit && view === 'build' && onPage();
  const fingerprint = () => JSON.stringify([edit.name.trim(), profile(), points()]);
  const dirty = () => !!edit && points().length > 0 && fingerprint() !== edit.savedAs;
  const server = (url, method, body, opts) => ctx.json(url, { method, headers: JSON_HEADERS, body: body && JSON.stringify(body), ...opts });
  // The public map stores nothing for visitors: My routes lives in this browser (localStorage), and the server only plans, imports
  // and writes files (routes.py). The calls below look the same either way.
  const LOCAL = !ctx.MINE, HOME = ctx.MINE ? 'activities' : 'ski', KEY = 'routes-local', MAX_LOCAL = 100;
  const shelf = { all: () => { try { return JSON.parse(localStorage.getItem(KEY) || '[]'); } catch { return []; } }, put: rs => localStorage.setItem(KEY, JSON.stringify(rs)) };
  const outline = plan => {   // what the list needs, like the server's: a light line, the totals, the box
    const t = plan.track, step = Math.max(1, Math.ceil(t.lon.length / 300));
    return { line: t.lon.filter((_, i) => i % step === 0 || i === t.lon.length - 1).map((x, i) => [+x.toFixed(5), +t.lat[Math.min(i * step, t.lat.length - 1)].toFixed(5)]),
      stats: { distance: plan.stats.distance, gain: plan.stats.gain, time: plan.stats.time }, bbox: plan.bbox };
  };
  const entryOf = r => ({ id: r.id, name: r.name, profile: r.profile, created: r.created, updated: r.updated, line: r.line, stats: r.stats, bbox: r.bbox });
  // 32 hex digits like the server's ids; randomUUID exists only on https pages, getRandomValues everywhere
  const newId = () => [...crypto.getRandomValues(new Uint8Array(16))].map(b => b.toString(16).padStart(2, '0')).join('');
  async function local(url, method, body) {
    const m = url.match(/^api\/routes(?:\/([0-9a-f]{32}))?(?:\/(restore|duplicate))?$/);
    if (!m) return undefined;
    const [, id, act] = m, all = shelf.all(), at = all.findIndex(r => r.id === id), now = Date.now() / 1000;
    const planned = async (profile, pts) => server('api/routes/plan', 'POST', { profile, points: pts });
    const full = async r => ({ ...entryOf(r), points: r.points, plan: await planned(r.profile, r.points) });
    const add = async (name, profile, pts) => {
      if (all.filter(r => !r.deleted).length >= MAX_LOCAL) throw new Error(`There are already ${MAX_LOCAL} saved routes in this browser: delete some first`);
      const plan = await planned(profile, pts), r = { id: newId(), name, profile, points: pts, created: now, updated: now, ...outline(plan) };
      shelf.put([r, ...all]);
      return { ...entryOf(r), points: pts, plan };
    };
    if (id && at < 0) throw new Error('No such route');
    if (!id && method === 'GET') return all.filter(r => !r.deleted).sort((a, b) => b.updated - a.updated).map(entryOf);
    if (!id && method === 'POST') return add(body.name, body.profile, body.points);
    const r = all[at];
    if (act === 'duplicate') return add(`${r.name.slice(0, 93)} (copy)`, r.profile, r.points);
    if (act === 'restore') { delete r.deleted; shelf.put(all); return entryOf(r); }
    if (method === 'GET') return full(r);
    if (method === 'DELETE') { r.deleted = now; shelf.put(all.filter(x => !x.deleted || x.deleted > now - 30 * 86400)); return { deleted: id }; }
    if (method === 'PUT') {
      Object.assign(r, body.name ? { name: body.name } : {}, body.profile ? { profile: body.profile } : {}, body.points ? { points: body.points } : {}, { updated: now });
      const plan = await planned(r.profile, r.points);
      Object.assign(r, outline(plan)); shelf.put(all);
      return { ...entryOf(r), points: r.points, plan };
    }
    return undefined;
  }
  const send = async (url, method = 'GET', body, opts) => {
    if (LOCAL) { const got = await local(url, method, body); if (got !== undefined) return got; }
    return server(url, method === 'GET' ? undefined : method, body, opts);
  };
  const unitM = () => (state.units === 'imperial' ? 1609.344 : 1000);
  const sportOf = k => L.PROFILES.find(p => p.key === k)?.label || '';
  const point = (lat, lon, more) => ({ lat: +lat.toFixed(6), lon: +lon.toFixed(6), ...more });

  const el = ctx.addTab({ id: 'plan', label: 'Routes', onShow: () => { if (!edit) view = 'list'; sync(); if (view === 'list') refreshList(); }, onHide: () => { picking = null; menu.remove(); sync(); } });
  el.innerHTML = '<div id="rt-build" hidden></div><div id="rt-mine" hidden></div>';
  const build = el.querySelector('#rt-build'), mine = el.querySelector('#rt-mine');

  // ------------------------------------------------------------ messages
  const toastEl = Object.assign(document.createElement('div'), { className: 'rt-toast', hidden: true });
  toastEl.setAttribute('role', 'status');
  const askEl = Object.assign(document.createElement('dialog'), { className: 'rt-ask' });
  document.body.append(toastEl, askEl);
  let toastTimer = 0;
  function toast(text, action, run, ms = action ? 10000 : 5000) {
    clearTimeout(toastTimer);
    toastEl.innerHTML = `<span>${esc(text)}</span>${action ? `<button type="button">${esc(action)}</button>` : ''}`;
    if (action) toastEl.querySelector('button').onclick = () => { toastEl.hidden = true; run(); };
    toastEl.hidden = false;
    toastTimer = setTimeout(() => { toastEl.hidden = true; }, ms);
  }
  /** Unsaved changes: save, throw away or stay. Resolves to true when it is fine to go on. */
  function mayLeave() {
    if (!dirty() || points().length < 2) return Promise.resolve(true);
    return new Promise(done => {
      askEl.innerHTML = `<h2>Save this route first?</h2><p>${edit.id ? `“${esc(edit.name)}” has changes that aren't saved.` : "It isn't in My routes yet."}</p>
        <form method="dialog"><button value="save" class="rt-primary" autofocus>Save</button><button value="drop">Discard</button><button value="">Keep editing</button></form>`;
      askEl.returnValue = '';
      askEl.onclose = async () => done(askEl.returnValue === 'drop' || (askEl.returnValue === 'save' && !!await save({ quiet: true })));
      askEl.showModal();
    });
  }

  // ------------------------------------------------------------ opening and closing
  function start(route, id = null) {
    edit = { id, name: route.name || '', hist: L.history({ profile: route.profile, points: route.points }), savedAs: null };
    error = ''; lastEnd = null; picking = null;
    mode = !!route.points.at(-1)?.straight && route.points.length < 20;
  }
  function open(route, { id = null, savedAs = false, plan: ready = null, fit = true } = {}) {
    cameFrom = onPage() && view === 'list' ? 'list' : 'home';
    call?.abort(); busy = false;
    start(route, id);
    if (savedAs) edit.savedAs = fingerprint();
    plan = ready;
    if (plan) L.learn(legs, profile(), points(), plan);
    view = 'build';
    ctx.showTab('plan');
    if (ctx.panelSize?.() === 'hidden') ctx.setPanel('normal');
    if (PHONE.matches) ctx.setSheet('peek');
    sync();
    if (plan) { keepDraft(); changed(); } else replan();
    el.scrollTop = 0;
    if (fit && route.points.length) look(plan?.bbox);
  }
  /** Bring the route into view. */
  function look(box) {
    const p = points(), x = p.map(q => q.lon), y = p.map(q => q.lat);
    if (p.length) ctx.fitTo(p.length < 2 ? [x[0] - 0.012, y[0] - 0.009, x[0] + 0.012, y[0] + 0.009] : box || [Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)]);
  }
  const blank = () => ({ name: '', profile: L.PROFILES.some(p => p.key === localStorage.getItem('plan-profile')) ? localStorage.getItem('plan-profile') : 'hike', points: [] });
  function create() {
    if (!dirty()) return open(blank());
    view = 'build'; cameFrom = 'home';       // an unfinished one is waiting: go on with it
    ctx.showTab('plan');
    if (PHONE.matches) ctx.setSheet('peek');
    sync(); look(plan?.bbox);
    toast('This is the route you were working on.', 'Start a new one', async () => await mayLeave() && open(blank()));
  }
  function drop() {
    call?.abort();
    edit = plan = null; error = ''; busy = false; lastEnd = picking = null;
    menu.remove(); keepDraft(); draw();
  }
  async function close() {
    if (!await mayLeave()) return;
    drop();
    if (cameFrom === 'list') return myRoutes();
    view = 'list';
    ctx.showTab(HOME);
    if (PHONE.matches) ctx.setSheet('peek');
  }
  function myRoutes() {
    view = 'list'; picking = null; menu.remove();
    ctx.showTab('plan');
    if (ctx.panelSize?.() === 'hidden') ctx.setPanel('normal');
    if (PHONE.matches) ctx.setSheet('half');
    el.scrollTop = 0;
    sync(); refreshList();
  }
  async function openSaved(id) {
    if (edit?.id === id && view === 'list' && dirty()) { view = 'build'; cameFrom = 'list'; sync(); return look(plan?.bbox); }
    if (!await mayLeave()) return;
    try {
      const r = await send(`api/routes/${id}`);
      open(r, { id, savedAs: true, plan: r.plan });
    } catch (e) { toast(`Couldn't open that route: ${e.message}`); }
  }
  async function refreshList() {
    try { saved = await send('api/routes', 'GET', undefined, { cache: 'no-cache' }); } catch { return; }
    drawSaved();
    if (onPage() && view === 'list') renderRows();
  }
  function flash(msg) { error = msg; renderError(); }

  /** Put the frame (pills, toolbar, dock, map behaviour) in line with what is open. */
  function sync() {
    const on = active();
    build.hidden = view !== 'build'; mine.hidden = view !== 'list';
    document.body.classList.toggle('rt-building', on);
    ctx.setToolbar?.(on ? bar : null);
    ctx.setDock?.(on ? dock : null, 'routes');
    setHits(); draw(); drawSaved();
    if (!onPage()) return;
    if (view === 'build') renderBuild(); else renderList();
  }

  // The route being worked on survives a reload (on this device only)
  function keepDraft() {
    if (dirty()) localStorage.setItem('plan-draft', JSON.stringify({ id: edit.id, name: edit.name, profile: profile(), points: points() }));
    else localStorage.removeItem('plan-draft');
  }

  // ------------------------------------------------------------ editing
  function change(next) {
    if (next.length > L.MAX_POINTS) return flash(`A route can have up to ${L.MAX_POINTS} points.`);
    edit.hist = L.push(edit.hist, { profile: profile(), points: next });
    replan();
  }
  function setProfile(p) {
    localStorage.setItem('plan-profile', p);
    if (p === profile()) return;
    edit.hist = L.push(edit.hist, { profile: p, points: points() });
    replan();
  }
  function step(fn) {
    const h = fn(edit.hist);
    if (h !== edit.hist) { edit.hist = h; replan(); }
  }
  /** A new start or end. With no start yet, an end waits for one. */
  function setEnd(which, p) {
    const pts = points();
    picking = null;
    if (which === 'start') {
      if (!pts.length) change(lastEnd ? L.append([p], { ...lastEnd, straight: mode }) : [p]);
      else change(L.move(pts, 0, p));
      lastEnd = null;
    } else if (!pts.length) { lastEnd = p; changed(); } else if (pts.length < 2) change(L.append(pts, { ...p, straight: mode }));
    else change(L.move(pts, pts.length - 1, p));
  }

  let timer = 0, asked = 0;
  /** Points changed: draw what is known at once, and ask the server. Quick changes in a row are asked about once. */
  function replan() {
    call?.abort(); call = null;
    clearTimeout(timer);
    keepDraft();
    error = '';
    if (points().length < 2) { plan = null; busy = false; return changed(); }
    busy = true; changed();
    const wait = performance.now() - asked < 250 ? 140 : 0;
    asked = performance.now();
    timer = setTimeout(ask, wait);
  }
  async function ask() {
    const me = call = new AbortController(), was = { profile: profile(), points: points() };
    try {
      const got = await send('api/routes/plan', 'POST', was, { signal: me.signal });
      if (me !== call) return;
      L.learn(legs, was.profile, was.points, got);
      plan = got;
    } catch (e) {
      if (me !== call || e.name === 'AbortError') return;
      plan = null;
      error = e instanceof TypeError ? "Can't reach the server." : e.message;
    }
    busy = false; changed();
  }
  function changed() { draw(); renderBuild(); }

  async function save({ quiet = false } = {}) {
    const was = edit, named = !!edit.name.trim();
    const body = { name: edit.name.trim() || L.suggestName(points(), profile(), new Date().toLocaleDateString(undefined, { month: 'short', day: 'numeric' })), profile: profile(), points: points() };
    try {
      const r = was.id ? await send(`api/routes/${was.id}`, 'PUT', body) : await send('api/routes', 'POST', body);
      if (edit !== was) return r.id;
      // edits made while saving stay unsaved
      edit.id = r.id; if (!edit.name.trim() || edit.name.trim() === body.name) edit.name = r.name;
      edit.savedAs = JSON.stringify([r.name, r.profile, r.points]);
      if (!dirty()) { call?.abort(); clearTimeout(timer); busy = false; plan = r.plan; L.learn(legs, profile(), points(), plan); }
      error = ''; keepDraft(); changed(); refreshList();
      if (!quiet) toast(named ? 'Saved to My routes' : `Saved as “${r.name}”`, named ? '' : 'Rename', () => { if (PHONE.matches) ctx.setSheet('full'); const i = $('rt-name'); i.scrollIntoView({ block: 'center' }); i.focus(); i.select(); });
      return r.id;
    } catch (e) { flash(`Not saved: ${e.message}`); toast(`Not saved: ${e.message}`); }
  }
  async function fetchFile(id, kind) {
    const a = document.createElement('a');
    if (LOCAL) {   // saved in this browser: the server plans it again and writes the file, keeping nothing
      const r = shelf.all().find(x => x.id === id);
      if (!r) return toast('That route is not in this browser any more');
      const res = await fetch(`api/routes/export.${kind}`, { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ name: r.name, profile: r.profile, points: r.points }) });
      if (!res.ok) return toast(`Couldn't make the file (${res.status})`);
      a.href = URL.createObjectURL(await res.blob());
      a.download = `${r.name.replace(/[^A-Za-z0-9]+/g, '-').replace(/^-|-$/g, '').toLowerCase().slice(0, 60) || 'route'}.${kind}`;
      a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      return;
    }
    a.href = `api/routes/${id}/export.${kind}`; a.download = '';
    a.click();
  }
  async function download(kind) {
    if ((dirty() || !edit.id) && !await save({ quiet: true })) return;
    fetchFile(edit.id, kind);
  }
  async function importFile(file) {
    if (!file || !await mayLeave()) return;
    try {
      open(await send('api/routes/import', 'POST', { gpx: await file.text() }));
    } catch (e) { toast(`Couldn't import ${file.name}: ${e.message}`); }
  }
  async function fromActivity(id) {
    if (!await mayLeave()) return;
    try {
      const d = state.details.get(id) || await ctx.json(`api/activities/${encodeURIComponent(id)}`);
      open({ name: d.name, profile: L.profileFor(d.type, d.category), points: L.fromLine(d.track.lon.map((x, i) => [x, d.track.lat[i]])) });
    } catch (e) { toast(`Couldn't load that activity: ${e.message}`); }
  }

  // Other features hand over a route with: dispatchEvent(new CustomEvent('trackmap:plan', { detail: {name, profile, points} }))
  addEventListener('trackmap:plan', async e => {
    let r;
    try { r = L.clean(e.detail); } catch (err) { console.error('trackmap:plan', err); return; }
    if (await mayLeave()) open(r);
  });

  // ------------------------------------------------------------ map
  const line = coordinates => ({ type: 'LineString', coordinates });
  const dot = coordinates => ({ type: 'Point', coordinates });
  const feature = (geometry, properties = {}) => ({ type: 'Feature', properties, geometry });
  const many = features => ({ type: 'FeatureCollection', features });
  const put = (id, data) => map.getSource(id)?.setData(data);
  const coarse = matchMedia('(pointer: coarse)').matches;
  const raw = p => [p.lon, p.lat];
  /** Where point i is on the line: on the trail once that is known. */
  function at(i) {
    const p = points();
    if (plan?.points[i] && !busy) return plan.points[i].at;
    const a = i > 0 && L.recall(legs, profile(), p[i - 1], p[i]), b = i < p.length - 1 && L.recall(legs, profile(), p[i], p[i + 1]);
    return a?.kind === 'trail' ? a.line.at(-1) : b?.kind === 'trail' ? b.line[0] : raw(p[i]);
  }

  /** The finish: a small checkered flag pattern in a circle. */
  function checkers() {
    const s = 44, c = Object.assign(document.createElement('canvas'), { width: s, height: s }), g = c.getContext('2d', { willReadFrequently: true });
    g.beginPath(); g.arc(s / 2, s / 2, s / 2 - 1, 0, 7); g.fillStyle = '#fff'; g.fill();
    g.beginPath(); g.arc(s / 2, s / 2, s / 2 - 6, 0, 7); g.clip();
    g.fillStyle = '#191919';
    for (let i = 0; i < 4; i++) for (let k = 0; k < 4; k++) if ((i + k) % 2) g.fillRect(6 + i * 8, 6 + k * 8, 8, 8);
    return g.getImageData(0, 0, s, s);
  }

  ctx.onStyle(() => {
    if (map.getSource('rt-line')) return;
    if (!map.hasImage('rt-finish')) map.addImage('rt-finish', checkers(), { pixelRatio: 2 });
    for (const s of ['rt-line', 'rt-live', 'rt-pending', 'rt-marks', 'rt-points', 'rt-cursor']) map.addSource(s, { type: 'geojson', data: EMPTY });
    map.addSource('rt-saved', { type: 'geojson', data: EMPTY, promoteId: 'id' });
    const c = ctx.color('route'), bad = getComputedStyle(document.documentElement).getPropertyValue('--rt-bad').trim() || '#c9302c';
    const round = { 'line-join': 'round', 'line-cap': 'round' }, z = (a, b) => ['interpolate', ['linear'], ['zoom'], 8, a, 16, b];
    const white = ctx.darkBase() ? '#0b0b0b' : '#ffffff', kind = k => ['==', ['get', 'kind'], k], over = ['boolean', ['feature-state', 'hover'], false];
    const add = (id, source, paint, more = {}) => map.addLayer({ id, type: 'line', source, layout: round, paint, ...more });
    add('rt-saved-edge', 'rt-saved', { 'line-color': white, 'line-width': ['case', over, 9, 5], 'line-opacity': .9 });
    add('rt-saved', 'rt-saved', { 'line-color': c, 'line-width': ['case', over, 5.5, 2.5], 'line-opacity': ['case', over, 1, .8] });
    add('rt-saved-hit', 'rt-saved', { 'line-color': '#000', 'line-opacity': .01, 'line-width': coarse ? 28 : 16 });
    for (const s of ['rt-line', 'rt-live']) {
      add(`${s}-shadow`, s, { 'line-color': '#10151c', 'line-opacity': .35, 'line-blur': 4, 'line-width': z(9, 15) });
      add(`${s}-edge`, s, { 'line-color': white, 'line-width': z(7, 11) });
      add(`${s}-trail`, s, { 'line-color': c, 'line-width': z(4, 6.5) }, { filter: kind('trail') });
      add(`${s}-off`, s, { 'line-color': c, 'line-width': z(4, 6.5), 'line-dasharray': [2, 1] }, { filter: kind('off'), layout: {} });
      add(`${s}-bad`, s, { 'line-color': bad, 'line-width': z(4, 6.5), 'line-dasharray': [1, 1] }, { filter: kind('bad'), layout: {} });
    }
    add('rt-pending', 'rt-pending', { 'line-color': c, 'line-width': 3, 'line-opacity': .8, 'line-dasharray': [1.5, 1.5] }, { layout: {} });
    add('rt-hit', 'rt-line', { 'line-color': '#000', 'line-opacity': .01, 'line-width': coarse ? 34 : 18 });
    map.addLayer({ id: 'rt-marks-disc', type: 'circle', source: 'rt-marks', paint: { 'circle-radius': 9.5, 'circle-color': '#ffffff', 'circle-stroke-color': c, 'circle-stroke-width': 1.5 } });
    map.addLayer({
      id: 'rt-marks', type: 'symbol', source: 'rt-marks', paint: { 'text-color': '#2b2c30' },
      layout: { 'text-field': ['to-string', ['get', 'n']], 'text-font': ['Noto Sans Bold'], 'text-size': 11, 'text-allow-overlap': true, 'text-ignore-placement': true },
    });
    const seen = ['step', ['zoom'], ['case', ['get', 'minor'], 0, 1], 14, 1];   // shape points of an imported line: small, and only when zoomed in
    map.addLayer({
      id: 'rt-points', type: 'circle', source: 'rt-points', filter: ['!=', ['get', 'end'], 'finish'],
      paint: {
        'circle-radius': ['case', ['get', 'minor'], 3, ['==', ['get', 'end'], 'start'], 7.5, 6], 'circle-opacity': seen, 'circle-stroke-opacity': seen,
        'circle-color': ['match', ['get', 'end'], 'start', '#1fa94c', '#ffffff'],
        'circle-stroke-width': 3, 'circle-stroke-color': ['match', ['get', 'end'], 'start', '#ffffff', c],
      },
    });
    map.addLayer({ id: 'rt-finish', type: 'symbol', source: 'rt-points', filter: ['==', ['get', 'end'], 'finish'], layout: { 'icon-image': 'rt-finish', 'icon-allow-overlap': true, 'icon-ignore-placement': true } });
    map.addLayer({ id: 'rt-points-hit', type: 'circle', source: 'rt-points', paint: { 'circle-radius': coarse ? 22 : 12, 'circle-opacity': .01 } });
    map.addLayer({ id: 'rt-cursor', type: 'circle', source: 'rt-cursor', paint: { 'circle-radius': 7, 'circle-color': c, 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 3 } });
    stepShown = 0;
    setHits(); draw(); drawSaved();
  });

  /** While building, taps belong to the route: the recorded tracks stop reacting to the mouse. */
  function setHits() {
    if (map.getLayer('tracks-hit')) map.setLayoutProperty('tracks-hit', 'visibility', active() ? 'none' : 'visible');
    map.getCanvas().style.cursor = active() ? 'crosshair' : '';
  }

  function legFeatures() { return plan && !busy
    ? plan.legs.map((g, i) => ({ line: plan.track.lon.slice(g.start, g.end + 1).map((x, k) => [x, plan.track.lat[g.start + k]]), kind: g.problem ? 'bad' : g.straight ? 'off' : 'trail', leg: i + 1 }))
    : points().slice(1).map((p, i) => ({ ...L.recall(legs, profile(), points()[i], p), leg: i + 1 })); }
  function asLines(list) { return many(list.filter(g => g.line.length > 1).map(g => feature(line(g.line), { leg: g.leg, kind: g.kind }))); }

  function draw(without = null) {
    const pts = edit ? points() : [], all = pts.length > 1 ? legFeatures() : [], shown = all.filter(g => !without?.legs.includes(g.leg));
    put('rt-line', asLines(shown.filter(g => g.kind !== 'wait')));
    put('rt-pending', asLines(shown.filter(g => g.kind === 'wait')));
    if (!without) { put('rt-live', EMPTY); put('rt-cursor', EMPTY); }
    const crowded = pts.length > 60, loop = L.isLoop(pts);
    const marks = !active() ? [] : pts.map((p, i) => feature(dot(at(i)), {
      i, end: i === 0 ? 'start' : i === pts.length - 1 ? 'finish' : '',
      minor: crowded && i > 0 && i < pts.length - 1 && p.straight && pts[i + 1].straight,
    })).filter((_, i) => i !== without?.i && !(loop && i === pts.length - 1 && without?.i !== 0));
    if (active() && lastEnd) marks.push(feature(dot(raw(lastEnd)), { i: -1, end: 'finish', minor: false }));
    put('rt-points', many(marks.reverse()));   // start on top
    if (!without) drawMarks(true);
  }
  function drawMarks(force = false) {
    const t = plan?.track, unit = unitM();
    if (!t || !showMarks || !active() || points().length < 2) { if (stepShown || force) put('rt-marks', EMPTY); stepShown = 0; return; }
    const mpp = 40075016.686 * Math.cos(map.getCenter().lat * Math.PI / 180) / (512 * 2 ** map.getZoom()), s = L.markStep(mpp, unit);
    if (s === stepShown && !force) return;
    stepShown = s;
    put('rt-marks', many(L.marks(t, s, unit).map(m => feature(dot(m.at), { n: m.n }))));
  }
  map.on('zoomend', () => drawMarks());
  function drawSaved() {
    const listing = onPage() && view === 'list';
    put('rt-saved', listing || ctx.isLayerOn('planned-routes') ? many(saved.filter(r => r.id !== edit?.id).map(r => feature(line(r.line), { id: r.id }))) : EMPTY);
  }
  ctx.addLayerToggle({ id: 'planned-routes', group: 'Routes', label: 'Planned routes', desc: 'Everything in My routes', tile: ctx.MINE ? 'planned-routes' : undefined, show: drawSaved, hide: drawSaved });
  let hot = null;
  function hover(id, fromMap) {
    if (id === hot || !map.getSource('rt-saved')) return;
    if (hot) map.setFeatureState({ source: 'rt-saved', id: hot }, { hover: false });
    hot = id;
    if (id) map.setFeatureState({ source: 'rt-saved', id }, { hover: true });
    mine.querySelectorAll('.rt-row').forEach(r => r.classList.toggle('on', r.dataset.id === id));
    if (id && fromMap) mine.querySelector(`.rt-row[data-id="${id}"]`)?.scrollIntoView({ block: 'nearest' });
  }

  // ------------------------------------------------------------ tap and drag
  const menu = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 14, maxWidth: '260px', className: 'rt-menu-pop' });
  function showMenu(lngLat, title, items) {
    const box = document.createElement('div');
    box.className = 'rt-menu';
    box.innerHTML = `<b>${esc(title)}</b>`;
    for (const [label, icon, run, danger] of items) {
      const b = document.createElement('button');
      b.type = 'button';
      b.innerHTML = `${icon}${esc(label)}`; if (danger) b.className = 'rt-danger';
      b.addEventListener('click', () => { menu.remove(); run(); });
      box.append(b);
    }
    menu.setLngLat(lngLat).setDOMContent(box).addTo(map);
  }
  const pointName = i => points()[i].name || (i === 0 ? 'Start' : i === points().length - 1 ? 'End' : `Point ${i + 1}`);
  const legItem = i => (points()[i].straight ? ['Follow trails to here', ICON.trails, () => change(L.setLeg(points(), i, false))]
    : ['Go straight to here', ICON.straight, () => change(L.setLeg(points(), i, true))]);
  function pointMenu(i) {
    if (i < 0) return;
    const items = [['Remove point', ICON.clear, () => change(L.remove(points(), i)), true]];
    if (i > 0) items.unshift(legItem(i));
    if (i === 0 && points().length > 1 && !L.isLoop(points())) items.unshift(['Finish here', ICON.loop, () => change(L.closeLoop(points(), mode))]);
    showMenu(at(i), pointName(i), items);
  }
  function legMenu(i, lngLat) {
    const [label, icon, run] = legItem(i);
    showMenu(lngLat, `${pointName(i - 1)} to ${pointName(i)}`, [['Add a point here', ICON.add, () => change(L.insert(points(), i, point(lngLat.lat, lngLat.lng)))],
      [label.startsWith('Follow') ? 'Follow trails on this part' : 'Draw this part straight', icon, run]]);
  }
  const hit = (pt, layer) => (map.getLayer(layer) ? map.queryRenderedFeatures(pt, { layers: [layer] })[0]?.properties : undefined);

  ctx.onMapClick(e => {
    if (onPage() && view === 'list') { const r = hit(e.point, 'rt-saved-hit'); if (r) openSaved(r.id); return !!r; }
    if (!active()) return false;
    if (performance.now() < quietUntil) return true;       // the click that follows a touch already handled
    const here = point(e.lngLat.lat, e.lngLat.wrap().lng);
    if (picking) { setEnd(picking, here); return true; }
    if (menu.isOpen()) { menu.remove(); return true; }
    const p = hit(e.point, 'rt-points-hit');
    if (p) { pointMenu(p.i); return true; }
    const g = hit(e.point, 'rt-hit');
    if (g) { legMenu(g.leg, e.lngLat); return true; }
    if (!points().length) setEnd('start', here); else change(L.append(points(), { ...here, straight: mode }));
    return true;
  });

  // Dragging a point moves it; dragging the line pulls a new point out of it. The two legs beside it are routed while you drag.
  function startDrag(target, pt) {
    menu.remove();
    drag = { ...target, from: pt, moved: false, last: {} };
  }
  const dragged = d => (d.leg ? { pts: L.insert(points(), d.leg, d.to), i: d.leg } : { pts: L.move(points(), d.i, d.to), i: d.i });
  function dragTo(e) {
    if (!drag) return;
    if (!drag.moved) {
      if (Math.hypot(e.point.x - drag.from.x, e.point.y - drag.from.y) < (drag.touch ? 8 : 4)) return;
      drag.moved = true;
      draw({ i: drag.leg ? null : drag.i, legs: drag.leg ? [drag.leg] : [drag.i, drag.i + 1] });
    }
    drag.to = point(e.lngLat.lat, e.lngLat.wrap().lng);
    paintDrag();
    previewDrag(drag);
  }
  function paintDrag() {
    const { pts, i } = dragged(drag), out = [];
    for (const k of [i, i + 1]) {
      if (k < 1 || k >= pts.length) continue;
      const got = L.recall(legs, profile(), pts[k - 1], pts[k]);
      if (got.exact) drag.last[k - i] = got;
      out.push({ ...(got.exact ? got : drag.last[k - i] || { line: [raw(pts[k - 1]), raw(pts[k])], kind: 'wait' }), leg: k });   // keep the last routed one until the next is there
    }
    put('rt-live', asLines(out.filter(g => g.kind !== 'wait')));
    put('rt-pending', asLines(out.filter(g => g.kind === 'wait')));
    put('rt-cursor', feature(dot([drag.to.lon, drag.to.lat])));
  }
  /** One request at a time; when it is back, ask again for where the pointer is by then. */
  async function previewDrag(d) {
    if (d.flying) return;
    const { pts, i } = dragged(d), three = pts.slice(Math.max(0, i - 1), i + 2).map((p, k) => (k ? p : { ...p, straight: false })), p = profile();
    if (three.length < 2 || three.every((q, k) => !k || L.recall(legs, p, three[k - 1], q).exact)) return;
    d.flying = true;
    const asked = d.to;
    try { L.learn(legs, p, three, await send('api/routes/plan', 'POST', { profile: p, points: three })); } catch { /* the drop asks again, and reports */ }
    d.flying = false;
    if (drag !== d) return;
    if (d.to === asked) paintDrag();
    else {
      three.forEach((q, k) => { if (k) { const g = L.recall(legs, p, three[k - 1], q); if (g.exact) d.last[i === 0 ? 1 : k - 1] = g; } });
      paintDrag(); previewDrag(d);
    }
  }
  function endDrag() {
    const d = drag;
    drag = null;
    if (!d?.moved) return d;
    quietUntil = performance.now() + 400;
    change(dragged(d).pts);
    return null;
  }
  function targetAt(pt) {
    const p = hit(pt, 'rt-points-hit');
    if (p) return p.i < 0 ? null : { i: p.i };
    const g = hit(pt, 'rt-hit');
    return g ? { leg: g.leg } : null;
  }
  let touchedAt = -1e9;     // phones send mouse events after a touch too: those are not a second gesture
  map.on('mousedown', e => {
    if (!active() || picking || performance.now() - touchedAt < 1000 || e.originalEvent.button !== 0 || e.originalEvent.ctrlKey) return;
    const t = targetAt(e.point);
    if (!t) return;
    e.preventDefault();      // no panning
    startDrag(t, e.point);
  });
  map.on('mousemove', e => {
    if (onPage() && view === 'list' && !PHONE.matches) { const r = hit(e.point, 'rt-saved-hit'); if (r || hot) hover(r?.id ?? null, true); if (r) map.getCanvas().style.cursor = 'pointer'; return; }
    if (!active()) return;
    if (performance.now() - touchedAt < 1000) return;
    if (drag) { if (e.originalEvent.buttons & 1) dragTo(e); else endDrag(); return; }
    const t = picking ? null : targetAt(e.point);
    map.getCanvas().style.cursor = t ? 'grab' : 'crosshair';
    const i = t?.leg && plan && !busy ? L.nearest(plan.track, e.lngLat) : null;
    if (chart) chart.show(i);
    else if (i != null) put('rt-cursor', feature(dot([plan.track.lon[i], plan.track.lat[i]])));
    else if (ghost) put('rt-cursor', EMPTY);
    ghost = i != null;
  });
  let ghost = false;         // the dot that shows the line can be pulled
  addEventListener('mouseup', () => { if (drag && !drag.touch) endDrag(); });

  // Touch: a point moves at once; the line needs a short press first, so that panning across it still works.
  let press = 0, touchFrom = null;
  map.on('touchstart', e => {
    clearTimeout(press); press = 0; touchedAt = performance.now();
    if (!active() || picking) return;
    if (e.points.length !== 1) { if (drag) { drag = null; map.dragPan.enable(); draw(); } return; }
    const t = targetAt(e.point);
    if (!t) return;
    if (t.leg == null) { e.preventDefault(); startDrag({ ...t, touch: true }, e.point); return; }
    const from = touchFrom = e.point;
    press = setTimeout(() => {
      press = 0;
      map.dragPan.disable();
      navigator.vibrate?.(15);
      startDrag({ ...t, touch: true }, from);
      put('rt-cursor', feature(dot(map.unproject(from).toArray())));
    }, 220);
  });
  map.on('touchmove', e => {
    if (press && Math.hypot(e.point.x - touchFrom.x, e.point.y - touchFrom.y) > 8) { clearTimeout(press); press = 0; }
    if (drag?.touch) { e.preventDefault(); dragTo(e); }
  });
  map.on('touchend', () => {
    clearTimeout(press); press = 0; touchedAt = performance.now();
    if (!drag?.touch) return;
    map.dragPan.enable();
    const tapped = endDrag();
    if (!tapped) return;
    quietUntil = performance.now() + 400;
    put('rt-cursor', EMPTY);
    tapped.leg ? legMenu(tapped.leg, map.unproject(tapped.from)) : pointMenu(tapped.i);
  });
  map.on('touchcancel', () => { clearTimeout(press); press = 0; if (drag) { drag = null; map.dragPan.enable(); draw(); } });

  addEventListener('keydown', e => {
    if (!active() || askEl.open) return;
    if (e.key === 'Escape') { if (drag) { drag = null; draw(); } menu.remove(); if (picking) { picking = null; renderBuild(); } return; }
    if (!(e.ctrlKey || e.metaKey) || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
    const k = e.key.toLowerCase();
    if (k === 'z') { e.preventDefault(); step(e.shiftKey ? L.redo : L.undo); }
    if (k === 'y') { e.preventDefault(); step(L.redo); }
    if (k === 's') { e.preventDefault(); if (canSave()) save(); }
  });

  // ------------------------------------------------------------ toolbar over the map
  const bar = document.createElement('div');
  bar.className = 'rt-toolbar'; bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', 'Route tools');
  bar.innerHTML = [['undo', 'Undo'], ['redo', 'Redo'], [], ['reverse', 'Reverse direction'], ['back', 'Out and back: return the same way'], ['loop', 'Close the loop: route back to the start'], ['clear', 'Clear the route']]
    .map(([a, tip]) => (a ? `<button type="button" data-act="${a}" aria-label="${tip}" data-tip="${tip}">${ICON[a]}</button>` : '<i></i>')).join('')
    + '<button type="button" class="rt-primary" data-act="save">Save</button>';
  const canSave = () => points().length > 1 && (dirty() || !edit.id);
  function renderBar() {
    const n = points().length, loop = L.isLoop(points());
    const off = { undo: !edit.hist.past.length, redo: !edit.hist.future.length, reverse: n < 2, back: n < 2 || n * 2 - 1 > L.MAX_POINTS || loop, loop: n < 2 || loop, clear: !n && !lastEnd, save: !canSave() };
    bar.querySelectorAll('button').forEach(b => { b.disabled = off[b.dataset.act]; });
    bar.lastElementChild.textContent = edit.id && !dirty() ? 'Saved' : 'Save';
  }

  // ------------------------------------------------------------ the numbers
  function stats() {
    const s = plan.stats;
    const out = [
      ['Distance', fmt.dist(s.distance, false), fmt.distUnit()],
      ['Climb', fmt.elev(s.gain, false), fmt.elevUnit()],
      ['Descent', fmt.elev(s.loss, false), fmt.elevUnit()],
      ['Estimated time', s.time == null ? '–' : fmt.dur(Math.round(s.time * PACES[pace][1] / 60) * 60).replace(/ 00s$/, '')],
      ['Steepest', s.steepest == null ? '–' : `${Math.round(s.steepest * 100)}%`, s.steepest == null ? '' : `${Math.round(Math.atan(s.steepest) * 180 / Math.PI)}°`],
    ];
    if (profile() === 'ski' && s.terrain_over30 != null) {
      const ft = state.units === 'imperial';
      out.push(['On 30° or more', ft && s.terrain_over30 * 3.28084 >= 2640 ? fmt.dist(s.terrain_over30, false) : num(Math.round(s.terrain_over30 * (ft ? 3.28084 : 1) / 10) * 10), ft ? (s.terrain_over30 * 3.28084 >= 2640 ? 'mi' : 'ft') : 'm']);
    }
    return out;
  }
  const cells = list => list.map(([k, v, u]) => `<div><dt>${k}</dt><dd>${esc(v)}${u && v !== '–' ? `<small>${esc(u)}</small>` : ''}</dd></div>`).join('');
  const pct = x => (x < 0.01 ? '<1%' : `${Math.round(x * 100)}%`);
  const surfaceBar = () => `<div class="rt-surf" aria-hidden="true">${plan.surfaces.map(s => `<span style="flex:${s.m};background:${SURFACE[s.key]}"></span>`).join('')}</div>`;
  const surfaceKey = full => `<div class="rt-key">${(full ? plan.surfaces : [...plan.surfaces].sort((a, b) => b.m - a.m).slice(0, 2)).map(s => `<span><i style="background:${SURFACE[s.key]}"></i>${pct(s.share)} ${esc(full ? s.label : s.label.split(/[:,]| or /)[0])}${full ? ` <em>${fmt.dist(s.m)}</em>` : ''}</span>`).join('')}</div>`;

  // Along the bottom of the map. On a phone one line of it; the rest is in the sheet.
  const dock = document.createElement('div');
  dock.className = 'rt-dock';
  dock.innerHTML = `<div class="rt-line" aria-live="polite"></div><div class="rt-more" hidden><div class="rt-more-head"></div><div class="chart"></div><div class="rt-foot"></div></div>`;
  const dockLine = dock.firstElementChild, dockMore = dock.lastElementChild;
  function hint() {
    if (picking) return `Tap the map to set the ${picking === 'start' ? 'start' : 'end'}.`;
    if (!points().length) return lastEnd ? 'Now set the start: tap the map or search for a place.' : 'Tap the map to set the start, or search for a place.';
    return points().length < 2 ? 'Tap where to go next.' : '';
  }
  function renderDock() {
    const phone = PHONE.matches, say = hint();
    dock.classList.toggle('rt-busy', busy && !!plan);
    if (say || !plan) dockLine.innerHTML = `<p class="rt-hint">${say || (error ? 'No route yet.' : 'Finding the way…')}</p>`;
    else if (phone) {
      const s = plan.stats;
      dockLine.innerHTML = `<button type="button" class="rt-brief" data-act="sheet">${ICON[profile()]}<b>${fmt.dist(s.distance)}</b><span>${fmt.elev(s.gain)} up</span><span>${stats()[3][1]}</span>${ICON.up}</button>`;
    } else {
      dockLine.innerHTML = `<div class="rt-sport" title="${sportOf(profile())}">${ICON[profile()]}<span>${sportOf(profile())}</span></div><dl>${cells(stats())}</dl>
        <div class="rt-surface"><span>Surface</span>${surfaceBar()}${surfaceKey(false)}</div>
        <button type="button" class="rt-elev" data-act="chart" aria-expanded="${openChart}">${openChart ? 'Hide' : 'Show'} elevation ${ICON.up}</button>`;
    }
    const more = !phone && openChart && !!plan && !say;
    dockMore.hidden = !more;
    if (more) {
      dock.querySelector('.rt-more-head').innerHTML = surfaceKey(true);
      dock.querySelector('.rt-foot').innerHTML = chartNotes();
      drawChart(dock.querySelector('.chart'));
    }
  }

  // ------------------------------------------------------------ elevation profile
  // Colored by the classes of the slope angle layer: for ski tours the ground under the line, otherwise the line itself.
  let chart = null;
  const angles = () => (!plan?.track.e ? null : profile() === 'ski' && plan.track.slope ? plan.track.slope : L.lineAngle(plan.track));
  function chartNotes() {
    const deg = angles(), used = deg ? [...new Set(L.slopeRuns(deg).map(r => r.cls))].sort() : [];
    const label = i => `${L.SLOPES[i][0]}${L.SLOPES[i + 1] ? `–${L.SLOPES[i + 1][0] - 1}°` : '°+'}`;
    return `${used.length ? `<p class="rt-slopes"><b>${profile() === 'ski' ? 'Ground under the line' : 'Steepness of the line'}</b>${used.map(i => `<span><i style="background:${L.SLOPES[i][1]}"></i>${label(i)}</span>`).join('')}</p>` : ''}
      <p class="note">${{ dem: 'Heights from the terrain model, evened out over 50 m.', brouter: 'Heights from the routing data (coarser than the terrain model), evened out over 100 m.' }[plan.elevation]
        || 'Straight legs need the terrain model, which doesn’t cover this place, so climb and time are unknown.'}${profile() === 'ski' ? ' Slopes above and beside the route can avalanche onto it. This is not a safety rating.' : ''}</p>`;
  }
  function drawChart(box) {
    chart = null;
    const t = plan?.track;
    if (!box) return;
    if (!t?.e) { box.innerHTML = '<p class="sub">No elevation data for this route.</p>'; return; }
    const imp = state.units === 'imperial';
    const xOf = d => (imp ? d / 1609.344 : d / 1000), yOf = e => (imp ? e * 3.28084 : e);
    const W = box.clientWidth || 360, H = box.clientHeight || 150, P = { l: 42, r: 8, t: 10, b: 20 };
    let lo = Infinity, hi = -Infinity;
    for (const e of t.e) { lo = Math.min(lo, e); hi = Math.max(hi, e); }
    if (hi - lo < 30) { const add = (30 - hi + lo) / 2; lo = Math.max(0, lo - add); hi += add; }   // flat stays flat
    const x1 = xOf(t.d.at(-1)) || 1, yt = ctx.niceTicks(yOf(lo), yOf(hi), 3), y0 = yt[0], y1 = yt.at(-1);
    const X = v => P.l + v / x1 * (W - P.l - P.r), Y = v => P.t + (1 - (v - y0) / (y1 - y0 || 1)) * (H - P.t - P.b);
    const xy = i => `${X(xOf(t.d[i])).toFixed(1)},${Y(yOf(t.e[i])).toFixed(1)}`;
    const path = L.spread(t.d.length, 900).map((i, k) => `${k ? 'L' : 'M'}${xy(i)}`).join('');
    const under = Y(y0).toFixed(1), c = 'var(--c-route)';
    const steep = L.slopeRuns(angles()).map(({ from, to, cls }) => {
      const idx = L.spread(to - from + 1, 300).map(i => i + from);
      return `<path fill="${L.SLOPES[cls][1]}" d="M${X(xOf(t.d[from])).toFixed(1)},${under}${idx.map(i => `L${xy(i)}`).join('')}L${X(xOf(t.d[to])).toFixed(1)},${under}Z"/>`;
    }).join('');
    const every = ctx.niceTicks(0, x1, PHONE.matches ? 4 : 8).filter(v => v <= x1 + 1e-9);
    box.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Elevation over distance">
        ${yt.map(v => `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${Y(v)}" y2="${Y(v)}"/><text class="tick" x="${P.l - 6}" y="${Y(v) + 4}" text-anchor="end">${num(v)}</text>`).join('')}
        ${every.map((v, i) => `<text class="tick" x="${X(v)}" y="${H - 4}" text-anchor="${i ? 'middle' : 'start'}">${num(v, v % 1 ? (v * 10 % 1 ? 2 : 1) : 0)}${i ? '' : ` ${fmt.distUnit()}`}</text>`).join('')}
        <path class="area" d="${path}L${X(x1).toFixed(1)},${under}L${P.l},${under}Z" fill="${c}"/><g class="rt-steep">${steep}</g><path class="ln" d="${path}" stroke="${c}"/>
        <line class="cross" y1="${P.t}" y2="${H - P.b}" visibility="hidden"/><circle class="dotc" r="5" fill="${c}" visibility="hidden"/>
      </svg><div class="tip" hidden></div>`;
    const svgEl = box.querySelector('svg'), cross = box.querySelector('.cross'), knob = box.querySelector('.dotc'), tip = box.querySelector('.tip'), deg = angles();
    let last = null;
    const show = i => {
      if (i === last) return;
      last = i;
      const vis = i == null ? 'hidden' : 'visible';
      cross.setAttribute('visibility', vis); knob.setAttribute('visibility', vis); tip.hidden = i == null;
      if (i == null) { if (!drag) put('rt-cursor', EMPTY); return; }
      const x = X(xOf(t.d[i]));
      cross.setAttribute('x1', x); cross.setAttribute('x2', x);
      knob.setAttribute('cx', x); knob.setAttribute('cy', Y(yOf(t.e[i])));
      tip.innerHTML = `<b>${fmt.elev(t.e[i])}</b> · ${num(xOf(t.d[i]), 2)} ${fmt.distUnit()} · ${profile() === 'ski' && t.slope ? `${t.slope[i]}° ground` : `${Math.round(Math.tan(deg[i] * Math.PI / 180) * 100)}% steep`}`;
      const r = svgEl.getBoundingClientRect(), half = tip.offsetWidth / 2;
      tip.style.left = `${Math.min(Math.max(half, x / W * r.width), r.width - half)}px`;
      tip.style.top = `${-tip.offsetHeight + 6}px`;
      if (!drag) put('rt-cursor', feature(dot([t.lon[i], t.lat[i]])));
    };
    const from = e => {
      const r = svgEl.getBoundingClientRect(), want = ((e.clientX - r.left) / r.width * W - P.l) / (W - P.l - P.r) * t.d.at(-1);
      let a = 0, b = t.d.length - 1;
      while (b - a > 1) { const m = (a + b) >> 1; t.d[m] < want ? (a = m) : (b = m); }
      show(want - t.d[a] < t.d[b] - want ? a : b);
    };
    box.onpointermove = box.onpointerdown = from;
    box.onpointerleave = box.onpointercancel = () => show(null);
    chart = { show };
  }

  // ------------------------------------------------------------ place search: a field with suggestions under it
  /** Arrow keys, Enter and Escape work; pick({lat, lon, name}) gets the choice. */
  function placeField(input, list, pick) {
    let found = [], on = -1, wait = 0, seq = 0;
    const shut = () => { clearTimeout(wait); seq++; found = []; on = -1; list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); };
    const paint = (none = false) => {
      list.hidden = !found.length && !none;
      input.setAttribute('aria-expanded', String(!!found.length));
      list.innerHTML = none ? '<li class="none">No place found. A coordinate works too.</li>' : found.map((p, i) => `<li role="option" id="${list.id}-${i}" data-i="${i}" aria-selected="${i === on}"><b>${esc(p.name)}</b><span>${esc(p.label)}${p.ele_m != null ? ` · ${esc(fmt.elev(p.ele_m))}` : ''}</span></li>`).join('');
      if (on >= 0) { input.setAttribute('aria-activedescendant', `${list.id}-${on}`); list.children[on].scrollIntoView({ block: 'nearest' }); }
    };
    const choose = p => { shut(); input.blur(); pick(point(p.lat, p.lon, { name: p.name })); if (PHONE.matches) ctx.setSheet('peek'); };
    const run = async q => {
      const me = ++seq, c = map.getCenter();
      let got;
      try { got = (await ctx.json(`api/places?${new URLSearchParams({ q, lat: c.lat.toFixed(4), lon: c.lng.toFixed(4) })}`)).places; } catch { got = []; }
      if (me !== seq) return;
      found = got.slice(0, 6); on = -1; paint(!found.length);
    };
    input.addEventListener('input', () => { clearTimeout(wait); seq++; const q = input.value.trim(); q.length < 2 ? shut() : wait = setTimeout(run, 160, q); });
    input.addEventListener('focus', () => { input.select(); if (PHONE.matches) ctx.setSheet('full'); });
    input.addEventListener('keydown', async e => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        if (!found.length) return;
        e.preventDefault();
        on = (on + (e.key === 'ArrowDown' ? 1 : on < 0 ? 0 : -1) + found.length) % found.length; paint();
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (!found.length && input.value.trim().length > 1) { clearTimeout(wait); await run(input.value.trim()); }
        if (found.length) choose(found[Math.max(0, on)]);
      } else if (e.key === 'Escape') { e.stopPropagation(); shut(); input.blur(); }
    });
    input.addEventListener('blur', () => setTimeout(() => { shut(); if (active()) renderStops(); }, 150));
    list.addEventListener('pointerdown', e => e.preventDefault());     // keep the focus, or the list is gone before the click
    list.addEventListener('click', e => { const li = e.target.closest('[data-i]'); if (li) choose(found[+li.dataset.i]); });
  }

  // ------------------------------------------------------------ panel: build your route
  const field = (which, label) => `
    <div class="rt-stop" data-stop="${which}"><i class="rt-mark ${which}"></i>
      <div class="rt-field"><input type="text" id="rt-${which}" placeholder="${label}" aria-label="${label}" role="combobox" aria-expanded="false" aria-autocomplete="list" aria-controls="rt-${which}-list" autocomplete="off" spellcheck="false" enterkeyhint="search"></div>
      <button type="button" class="rt-icon" data-locate="${which}" title="Use my location" aria-label="${label}: use my location">${ICON.locate}</button>
      <button type="button" class="rt-icon" data-pick="${which}" title="Pick on the map" aria-label="${label}: pick on the map" aria-pressed="false">${ICON.pick}</button>
      <ul class="rt-found" id="rt-${which}-list" role="listbox" aria-label="Places" hidden></ul></div>`;
  build.innerHTML = `
    <header class="rt-head"><h1>Build your route</h1><button type="button" class="rt-icon" data-act="close" aria-label="Close the route" title="Close">${ICON.close}</button></header>
    <div class="rt-sports" role="radiogroup" aria-label="Sport">${L.PROFILES.map(p => `<button type="button" role="radio" data-profile="${p.key}" title="${p.label}">${ICON[p.key]}<span>${p.label}</span></button>`).join('')}</div>
    <div class="rt-stops">${field('start', 'Start')}<ol class="rt-way" id="rt-way"></ol>${field('end', 'End')}
      <div class="rt-stop rt-add"><i class="rt-mark add">${ICON.add}</i><div class="rt-field"><input type="text" id="rt-via" placeholder="Add a stop on the way" aria-label="Add a stop on the way" role="combobox" aria-expanded="false" aria-autocomplete="list" aria-controls="rt-via-list" autocomplete="off" spellcheck="false" enterkeyhint="search"></div>
        <ul class="rt-found" id="rt-via-list" role="listbox" aria-label="Places" hidden></ul></div></div>
    <div id="rt-error"></div>
    <div id="rt-phone"></div>
    <section class="rt-group"><h3>Routing</h3>
      <div class="rt-mode" role="radiogroup" aria-label="New points">
        <button type="button" role="radio" data-mode="0">${ICON.trails}Follow trails and roads</button><button type="button" role="radio" data-mode="1">${ICON.straight}Draw straight</button></div>
      <p class="note">For the points you add next. Tap a point or the line to change one part. Trails and roads mapped as private are left out.</p>
      <button type="button" class="rt-wide" data-act="snap" id="rt-snap">${ICON.trails}Snap this line to trails</button>
      <label class="rt-row2"><span>Pace</span><select id="rt-pace">${Object.entries(PACES).map(([k, [label, f]]) => `<option value="${k}" ${k === pace ? 'selected' : ''}>${label}${f === 1 ? '' : ` (time × ${f})`}</option>`).join('')}</select></label>
      <label class="rt-row2"><span>Distance markers</span><input type="checkbox" role="switch" id="rt-marks" ${showMarks ? 'checked' : ''}></label>
      <details><summary>How the time is estimated</summary><p id="rt-method"></p></details></section>
    <section class="rt-group"><h3>Name and files</h3>
      <input type="text" id="rt-name" maxlength="100" placeholder="Route name" aria-label="Route name">
      <div class="rt-acts"><button type="button" data-act="gpx">GPX</button><button type="button" data-act="tcx">TCX</button><button type="button" data-act="duplicate" id="rt-dup">Duplicate</button></div>
      <details><summary>Put it on a Garmin watch</summary><ol>
        <li>Download the GPX here (it saves the route first).</li>
        <li>On a computer open connect.garmin.com, then Training &amp; Planning, Courses, Import, and choose the file.</li>
        <li>Pick the course type, save it, then Send to Device and sync the watch.</li></ol>
        <p>The TCX holds the same line plus the estimated times at normal pace, for the watch's pace partner.</p></details></section>
    <p class="note">Trails © OpenStreetMap contributors, routed by BRouter. A mapped trail may be closed, private or gone.</p>`;
  placeField($('rt-start'), $('rt-start-list'), p => { setEnd('start', p); look(); });
  placeField($('rt-end'), $('rt-end-list'), p => { setEnd('end', p); look(); });
  placeField($('rt-via'), $('rt-via-list'), p => {
    const pts = points();
    $('rt-via').value = '';
    if (!pts.length) setEnd('start', p); else change(pts.length < 2 ? L.append(pts, { ...p, straight: mode }) : L.insert(pts, L.bestSlot(pts, p), p));
    look();
  });

  function renderBuild() {
    if (!active()) return;
    renderBar(); renderDock(); renderStops(); renderError();
    build.querySelectorAll('[data-profile]').forEach(b => b.setAttribute('aria-checked', b.dataset.profile === profile()));
    build.querySelectorAll('[data-mode]').forEach(b => b.setAttribute('aria-checked', (b.dataset.mode === '1') === mode));
    const n = points().length, name = $('rt-name');
    if (document.activeElement !== name) name.value = edit.name;
    $('rt-snap').hidden = !(n > 10 && points().filter(p => p.straight).length > n / 2);
    $('rt-dup').hidden = !edit.id;
    build.querySelectorAll('[data-act="gpx"], [data-act="tcx"]').forEach(b => { b.disabled = n < 2; });
    if (plan) $('rt-method').textContent = plan.time_method;
    const box = $('rt-phone');
    if (!PHONE.matches || !plan || n < 2) { box.innerHTML = ''; return; }
    box.className = busy ? 'rt-busy' : '';
    box.innerHTML = `<dl class="stats">${cells(stats().concat(profile() !== 'ski' || plan.stats.terrain_over30 == null ? [['Highest point', fmt.elev(plan.stats.max_ele, false), fmt.elevUnit()]] : []))}</dl><div class="rt-chart-box"><h3>Elevation</h3><div class="chart"></div>${chartNotes()}</div><div class="rt-chart-box"><h3>Surface</h3>${surfaceBar()}${surfaceKey(true)}</div>`;
    drawChart(box.querySelector('.chart'));
  }

  const LIST_MAX = 25;       // more than this is a drawn or imported line, not a list of stops
  function renderStops() {
    const pts = points(), n = pts.length, start = pts[0], end = n > 1 ? pts[n - 1] : lastEnd;
    const coords = p => `${p.lat.toFixed(4)}, ${p.lon.toFixed(4)}`;
    for (const [id, p] of [['rt-start', start], ['rt-end', end]]) {
      const input = $(id);
      if (document.activeElement !== input) input.value = p ? p.name || coords(p) : '';
    }
    build.querySelectorAll('[data-pick]').forEach(b => b.setAttribute('aria-pressed', b.dataset.pick === picking));
    if (sorting) return;
    const how = i => `${!busy && plan?.legs[i - 1] ? `${fmt.dist(plan.track.d[plan.legs[i - 1].end])} in` : ''}${pts[i].straight ? `${!busy && plan ? ' · ' : ''}straight` : ''}`;
    $('rt-way').innerHTML = n > LIST_MAX ? `<li class="rt-stop"><i class="rt-mark via"></i><p class="sub">${num(n - 2)} points in between. Drag the line on the map to change it.</p></li>`
      : pts.slice(1, -1).map((p, k) => `<li class="rt-stop" data-i="${k + 1}"><i class="rt-mark via"></i>
          <button type="button" class="rt-via" data-go="${k + 1}"><b>${esc(p.name || `Point ${k + 2}`)}</b><span>${how(k + 1)}</span></button>
          <button type="button" class="rt-icon" data-remove="${k + 1}" title="Remove" aria-label="Remove ${esc(p.name || `point ${k + 2}`)}">${ICON.close}</button>
          <button type="button" class="rt-icon rt-grip" data-grip="${k + 1}" title="Drag to change the order" aria-label="Move ${esc(p.name || `point ${k + 2}`)}: arrow up or down">${ICON.grip}</button></li>`).join('');
  }
  function renderError() {
    if (!active()) return;
    const bad = busy || !plan ? [] : plan.legs.map((g, i) => [g.problem, i + 1]).filter(x => x[0]);
    $('rt-error').innerHTML = `${error ? `<p class="rt-error" role="alert">${esc(error)} ${points().length > 1 ? '<button type="button" data-act="retry">Try again</button>' : ''}</p>` : ''}
      ${bad.slice(0, 3).map(([why, i]) => `<p class="rt-error">${esc(pointName(i - 1))} to ${esc(pointName(i))} is drawn straight: ${esc(why)}. <button type="button" data-straight="${i}">Keep it straight</button></p>`).join('')}
      ${bad.length > 3 ? `<p class="rt-error">And ${bad.length - 3} more parts like that.</p>` : ''}`;
  }

  // Changing the order: drag the grip, or focus it and press the arrow keys
  let sorting = null;
  const way = $('rt-way');
  way.addEventListener('pointerdown', e => {
    const g = e.target.closest('[data-grip]');
    if (!g || e.button) return;
    e.preventDefault();
    const li = g.closest('li');
    sorting = { li, from: +g.dataset.grip, y: e.clientY, base: li.offsetTop };
    g.setPointerCapture(e.pointerId); li.classList.add('moving');
  });
  way.addEventListener('pointermove', e => {
    if (!sorting) return;
    const { li } = sorting, top = sorting.base + e.clientY - sorting.y, mid = top + li.offsetHeight / 2;
    for (const o of [...way.children]) {
      if (o === li) continue;
      const m = o.offsetTop + o.offsetHeight / 2;
      if (li.offsetTop < o.offsetTop && mid > m) o.after(li);
      else if (li.offsetTop > o.offsetTop && mid < m) { o.before(li); break; }
    }
    li.style.transform = `translateY(${top - li.offsetTop}px)`;
  });
  const dropStop = () => {
    if (!sorting) return;
    const { li, from } = sorting, to = [...way.children].indexOf(li) + 1;
    sorting = null; li.classList.remove('moving'); li.style.transform = '';
    if (to !== from) change(L.reorder(points(), from, to)); else renderStops();
  };
  way.addEventListener('pointerup', dropStop);
  way.addEventListener('pointercancel', dropStop);
  way.addEventListener('keydown', e => {
    const g = e.target.closest('[data-grip]'), by = { ArrowUp: -1, ArrowDown: 1 }[e.key];
    if (!g || !by) return;
    e.preventDefault();
    const from = +g.dataset.grip, to = from + by;
    if (to < 1 || to > points().length - 2) return;
    change(L.reorder(points(), from, to));
    way.querySelector(`[data-grip="${to}"]`)?.focus();
  });

  function locate(which) {
    const no = why => toast(why);
    if (!isSecureContext || !navigator.geolocation) return no('Your browser only shares your location with https pages. Pick it on the map instead.');
    const was = edit;
    toast('Looking for you…');
    navigator.geolocation.getCurrentPosition(g => {
      toastEl.hidden = true;
      if (edit !== was) return;
      setEnd(which, point(g.coords.latitude, g.coords.longitude, { name: 'My location' })); look();
    }, e => no(e.code === 1 ? 'Location is switched off for this page in your browser.' : "Couldn't find your location."), { enableHighAccuracy: true, timeout: 12000 });
  }

  const actions = {
    close,
    undo: () => step(L.undo), redo: () => step(L.redo), retry: replan,
    reverse: () => change(L.reverse(points())),
    back: () => change(L.outAndBack(points())),
    loop: () => change(L.closeLoop(points(), mode)),
    clear: () => { lastEnd = null; if (points().length) change([]); else changed(); },
    snap: () => change(L.fromLine(points().map(p => [p.lon, p.lat]), { straight: false, max: 40, tol: 40 })),
    save: () => save(), gpx: () => download('gpx'), tcx: () => download('tcx'),
    chart() { openChart = !openChart; localStorage.setItem('plan-chart', openChart ? '1' : '0'); renderDock(); },
    sheet() { ctx.setSheet('half'); $('rt-phone').scrollIntoView({ block: 'start' }); },
    async duplicate() {
      if (!await mayLeave()) return;
      const from = cameFrom;
      try { const r = await send(`api/routes/${edit.id}/duplicate`, 'POST'); open(r, { id: r.id, savedAs: true, plan: r.plan }); cameFrom = from; toast(`This is the copy: “${r.name}”`); } catch (e) { flash(e.message); }
    },
  };
  function press1(e) {
    const b = e.target.closest('button');
    if (!b || b.disabled || !edit) return;
    const d = b.dataset;
    if (d.act) { menu.remove(); actions[d.act](); }
    else if (d.profile) setProfile(d.profile);
    else if (d.mode) { mode = d.mode === '1'; renderBuild(); }
    else if (d.straight) change(L.setLeg(points(), +d.straight, true));
    else if (d.remove) change(L.remove(points(), +d.remove));
    else if (d.go) map.easeTo({ center: at(+d.go), duration: 500 });
    else if (d.locate) locate(d.locate);
    else if (d.pick) { picking = picking === d.pick ? null : d.pick; if (PHONE.matches) ctx.setSheet('peek'); renderBuild(); }
  }
  for (const x of [build, bar, dock]) x.addEventListener('click', press1);
  build.addEventListener('keydown', e => {      // arrows in the two radio rows
    const b = e.target.closest('[role="radio"]'), by = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!b || !by) return;
    const all = [...b.parentElement.children], next = all[(all.indexOf(b) + by + all.length) % all.length];
    next.focus(); next.click();
  });
  $('rt-name').addEventListener('input', e => { edit.name = e.target.value; keepDraft(); renderBar(); });
  $('rt-name').addEventListener('keydown', e => { if (e.key === 'Enter' && canSave()) { e.target.blur(); save(); } });
  $('rt-pace').addEventListener('change', e => { pace = e.target.value; localStorage.setItem('plan-pace', pace); renderBuild(); });
  $('rt-marks').addEventListener('change', e => { showMarks = e.target.checked; localStorage.setItem('plan-marks', showMarks ? '1' : '0'); drawMarks(true); });

  // ------------------------------------------------------------ panel: my routes
  let query = '', search = '', opened = null;      // activity search, route search, the row whose menu is open
  mine.innerHTML = `
    <header class="rt-head"><h1>My routes</h1><button type="button" class="rt-icon" data-act="leave" aria-label="Close" title="Close">${ICON.close}</button></header>
    <div class="rt-acts"><button type="button" class="rt-primary" data-act="new">${ICON.create}Create route</button><button type="button" data-act="pick">${ICON.import}Import GPX</button></div>
    <input type="file" id="rt-file" accept=".gpx,application/gpx+xml" hidden>
    <div id="rt-draft"></div>
    <input type="search" id="rt-find" placeholder="Search your routes" aria-label="Search your routes">
    <ol class="rt-rows" id="rt-rows"></ol>
    <section class="rt-group"${LOCAL ? ' hidden' : ''}><h3>Start from an activity</h3>
      <input type="search" id="rt-search" placeholder="Search your activities" aria-label="Search your activities">
      <ol class="list" id="rt-found"></ol></section>${LOCAL ? '<p class="note">Saved in this browser only: nothing is kept on the server. Export a GPX to keep a route anywhere else.</p>' : ''}`;
  function renderList() {
    $('rt-draft').innerHTML = dirty() && points().length > 1 ? `<button type="button" class="rt-draft" data-act="resume"><b>${esc(edit.name.trim() || 'Unfinished route')}</b><span>${plan ? `${fmt.dist(plan.stats.distance)} · ` : ''}not saved yet · continue</span>${ICON.next}</button>` : '';
    renderRows(); renderFound();
  }
  function renderRows() {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean), list = saved.filter(r => words.every(w => `${r.name} ${sportOf(r.profile)}`.toLowerCase().includes(w)));
    $('rt-find').hidden = saved.length < 6 && !search;
    $('rt-rows').innerHTML = list.map(r => {
      const t = L.thumbnail(r.line, 72, 56, 8);
      return `<li class="rt-row" data-id="${r.id}"><button type="button" class="rt-open" data-route="${r.id}">
          <svg class="rt-thumb" viewBox="0 0 72 56" width="72" height="56" aria-hidden="true"><path d="${t.d}"/><circle cx="${t.start[0]}" cy="${t.start[1]}" r="3.5"/></svg>
          <span class="rt-what"><b>${esc(r.name)}</b><span>${fmt.dist(r.stats.distance)} · ${fmt.elev(r.stats.gain)} up</span><span>${sportOf(r.profile)} · ${fmt.date(r.updated)}</span></span></button>
        <button type="button" class="rt-icon" data-more="${r.id}" aria-label="More for ${esc(r.name)}" aria-expanded="${opened === r.id}">${ICON.more}</button>
        ${opened === r.id ? `<div class="rt-more-row"><button type="button" data-route="${r.id}">Open</button><button type="button" data-do="rename">Rename</button><button type="button" data-do="duplicate">Duplicate</button><button type="button" data-do="gpx">GPX</button><button type="button" data-do="delete" class="rt-danger">Delete</button></div>` : ''}</li>`;
    }).join('') || `<li class="rt-none">${saved.length ? 'No route with that name.' : 'No saved routes yet. They are kept on the server, so your phone and computer both see them.'}</li>`;
  }
  function renderFound() {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const hits = words.length ? state.acts.filter(a => words.every(w => `${a.name} ${a.location || ''}`.toLowerCase().includes(w))).slice(0, 8) : [];
    $('rt-found').innerHTML = hits.map(a => `<li><button type="button" class="item" data-activity="${esc(a.id)}" style="--c:var(--c-${a.category})"><span class="bar"></span>
      <span class="name">${esc(a.name)}</span><span class="when">${fmt.date(a.start)}</span><span class="sub">${fmt.dist(a.stats.distance)} · ${fmt.elev(a.stats.gain)}</span></button></li>`).join('');
  }
  const rowActions = {
    rename(r, row) {
      const input = Object.assign(document.createElement('input'), { type: 'text', value: r.name, maxLength: 100, className: 'rt-rename' });
      input.setAttribute('aria-label', 'Route name');
      row.querySelector('.rt-open').hidden = true; row.prepend(input);
      input.focus(); input.select();
      let over = false;
      const end = async keep => {
        if (over) return;
        over = true; opened = null;
        const name = input.value.trim();
        if (keep && name && name !== r.name) {
          r.name = name;
          if (edit?.id === r.id) { const same = !dirty(); edit.name = name; if (same) edit.savedAs = fingerprint(); }
          try { await send(`api/routes/${r.id}`, 'PUT', { name }); } catch (e) { toast(`Not renamed: ${e.message}`); }
          refreshList();
        }
        renderRows();
      };
      input.addEventListener('keydown', e => { if (e.key === 'Enter') end(true); if (e.key === 'Escape') { e.stopPropagation(); end(false); } });
      input.addEventListener('blur', () => end(true));
    },
    async duplicate(r) {
      try { const c = await send(`api/routes/${r.id}/duplicate`, 'POST'); opened = null; await refreshList(); toast(`Made “${c.name}”`); } catch (e) { toast(e.message); }
    },
    gpx: r => fetchFile(r.id, 'gpx'),
    async delete(r) {
      try {
        await send(`api/routes/${r.id}`, 'DELETE');
        saved = saved.filter(x => x !== r); opened = null;
        if (edit?.id === r.id) { if (dirty()) { edit.id = null; keepDraft(); } else drop(); }
        hover(null); drawSaved(); renderList();
        toast(`Deleted “${r.name}”`, 'Undo', async () => {
          try { await send(`api/routes/${r.id}/restore`, 'POST'); } catch (e) { toast(`Couldn't bring it back: ${e.message}`); }
          refreshList();
        }, 10000);
      } catch (e) { toast(`Not deleted: ${e.message}`); }
    },
  };
  mine.addEventListener('click', async e => {
    const b = e.target.closest('button');
    if (!b) return;
    const d = b.dataset, row = b.closest('.rt-row');
    if (d.route) openSaved(d.route);
    else if (d.activity) fromActivity(d.activity);
    else if (d.more) { opened = opened === d.more ? null : d.more; renderRows(); const r = mine.querySelector(`[data-more="${d.more}"]`); r.focus(); r.closest('li').scrollIntoView({ block: 'nearest' }); }
    else if (d.do) rowActions[d.do](saved.find(r => r.id === row.dataset.id), row);
    else if (d.act === 'new') { if (await mayLeave()) open(blank()); }
    else if (d.act === 'resume') { view = 'build'; cameFrom = 'list'; sync(); look(plan?.bbox); }
    else if (d.act === 'pick') $('rt-file').click();
    else if (d.act === 'leave') ctx.showTab(HOME);
  });
  mine.addEventListener('pointerover', e => { if (e.pointerType === 'mouse') hover(e.target.closest('.rt-row')?.dataset.id ?? null); });   // mouse only: iOS turns hover into a lost first tap
  mine.addEventListener('mouseleave', () => hover(null));
  mine.addEventListener('focusin', e => hover(e.target.closest('.rt-row')?.dataset.id ?? null));
  $('rt-find').addEventListener('input', e => { search = e.target.value; renderRows(); });
  $('rt-search').addEventListener('input', e => { query = e.target.value; renderFound(); });
  $('rt-file').addEventListener('change', e => { importFile(e.target.files[0]); e.target.value = ''; });

  // ------------------------------------------------------------ the way in
  ctx.addPill?.({ id: 'create-route', label: 'Create route', icon: ICON.create, primary: true, side: 'corner', onClick: create });
  ctx.addPill?.({ id: 'my-routes', label: 'My routes', icon: ICON.saved, side: 'float', onClick: () => (onPage() && view === 'list' ? ctx.showTab(HOME) : myRoutes()) });

  // "Plan from this" on an activity
  const from = document.createElement('button');
  from.className = 'action'; from.textContent = 'Plan from this';
  from.addEventListener('click', () => state.selected && fromActivity(state.selected));
  $('fly').after(from);

  $('units').addEventListener('click', () => { if (!onPage()) return; if (view === 'build') { drawMarks(true); renderBuild(); } else renderList(); });
  PHONE.addEventListener('change', renderBuild);
  let wide = 0;
  const watch = new ResizeObserver(() => {
    const box = [dock, build].map(x => x.querySelector('.chart')).find(x => x?.clientWidth), w = box?.clientWidth;
    if (w && w !== wide) { wide = w; drawChart(box); }
  });
  watch.observe(dock); watch.observe(build);

  // ------------------------------------------------------------ start
  refreshList();
  try {
    const raw = JSON.parse(localStorage.getItem('plan-draft'));
    if (raw) {
      start(L.clean(raw), /^[0-9a-f]{32}$/.test(raw.id) ? raw.id : null);
      view = 'build';
      replan();
    }
  } catch { localStorage.removeItem('plan-draft'); }
}
