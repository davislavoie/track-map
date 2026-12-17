// Plan tab: build a route by tapping the map. The server (app/features/routes.py) snaps it to trails and measures it.
import * as L from './_routes_logic.js';

// Surface colors: two families, hard (grey, sand, brown) and what nobody mapped (muted), off-trail in the route's purple
const SURFACE = {
  paved: '#6f7b8a', gravel: '#c9a35b', natural: '#8a5a33', trail: '#4f9d69', track: '#9bbf6a', road: '#aab2bd',
  ferry: '#5aa9d6', off: 'var(--c-route)',
};
const JSON_HEADERS = { 'Content-Type': 'application/json' };
const PACES = { easy: ['Easy pace', 1.25], normal: ['Normal pace', 1], fast: ['Fast pace', 0.8] };

export async function init(ctx) {
  const { map, maplibregl, state, fmt, esc, num, EMPTY, PHONE } = ctx;
  await new Promise(done => {   // the route color comes from here, so wait for it
    const l = document.createElement('link');
    l.rel = 'stylesheet'; l.href = 'features/routes.css'; l.onload = l.onerror = done;
    document.head.append(l);
  });

  let saved = [];            // list of saved routes
  let edit = null;           // {id, name, profile, hist, savedAs} while a route is open
  let plan = null;           // the server's answer for the current points
  let mode = false;          // new points are off-trail
  let busy = false, error = '', call = null, drag = null, quietUntil = 0;
  let pace = PACES[localStorage.getItem('plan-pace')] ? localStorage.getItem('plan-pace') : 'normal';

  const points = () => edit.hist.now.points;
  const profile = () => edit.hist.now.profile;
  const active = () => !!edit && ctx.currentTab() === 'plan';
  const fingerprint = () => JSON.stringify([edit.name.trim(), profile(), points()]);
  const dirty = () => !!edit && points().length > 0 && fingerprint() !== edit.savedAs;
  const send = (url, method, body, opts) => ctx.json(url, { method, headers: JSON_HEADERS, body: body && JSON.stringify(body), ...opts });

  const el = ctx.addTab({ id: 'plan', label: 'Plan', onShow: () => { setHits(); render(); refreshList(); }, onHide: () => { setHits(); menu.remove(); } });

  // ------------------------------------------------------------ opening and closing
  function open(route, { id = null, savedAs = null, plan: ready = null, fit = true } = {}) {
    edit = { id, name: route.name || '', hist: L.history({ profile: route.profile, points: route.points }), savedAs: null };
    if (savedAs) edit.savedAs = fingerprint();
    plan = ready; error = ''; mode = !!route.points.at(-1)?.straight && route.points.length < 20;
    ctx.showTab('plan');
    setHits();
    if (plan) { draw(); render(); } else replan();
    if (fit && route.points.length) {
      const x = route.points.map(p => p.lon), y = route.points.map(p => p.lat);
      ctx.fitTo(plan?.bbox || [Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)]);
    }
    if (PHONE.matches) ctx.setSheet(route.points.length > 1 ? 'half' : 'peek');
    el.scrollTop = 0;
  }
  const mayLeave = () => !dirty() || confirm('Discard the unsaved changes to this route?');
  function close() {
    call?.abort();
    edit = plan = null; error = ''; busy = false;
    menu.remove(); keepDraft(); setHits(); draw(); render(); refreshList();
  }
  async function openSaved(id) {
    try {
      const r = await ctx.json(`api/routes/${id}`);
      open(r, { id, savedAs: true, plan: r.plan });
    } catch (e) { flash(`Couldn't open that route: ${e.message}`); }
  }
  async function refreshList() {
    try { saved = await ctx.json('api/routes', { cache: 'no-cache' }); } catch { return; }
    drawSaved();
    if (!edit && ctx.currentTab() === 'plan') render();
  }
  function flash(msg) { error = msg; render(); }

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
    if (p === profile()) return;
    edit.hist = L.push(edit.hist, { profile: p, points: points() });
    replan();
  }
  function step(fn) {
    const h = fn(edit.hist);
    if (h !== edit.hist) { edit.hist = h; replan(); }
  }

  async function replan() {
    call?.abort();
    keepDraft();
    error = '';
    if (points().length < 2) { plan = null; busy = false; draw(); render(); return; }
    const mine = call = new AbortController();
    busy = true; draw(); render();
    try {
      const got = await send('api/routes/plan', 'POST', { profile: profile(), points: points() }, { signal: mine.signal });
      if (mine !== call) return;
      plan = got;
    } catch (e) {
      if (mine !== call || e.name === 'AbortError') return;
      plan = null;
      error = e instanceof TypeError ? "Can't reach the server." : e.message;
    }
    busy = false; draw(); render();
  }

  async function save() {
    const body = { name: edit.name.trim() || `${L.PROFILES.find(p => p.key === profile()).label} ${new Date().toLocaleDateString()}`, profile: profile(), points: points() };
    const was = edit;
    try {
      const r = was.id ? await send(`api/routes/${was.id}`, 'PUT', body) : await send('api/routes', 'POST', body);
      if (edit !== was) return r.id;
      // edits made while saving stay unsaved
      edit.id = r.id; edit.name = r.name; edit.savedAs = JSON.stringify([r.name, r.profile, r.points]);
      if (!dirty()) { plan = r.plan; draw(); }
      error = ''; keepDraft(); render(); refreshList();
      return r.id;
    } catch (e) { flash(`Not saved: ${e.message}`); }
  }
  async function download(kind) {
    if ((dirty() || !edit.id) && !await save()) return;
    const a = document.createElement('a');
    a.href = `api/routes/${edit.id}/export.${kind}`; a.download = '';
    a.click();
  }
  async function importFile(file) {
    if (!file || !mayLeave()) return;
    try {
      const r = await send('api/routes/import', 'POST', { gpx: await file.text() });
      open(r);
    } catch (e) { flash(`Couldn't import ${file.name}: ${e.message}`); }
  }
  async function fromActivity(id) {
    if (!mayLeave()) return;
    try {
      const d = state.details.get(id) || await ctx.json(`api/activities/${encodeURIComponent(id)}`);
      open({ name: d.name, profile: L.profileFor(d.type, d.category), points: L.fromLine(d.track.lon.map((x, i) => [x, d.track.lat[i]])) });
    } catch (e) { flash(`Couldn't load that activity: ${e.message}`); }
  }

  // Other features hand over a route with: dispatchEvent(new CustomEvent('trackmap:plan', { detail: {name, profile, points} }))
  addEventListener('trackmap:plan', e => {
    let r;
    try { r = L.clean(e.detail); } catch (err) { console.error('trackmap:plan', err); return; }
    if (mayLeave()) open(r);
  });

  // ------------------------------------------------------------ map
  const line = coordinates => ({ type: 'LineString', coordinates });
  const feature = (geometry, properties = {}) => ({ type: 'Feature', properties, geometry });
  const many = features => ({ type: 'FeatureCollection', features });
  const put = (id, data) => map.getSource(id)?.setData(data);
  const at = i => plan?.points[i] && !busy ? plan.points[i].at : [points()[i].lon, points()[i].lat];
  const coarse = matchMedia('(pointer: coarse)').matches;

  ctx.onStyle(() => {
    if (map.getSource('rt-line')) return;
    for (const s of ['rt-saved', 'rt-line', 'rt-pending', 'rt-points', 'rt-cursor']) map.addSource(s, { type: 'geojson', data: EMPTY });
    const c = ctx.color('route'), bad = getComputedStyle(document.documentElement).getPropertyValue('--rt-bad').trim() || '#c9302c';
    const round = { 'line-join': 'round', 'line-cap': 'round' }, width = ['interpolate', ['linear'], ['zoom'], 8, 3.5, 16, 6];
    map.addLayer({ id: 'rt-saved', type: 'line', source: 'rt-saved', layout: round, paint: { 'line-color': c, 'line-width': 2.5, 'line-opacity': 0.75 } });
    map.addLayer({ id: 'rt-casing', type: 'line', source: 'rt-line', layout: round, paint: { 'line-color': ctx.darkBase() ? '#0b0b0b' : '#ffffff', 'line-width': ['interpolate', ['linear'], ['zoom'], 8, 6.5, 16, 10] } });
    map.addLayer({ id: 'rt-trail', type: 'line', source: 'rt-line', layout: round, filter: ['==', ['get', 'kind'], 'trail'], paint: { 'line-color': c, 'line-width': width } });
    map.addLayer({ id: 'rt-off', type: 'line', source: 'rt-line', filter: ['==', ['get', 'kind'], 'off'], paint: { 'line-color': c, 'line-width': width, 'line-dasharray': [2, 1] } });
    map.addLayer({ id: 'rt-bad', type: 'line', source: 'rt-line', filter: ['==', ['get', 'kind'], 'bad'], paint: { 'line-color': bad, 'line-width': width, 'line-dasharray': [1, 1] } });
    map.addLayer({ id: 'rt-pending', type: 'line', source: 'rt-pending', paint: { 'line-color': c, 'line-width': 2.5, 'line-dasharray': [2, 2] } });
    map.addLayer({ id: 'rt-hit', type: 'line', source: 'rt-line', paint: { 'line-color': '#000', 'line-opacity': 0.01, 'line-width': coarse ? 26 : 16 } });
    map.addLayer({
      id: 'rt-points', type: 'circle', source: 'rt-points',
      paint: {   // shape points of an imported line: small, and only when zoomed in
        'circle-radius': ['case', ['get', 'minor'], 3, 6],
        'circle-opacity': ['step', ['zoom'], ['case', ['get', 'minor'], 0, 1], 14, 1],
        'circle-stroke-opacity': ['step', ['zoom'], ['case', ['get', 'minor'], 0, 1], 14, 1],
        'circle-color': ['match', ['get', 'end'], 'start', '#1a9c5b', 'finish', '#191919', '#ffffff'],
        'circle-stroke-width': 2.5, 'circle-stroke-color': ['match', ['get', 'end'], 'start', '#ffffff', 'finish', '#ffffff', c],
      },
    });
    map.addLayer({ id: 'rt-points-hit', type: 'circle', source: 'rt-points', paint: { 'circle-radius': coarse ? 18 : 10, 'circle-opacity': 0.01 } });
    map.addLayer({ id: 'rt-cursor', type: 'circle', source: 'rt-cursor', paint: { 'circle-radius': 7, 'circle-color': c, 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 3 } });
    setHits(); draw(); drawSaved();
  });

  /** While drawing, taps belong to the planner: the recorded tracks stop reacting to the mouse. */
  function setHits() {
    if (map.getLayer('tracks-hit')) map.setLayoutProperty('tracks-hit', 'visibility', active() ? 'none' : 'visible');
    map.getCanvas().style.cursor = active() ? 'crosshair' : '';
  }

  function draw() {
    const pts = edit ? points() : [];
    const t = plan?.track;
    put('rt-line', t ? many(plan.legs.map((g, i) => feature(
      line(t.lon.slice(g.start, g.end + 1).map((x, k) => [x, t.lat[g.start + k]])),
      { leg: i + 1, kind: g.problem ? 'bad' : g.straight ? 'off' : 'trail' })).filter(f => f.geometry.coordinates.length > 1)) : EMPTY);
    put('rt-pending', pts.length > 1 && (busy || !plan) ? feature(line(pts.map(p => [p.lon, p.lat]))) : EMPTY);
    const crowded = pts.length > 60;
    put('rt-points', many(pts.map((p, i) => feature({ type: 'Point', coordinates: at(i) }, {
      i, end: i === 0 ? 'start' : i === pts.length - 1 ? 'finish' : '',
      minor: crowded && i > 0 && i < pts.length - 1 && p.straight && pts[i + 1].straight,
    })).reverse()));   // start on top
    put('rt-cursor', EMPTY);
  }
  function drawSaved() {
    put('rt-saved', ctx.isLayerOn('planned-routes') ? many(saved.filter(r => r.id !== edit?.id).map(r => feature(line(r.line), { id: r.id }))) : EMPTY);
  }
  ctx.addLayerToggle({ id: 'planned-routes', group: 'Routes', label: 'Planned routes', desc: 'Everything saved in the Plan tab', show: drawSaved, hide: drawSaved });

  // ------------------------------------------------------------ tap and drag
  const menu = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 12, maxWidth: '240px' });
  function showMenu(lngLat, items) {
    const box = document.createElement('div');
    box.className = 'rt-menu';
    for (const [label, run, danger] of items) {
      const b = document.createElement('button');
      b.textContent = label; if (danger) b.className = 'rt-danger';
      b.addEventListener('click', () => { menu.remove(); run(); });
      box.append(b);
    }
    menu.setLngLat(lngLat).setDOMContent(box).addTo(map);
  }
  const legItem = i => [points()[i].straight ? 'Follow trails on this leg' : 'Make this leg off-trail', () => change(L.setLeg(points(), i, !points()[i].straight))];
  function pointMenu(i) {
    const items = [['Delete point', () => change(L.remove(points(), i)), true]];
    if (i > 0) items.unshift(legItem(i));
    if (i === 0 && points().length > 1 && !L.isLoop(points())) items.unshift(['Finish here (close loop)', () => change(L.closeLoop(points(), mode))]);
    showMenu(at(i), items);
  }
  function legMenu(i, lngLat) {
    showMenu(lngLat, [['Add a point here', () => change(L.insert(points(), i, { lat: lngLat.lat, lon: lngLat.lng }))], legItem(i)]);
  }
  const hit = (point, layer) => (map.getLayer(layer) ? map.queryRenderedFeatures(point, { layers: [layer] })[0]?.properties : undefined);

  ctx.onMapClick(e => {
    if (!active()) return false;
    if (performance.now() < quietUntil) return true;       // the click that follows a touch already handled
    if (menu.isOpen()) { menu.remove(); return true; }
    const p = hit(e.point, 'rt-points-hit');
    if (p) { pointMenu(p.i); return true; }
    const g = !busy && hit(e.point, 'rt-hit');
    if (g) { legMenu(g.leg, e.lngLat); return true; }
    change(L.append(points(), { lat: +e.lngLat.lat.toFixed(6), lon: +e.lngLat.wrap().lng.toFixed(6), straight: mode }));
    return true;
  });

  // Dragging a point moves it; dragging the line pulls a new point out of it.
  function startDrag(target, point) {
    menu.remove();
    drag = { ...target, from: point, moved: false };
  }
  function dragTo(e) {
    if (!drag) return;
    if (!drag.moved && Math.hypot(e.point.x - drag.from.x, e.point.y - drag.from.y) < 4) return;
    drag.moved = true;
    drag.to = { lat: +e.lngLat.lat.toFixed(6), lon: +e.lngLat.lng.toFixed(6) };
    const here = [drag.to.lon, drag.to.lat], n = points().length;
    const [a, b] = drag.leg ? [drag.leg - 1, drag.leg] : [drag.i - 1, drag.i + 1];
    put('rt-pending', feature(line([a >= 0 && at(a), here, b < n && at(b)].filter(Boolean).concat(n === 1 ? [here] : []))));
    put('rt-cursor', feature({ type: 'Point', coordinates: here }));
  }
  function endDrag() {
    const d = drag;
    drag = null;
    if (!d?.moved) return d;
    quietUntil = performance.now() + 400;
    change(d.leg ? L.insert(points(), d.leg, d.to) : L.move(points(), d.i, d.to));
    return null;
  }
  function targetAt(point) {
    const p = hit(point, 'rt-points-hit');
    if (p) return { i: p.i };
    const g = !busy && hit(point, 'rt-hit');
    return g ? { leg: g.leg } : null;
  }
  map.on('mousedown', e => {
    if (!active() || e.originalEvent.button !== 0 || e.originalEvent.ctrlKey) return;
    const t = targetAt(e.point);
    if (!t) return;
    e.preventDefault();      // no panning
    startDrag(t, e.point);
  });
  map.on('mousemove', e => {
    if (!active()) return;
    if (drag) { if (e.originalEvent.buttons & 1) dragTo(e); else endDrag(); return; }
    const t = targetAt(e.point);
    map.getCanvas().style.cursor = t ? 'grab' : 'crosshair';
    chart?.show(t?.leg ? L.nearest(plan.track, e.lngLat) : null);
  });
  addEventListener('mouseup', () => { if (drag && !drag.touch) endDrag(); });

  // Touch: a point moves at once; the line needs a short press first, so that panning across it still works.
  let press = 0;
  map.on('touchstart', e => {
    clearTimeout(press);
    if (!active()) return;
    if (e.points.length !== 1) { if (drag) { drag = null; map.dragPan.enable(); draw(); } return; }
    const t = targetAt(e.point);
    if (!t) return;
    if (t.leg == null) { e.preventDefault(); startDrag({ ...t, touch: true }, e.point); return; }
    const from = e.point;
    press = setTimeout(() => {
      press = 0;
      map.dragPan.disable();
      navigator.vibrate?.(15);
      startDrag({ ...t, touch: true }, from);
      put('rt-cursor', feature({ type: 'Point', coordinates: map.unproject(from).toArray() }));
    }, 280);
    touchFrom = from;
  });
  let touchFrom = null;
  map.on('touchmove', e => {
    if (press && Math.hypot(e.point.x - touchFrom.x, e.point.y - touchFrom.y) > 8) { clearTimeout(press); press = 0; }
    if (drag?.touch) { e.preventDefault(); dragTo(e); }
  });
  map.on('touchend', () => {
    clearTimeout(press); press = 0;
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
    if (!active() || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
    if (e.key === 'Escape') menu.remove();
    if (!(e.ctrlKey || e.metaKey)) return;
    const k = e.key.toLowerCase();
    if (k === 'z') { e.preventDefault(); step(e.shiftKey ? L.redo : L.undo); }
    if (k === 'y') { e.preventDefault(); step(L.redo); }
  });

  // ------------------------------------------------------------ elevation profile
  let chart = null;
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
    const x1 = xOf(t.d.at(-1)) || 1, yt = ctx.niceTicks(yOf(lo), yOf(hi), 3), y0 = yt[0], y1 = yt.at(-1);
    const X = v => P.l + v / x1 * (W - P.l - P.r), Y = v => P.t + (1 - (v - y0) / (y1 - y0 || 1)) * (H - P.t - P.b);
    const path = L.spread(t.d.length, 900).map((i, k) => `${k ? 'L' : 'M'}${X(xOf(t.d[i])).toFixed(1)},${Y(yOf(t.e[i])).toFixed(1)}`).join('');
    const c = 'var(--c-route)';
    box.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Elevation over distance">
        ${yt.map(v => `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${Y(v)}" y2="${Y(v)}"/><text class="tick" x="${P.l - 6}" y="${Y(v) + 4}" text-anchor="end">${num(v)}</text>`).join('')}
        ${ctx.niceTicks(0, x1, 4).filter(v => v <= x1 + 1e-9).map((v, i) => `<text class="tick" x="${X(v)}" y="${H - 4}" text-anchor="${i ? 'middle' : 'start'}">${num(v, v % 1 ? 1 : 0)}${i ? '' : ` ${fmt.distUnit()}`}</text>`).join('')}
        <path class="area" d="${path}L${X(x1).toFixed(1)},${Y(y0)}L${P.l},${Y(y0)}Z" fill="${c}"/><path class="ln" d="${path}" stroke="${c}"/>
        <line class="cross" y1="${P.t}" y2="${H - P.b}" visibility="hidden"/><circle class="dotc" r="5" fill="${c}" visibility="hidden"/>
      </svg><div class="tip" hidden></div>`;
    const svg = box.querySelector('svg'), cross = box.querySelector('.cross'), dot = box.querySelector('.dotc'), tip = box.querySelector('.tip');
    let last = null;
    const show = i => {
      if (i === last) return;
      last = i;
      const vis = i == null ? 'hidden' : 'visible';
      cross.setAttribute('visibility', vis); dot.setAttribute('visibility', vis); tip.hidden = i == null;
      if (i == null) { if (!drag) put('rt-cursor', EMPTY); return; }
      const x = X(xOf(t.d[i]));
      cross.setAttribute('x1', x); cross.setAttribute('x2', x);
      dot.setAttribute('cx', x); dot.setAttribute('cy', Y(yOf(t.e[i])));
      tip.innerHTML = `<b>${fmt.elev(t.e[i])}</b> · ${num(xOf(t.d[i]), 2)} ${fmt.distUnit()}${t.slope ? ` · terrain ${t.slope[i]}°` : ''}`;
      const r = svg.getBoundingClientRect(), half = tip.offsetWidth / 2;
      tip.style.left = `${Math.min(Math.max(half, x / W * r.width), r.width - half)}px`;
      tip.style.top = `${-tip.offsetHeight - 4}px`;
      if (!drag) put('rt-cursor', feature({ type: 'Point', coordinates: [t.lon[i], t.lat[i]] }));
    };
    const from = e => {
      const r = svg.getBoundingClientRect(), want = ((e.clientX - r.left) / r.width * W - P.l) / (W - P.l - P.r) * t.d.at(-1);
      let a = 0, b = t.d.length - 1;
      while (b - a > 1) { const m = (a + b) >> 1; t.d[m] < want ? (a = m) : (b = m); }
      show(want - t.d[a] < t.d[b] - want ? a : b);
    };
    box.onpointermove = box.onpointerdown = from;
    box.onpointerleave = box.onpointercancel = () => show(null);
    chart = { show };
  }

  // ------------------------------------------------------------ panel
  const btn = (act, label, off, title = '') => `<button data-act="${act}" ${off ? 'disabled' : ''} ${title ? `title="${title}"` : ''}>${label}</button>`;
  const errorHtml = retry => (error ? `<p class="rt-error" role="alert">${esc(error)}${retry ? '<button data-act="retry">Try again</button>' : ''}</p>` : '');
  let query = '';

  function render() {
    if (ctx.currentTab() !== 'plan') return;
    if (edit) renderEditor(); else renderList();
  }

  function matches() {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return words.length ? state.acts.filter(a => words.every(w => `${a.name} ${a.location || ''}`.toLowerCase().includes(w))).slice(0, 8) : [];
  }
  const activityItems = () => matches().map(a => `<li><button class="item" data-activity="${esc(a.id)}" style="--c:var(--c-${a.category})"><span class="bar"></span>
      <span class="name">${esc(a.name)}</span><span class="when">${fmt.date(a.start)}</span><span class="sub">${fmt.dist(a.stats.distance)} · ${fmt.elev(a.stats.gain)}</span></button></li>`).join('');

  function renderList() {
    el.innerHTML = `
      <h1>Plan a route</h1>
      <p class="sub" style="margin-top:4px">Tap the map to add points. The line follows trails and roads, or goes straight for skin tracks and descents.</p>
      <div class="actions"><button class="action" data-act="new">New route</button><button class="action" data-act="pick">Import GPX</button></div>
      <input type="file" id="rt-file" accept=".gpx,application/gpx+xml" hidden>
      ${errorHtml(false)}
      <div class="card"><div class="card-head"><h3>Start from an activity</h3></div>
        <input type="search" id="rt-search" placeholder="Search your activities" aria-label="Search your activities" value="${esc(query)}">
        <ol class="list" id="rt-found">${activityItems()}</ol></div>
      <div class="card"><div class="card-head"><h3>Saved routes</h3></div>
        ${saved.length ? `<ol class="list">${saved.map(r => `<li><button class="item" data-route="${r.id}" style="--c:var(--c-route)"><span class="bar"></span>
          <span class="name">${esc(r.name)}</span><span class="when">${fmt.date(r.updated)}</span>
          <span class="sub">${L.PROFILES.find(p => p.key === r.profile)?.label || ''} · ${fmt.dist(r.stats.distance)} · ${fmt.elev(r.stats.gain)}</span></button></li>`).join('')}</ol>`
    : '<p class="sub">None yet. They are kept on the server, so your phone and computer both see them.</p>'}</div>`;
  }

  function statCells() {
    const s = plan.stats, deg = x => `${Math.round(Math.atan(x) * 180 / Math.PI)}°`;
    const over = state.units === 'imperial' ? `${Math.round(s.steepest_over * 3.28084 / 10) * 10} ft` : `${s.steepest_over} m`;
    const cells = [
      ['Distance', fmt.dist(s.distance, false), fmt.distUnit()],
      ['Climb', fmt.elev(s.gain, false), fmt.elevUnit()],
      ['Descent', fmt.elev(s.loss, false), fmt.elevUnit()],
      ['Estimated time', s.time == null ? '–' : fmt.dur(Math.round(s.time * PACES[pace][1] / 60) * 60).replace(/ 00s$/, '')],
      [`Steepest ${over}`, s.steepest == null ? '–' : `${Math.round(s.steepest * 100)}%`, s.steepest == null ? '' : deg(s.steepest)],
      ['Highest point', fmt.elev(s.max_ele, false), fmt.elevUnit()],
    ];
    if (profile() === 'ski' && s.terrain_max != null) cells.push(['Steepest terrain', `${s.terrain_max}°`], ['On 30° or more', fmt.dist(s.terrain_over30, false), fmt.distUnit()], null);
    return cells.map(c => (c ? `<div><dt>${c[0]}</dt><dd>${esc(c[1])}${c[2] && c[1] !== '–' ? `<small>${esc(c[2])}</small>` : ''}</dd></div>` : '<div aria-hidden="true"></div>')).join('');
  }

  function resultHtml() {
    if (!plan) return '';
    const bad = plan.legs.map((g, i) => [g.problem, i + 1]).filter(x => x[0]);
    const pct = x => (x < 0.01 ? '<1%' : `${Math.round(x * 100)}%`);
    return `<div class="${busy ? 'rt-busy' : ''}">
      ${bad.slice(0, 3).map(([why, i]) => `<p class="rt-error">Point ${i} to ${i + 1} is drawn straight: ${esc(why)}. <button data-straight="${i}">Keep it off-trail</button></p>`).join('')}
      ${bad.length > 3 ? `<p class="rt-error">And ${bad.length - 3} more legs like that.</p>` : ''}
      <dl class="stats">${statCells()}</dl>
      <div class="card"><div class="card-head"><h3>Elevation</h3></div><div id="rt-chart" class="chart"></div>
        <p class="note">${{ dem: 'Heights from the terrain model, evened out over 50 m.', brouter: 'Heights from the routing data (coarser than the terrain model), evened out over 100 m.' }[plan.elevation]
          || 'Off-trail legs need the terrain model, which doesn’t cover this place, so climb and time are unknown.'}</p>
        ${profile() === 'ski' ? `<p class="note">${plan.stats.terrain_max != null ? 'Terrain angles are for the ground right under the line. ' : 'Terrain angles are not available here. '}Slopes above and beside the route can avalanche onto it. This is not a safety rating.</p>` : ''}</div>
      <div class="card"><div class="card-head"><h3>Surface</h3></div>
        <div class="rt-surf" aria-hidden="true">${plan.surfaces.map(s => `<span style="flex:${s.m};background:${SURFACE[s.key]}"></span>`).join('')}</div>
        <div class="rt-key">${plan.surfaces.map(s => `<i style="background:${SURFACE[s.key]}"></i><span>${esc(s.label)}</span><span>${fmt.dist(s.m)}</span><span>${pct(s.share)}</span>`).join('')}</div></div>
      <details><summary>How the time is estimated</summary><p>${esc(plan.time_method)}</p>
        <select id="rt-pace" aria-label="Pace">${Object.entries(PACES).map(([k, [label, f]]) => `<option value="${k}" ${k === pace ? 'selected' : ''}>${label}${f === 1 ? '' : ` (time × ${f})`}</option>`).join('')}</select></details>
    </div>`;
  }

  function renderEditor() {
    const n = points().length, typing = document.activeElement?.id === 'rt-name', top = el.scrollTop;
    const caret = typing ? document.activeElement.selectionStart : 0;
    const exact = n > 10 && points().filter(p => p.straight).length > n / 2;
    el.innerHTML = `
      <button class="back" data-act="close">‹ All routes</button>
      <input type="text" id="rt-name" class="rt-name" maxlength="100" placeholder="Route name" aria-label="Route name" value="${esc(edit.name)}">
      <div class="chips" role="radiogroup" aria-label="Activity">${L.PROFILES.map(p => `<button class="chip" role="radio" data-profile="${p.key}" aria-checked="${p.key === profile()}">${p.label}</button>`).join('')}</div>
      <div class="tabs rt-mode" role="tablist" aria-label="New points">
        <button role="tab" data-mode="0" aria-selected="${!mode}">Follow trails</button><button role="tab" data-mode="1" aria-selected="${mode}">Straight, off-trail</button></div>
      <div class="rt-bar">${btn('undo', 'Undo', !edit.hist.past.length)}${btn('redo', 'Redo', !edit.hist.future.length)}${btn('reverse', 'Reverse', n < 2)}
        ${btn('back', 'Out and back', n < 2 || n * 2 - 1 > L.MAX_POINTS || L.isLoop(points()), 'Return the same way')}${btn('loop', 'Close loop', n < 2 || L.isLoop(points()), 'Go back to the start')}
        ${btn('clear', 'Clear', !n)}${exact ? btn('snap', 'Snap to trails', false, 'Follow mapped trails instead of the exact line') : ''}</div>
      ${n < 2 ? `<p class="note">${n ? 'Tap where to go next.' : 'Tap the map to set the start.'}</p>`
    : `<p class="note">Tap to continue. Drag a point to move it, or the line to add one (on a phone, press the line first). Tap a point or the line for more.</p>`}
      ${errorHtml(n > 1)}
      ${resultHtml()}
      <div class="actions"><button class="action" data-act="save" ${n < 2 || !dirty() && edit.id ? 'disabled' : ''}>${edit.id && !dirty() ? 'Saved' : 'Save'}</button>
        <button class="action" data-act="gpx" ${n < 2 ? 'disabled' : ''}>GPX</button><button class="action" data-act="tcx" ${n < 2 ? 'disabled' : ''}>TCX</button></div>
      <details><summary>Put it on a Garmin watch</summary><ol>
        <li>Download the GPX here (it saves the route first).</li>
        <li>On a computer open connect.garmin.com, then Training &amp; Planning, Courses, Import, and choose the file.</li>
        <li>Pick the course type, save it, then Send to Device and sync the watch.</li></ol>
        <p>The TCX holds the same line plus the estimated times at normal pace, for the watch's pace partner.</p></details>
      ${edit.id ? `<div class="rt-bar">${btn('duplicate', 'Duplicate')}<button data-act="delete" class="rt-danger">Delete route</button></div>` : ''}
      <p class="note">Trails © OpenStreetMap contributors, routed by BRouter. A mapped trail may be closed, private or gone.</p>`;
    el.scrollTop = top;
    if (typing) { const i = el.querySelector('#rt-name'); i.focus(); i.setSelectionRange(caret, caret); }
    drawChart(el.querySelector('#rt-chart'));
  }

  const actions = {
    new: () => open({ name: '', profile: localStorage.getItem('plan-profile') || 'hike', points: [] }),
    pick: () => el.querySelector('#rt-file').click(),
    close: () => mayLeave() && close(),
    undo: () => step(L.undo), redo: () => step(L.redo), retry: replan,
    reverse: () => change(L.reverse(points())),
    back: () => change(L.outAndBack(points())),
    loop: () => change(L.closeLoop(points(), mode)),
    clear: () => change([]),
    snap: () => change(L.fromLine(points().map(p => [p.lon, p.lat]), { straight: false, max: 40, tol: 40 })),
    save, gpx: () => download('gpx'), tcx: () => download('tcx'),
    async duplicate() {
      if (!mayLeave()) return;
      try { const r = await send(`api/routes/${edit.id}/duplicate`, 'POST'); open(r, { id: r.id, savedAs: true, plan: r.plan }); } catch (e) { flash(e.message); }
    },
    async delete() {
      if (!confirm(`Delete "${edit.name}"? This can't be undone.`)) return;
      try { await send(`api/routes/${edit.id}`, 'DELETE'); edit.savedAs = fingerprint(); close(); } catch (e) { flash(e.message); }
    },
  };
  el.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    const d = b.dataset;
    if (d.act) actions[d.act]();
    else if (d.route) openSaved(d.route);
    else if (d.activity) fromActivity(d.activity);
    else if (d.profile) { localStorage.setItem('plan-profile', d.profile); setProfile(d.profile); }
    else if (d.mode) { mode = d.mode === '1'; render(); }
    else if (d.straight) change(L.setLeg(points(), +d.straight, true));
  });
  el.addEventListener('input', e => {
    if (e.target.id === 'rt-name') {
      edit.name = e.target.value; keepDraft();
      const s = el.querySelector('[data-act="save"]'), off = points().length < 2 || (!dirty() && !!edit.id);
      s.disabled = off; s.textContent = edit.id && !dirty() ? 'Saved' : 'Save';
    }
    if (e.target.id === 'rt-search') { query = e.target.value; el.querySelector('#rt-found').innerHTML = activityItems(); }
  });
  el.addEventListener('change', e => {
    if (e.target.id === 'rt-file') { importFile(e.target.files[0]); e.target.value = ''; }
    if (e.target.id === 'rt-pace') { pace = e.target.value; localStorage.setItem('plan-pace', pace); el.querySelector('.stats').innerHTML = statCells(); }
  });
  ctx.$('units').addEventListener('click', render);
  let wide = 0;
  new ResizeObserver(() => { const w = el.clientWidth; if (w && w !== wide) { wide = w; drawChart(el.querySelector('#rt-chart')); } }).observe(el);

  // "Plan from this" on an activity
  const from = document.createElement('button');
  from.className = 'action'; from.textContent = 'Plan from this';
  from.addEventListener('click', () => state.selected && fromActivity(state.selected));
  ctx.$('fly').after(from);

  // ------------------------------------------------------------ start
  refreshList();
  try {
    const raw = JSON.parse(localStorage.getItem('plan-draft'));
    if (raw) {
      const r = L.clean(raw);
      edit = { id: /^[0-9a-f]{32}$/.test(raw.id) ? raw.id : null, name: r.name, hist: L.history({ profile: r.profile, points: r.points }), savedAs: null };
      replan();
    }
  } catch { localStorage.removeItem('plan-draft'); }
}
