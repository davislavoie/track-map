// Ski resorts: a tab with what they report next to our own snow analysis, live cams, uphill rules; markers on the map.
import * as T from './_snow_text.js';

const STATES = ['VT', 'NH', 'NY', 'QC'];
const RULE = { yes: 'Uphill allowed, with rules', limited: 'Uphill limited', no: 'No uphill', unknown: 'Uphill rules unknown' };

export function init(ctx) {
  const { map, state, esc, $ } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/resorts.css' }));
  const U = () => state.units;
  const link = (url, text, cls = '') => (/^https:\/\//.test(url || '') ? `<a class="${cls}" href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>` : '');
  const tabEl = ctx.addTab({ id: 'resorts', label: 'Resorts', onShow: () => load(), onHide: stopCams });
  tabEl.innerHTML = '<div class="rs" id="rs-list"><p class="note">Loading resorts…</p></div><div class="rs" id="rs-detail" hidden></div>';
  const listEl = $('rs-list'), detailEl = $('rs-detail');

  // ---------------------------------------------------------- data
  let data = null, at = 0, only = null, openOnly = false, timer = null;
  async function load(force) {
    if (!force && data && !data.refreshing && Date.now() - at < 10 * 6e4) return;
    clearTimeout(timer);
    try { data = await ctx.json('api/resorts'); at = Date.now(); } catch (e) {
      if (!data) listEl.innerHTML = `<p class="note">The resorts could not be loaded (${esc(e.message)}).</p>`;
      return;
    }
    renderList(); pins();
    if (data.refreshing && (ctx.currentTab() === 'resorts' || ctx.isLayerOn('resorts'))) timer = setTimeout(() => load(true), 4000);
  }

  // ---------------------------------------------------------- list
  const fresh = r => r.today.new24_cm ?? r.today.new_cm ?? null;
  const rank = r => [fresh(r) ?? -1, r.today.open ? 1 : 0, r.today.new48_cm ?? -1, r.analysis?.top?.snow24_cm ?? -1];
  function sorted() {
    return data.resorts.filter(r => (!only || r.state === only) && (!openOnly || r.today.open)).sort((a, b) => {
      const x = rank(a), y = rank(b), i = x.findIndex((v, k) => v !== y[k]);
      return i < 0 ? a.name.localeCompare(b.name) : y[i] - x[i];
    });
  }
  const of = (t, k) => (t[`${k}_open`] == null ? '' : `${t[`${k}_open`]}${t[`${k}_total`] ? ` of ${t[`${k}_total`]}` : ''} ${k}`);
  const baseText = (t, u) => (t.base_max_cm == null ? null : t.base_min_cm === t.base_max_cm ? T.snow(t.base_max_cm, u) : `${T.snow(t.base_min_cm, u, false)}–${T.snow(t.base_max_cm, u)}`);

  function status(r) {
    const t = r.today, failed = r.reports.length && r.reports.every(p => p.error);
    if (t.open) return of(t, 'lifts');
    if (t.open === false) return t.status_text ? `Closed. ${t.status_text}` : 'No lifts today';
    if (!r.readable) return 'No readable report';
    return failed ? 'Report could not be read' : r.reports.length ? 'No recent report' : data.refreshing ? 'Reading the report…' : 'No report';
  }

  function renderList() {
    const u = U(), rows = sorted(), n = data.resorts.filter(r => r.today.open).length, when = data.analysis_info.snow24_cm;
    listEl.innerHTML = `<div class="chips"><button class="chip" data-state="" aria-pressed="${!only}">All</button>${STATES.map(s => `<button class="chip" data-state="${s}" aria-pressed="${only === s}">${s}</button>`).join('')}
        <button class="chip" id="rs-open" aria-pressed="${openOnly}">Open today <span class="n">${n}</span></button></div>
      <p class="note">Sorted by the new snow each resort reports. ${data.refreshing ? 'Reading the reports now…' : `Reports read ${data.updated ? T.ago(data.updated) : 'never'}.`}</p>
      <ul class="rs-list">${rows.map(r => {
        const t = r.today, mine = r.analysis?.top?.snow24_cm, v = fresh(r);
        const sub = [status(r), t.open && of(t, 'trails'), baseText(t, u) && `base ${baseText(t, u)}`].filter(Boolean).join(' · ');
        return `<li><button class="rs-item" data-id="${r.id}"><b><i class="rs-dot ${t.open ? 'open' : t.open == null ? 'unknown' : ''}"></i>${esc(r.name)}<small>${r.state}</small></b>
          <span class="new">${v == null ? '<small>not reported</small>' : T.snow(v, u)}</span>
          <span class="sub">${esc(sub)}${mine != null ? `<br>Snow analysis: ${T.snow(mine, u)} at the top` : ''}</span></button></li>`;
      }).join('') || '<li class="note">No resort matches.</li>'}</ul>
      <p class="note">New snow is for 24 hours, or for "recent" where the resort gives no period. The snow analysis is NOAA's, ${when ? `for 24 h to ${T.dayHour(when.valid_to)}${when.old ? ' (old)' : ''}` : 'not loaded yet'}, and covers northern Vermont and New Hampshire only.</p>
      <details data-k="mw"><summary>${esc(data.summit_cams.name)} cams</summary>${camsHtml(data.summit_cams.cams, data.summit_cams.page, 'mw')}</details>
      <p class="note" style="margin-top:14px">Numbers: the resorts' own report pages, <a href="https://skivermont.com/conditions" target="_blank" rel="noopener">Ski Vermont</a> and <a href="https://www.skinh.com/conditions" target="_blank" rel="noopener">Ski NH</a>.
        Links, cams and uphill rules checked ${T.day(data.checked)}.</p>`;
  }
  listEl.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.id) return open(b.dataset.id);
    if (b.dataset.cam) return play(b, listEl);
    if (b.id === 'rs-open') openOnly = !openOnly;
    else if ('state' in b.dataset) only = b.dataset.state || null;
    else return;
    stopCams(); renderList();
  });

  // ---------------------------------------------------------- one resort
  let shown = null, request = 0, scrollAt = 0;
  async function open(id) {
    const mine = ++request;
    if (ctx.currentTab() !== 'resorts') ctx.showTab('resorts');
    ctx.reveal?.();
    if (!detailEl.hidden || !listEl.hidden) stopCams();
    if (detailEl.hidden) scrollAt = tabEl.scrollTop;
    listEl.hidden = true; detailEl.hidden = false;
    detailEl.innerHTML = `${BACK}<p class="note">Loading…</p>`;
    tabEl.scrollTop = 0;
    if (ctx.PHONE.matches) ctx.setSheet('half');
    try {
      const d = await ctx.json(`api/resorts/${id}`);
      if (mine !== request) return;
      shown = { d, roads: null };
      renderDetail();
      const p = { center: [d.lon, d.lat], zoom: Math.max(map.getZoom(), 11.5), duration: 800 };
      map.easeTo(ctx.PHONE.matches ? { ...p, offset: [0, -innerHeight * .22] } : { ...p, offset: [200, 0] });
      const roads = await ctx.json(`api/resorts/${id}/roads`).catch(() => ({ failed: true }));
      if (mine !== request) return;
      shown.roads = roads;
      const box = detailEl.querySelector('#rs-roads');
      if (box) box.innerHTML = roadsHtml(roads, U());
    } catch (e) { if (mine === request) detailEl.innerHTML = `${BACK}<p class="note">This resort could not be loaded (${esc(e.message)}).</p>`; }
  }
  const BACK = '<button class="back" type="button" data-back>‹ All resorts</button>';
  function back() {
    request++; shown = null; stopCams();
    detailEl.hidden = true; listEl.hidden = false;
    tabEl.scrollTop = scrollAt;
  }

  /** What each source says, side by side; "–" when it doesn't say. */
  function compare(d, u) {
    const reports = d.reports.filter(p => !p.error && !p.dead), a = d.analysis?.top, w = d.weather, i = d.analysis_info;
    const cols = reports.map(p => ({ name: p.source, p, when: p.updated ? `<span class="${p.old ? 'rs-old' : ''}">${T.ago(p.updated)}</span>` : `no time given; read ${T.ago(p.fetched)}` }));
    const own = a ? { name: 'Snow analysis', when: i.snow24_cm ? `${T.hour(i.snow24_cm.valid_to)}${i.snow24_cm.old ? ' (old)' : ''}` : '', v: { new24_cm: a.snow24_cm, new48_cm: a.snow48_cm, season_cm: a.season_cm, depth: a.depth_est_cm } }
      : w ? { name: 'Weather model', when: `to ${T.hour(w.fetched)}`, v: { new24_cm: w.past24_cm, new48_cm: w.past48_cm } } : null;
    const failed = d.reports.filter(p => p.error || p.dead || p.partial).map(p => `<p class="rs-warn">${esc(p.source)}: ${p.error ? esc(p.error) : p.partial ? esc(p.partial) : `the last report is from ${T.day(p.updated)}, so its numbers are left out`}. ${link(p.url, 'Open the report')}</p>`).join('');
    if (!cols.length && !own) return `${failed}${d.no_live ? `<p>${esc(d.no_live)}</p>` : ''}`;
    const cm = k => [cols.map(c => (c.p[k] == null ? null : T.snow(c.p[k], u))), own?.v[k] == null ? null : T.snow(own.v[k], u)];
    const count = k => [cols.map(c => (c.p[`${k}_open`] == null ? null : `${c.p[`${k}_open`]}${c.p[`${k}_total`] ? ` / ${c.p[`${k}_total`]}` : ''}`)), null];
    const rows = [['Lifts open', ...count('lifts')], ['Trails open', ...count('trails')], ['New snow, 24 h', ...cm('new24_cm')], ['48 h', ...cm('new48_cm')], ['"New", period not given', ...cm('new_cm')], ['7 days', ...cm('new7_cm')],
      ['Season', ...cm('season_cm')], ['Base on groomed trails', cols.map(c => baseText(c.p, u)), null], ['Natural depth at the top', cols.map(() => null), own?.v.depth == null ? null : `~${T.snow(own.v.depth, u)}`],
      ['Surface', cols.map(c => c.p.surface && esc(c.p.surface)), null], ['Status', cols.map(c => c.p.status_text && esc(c.p.status_text)), null]].filter(([, v, o]) => v.some(x => x != null && x !== '') || o != null);
    return `${failed}<table><thead><tr><th></th>${cols.map(c => `<th>${link(c.p.url, c.name)}<small>${c.when}</small></th>`).join('')}${own ? `<th>${own.name}<small>${own.when}</small></th>` : ''}</tr></thead>
      ${rows.map(([name, v, o]) => `<tr><td>${name}</td>${v.map(x => `<td>${x ?? '–'}</td>`).join('')}${own ? `<td>${o ?? '–'}</td>` : ''}</tr>`).join('')}</table>
      ${verdict(d, u)}${d.no_live ? `<p class="note" style="margin-top:8px">${esc(d.no_live)}</p>` : ''}
      <p class="note" style="margin-top:6px">${a ? `Snow analysis: NOAA's for the top of the lifts (${T.height(d.top?.m ?? d.base_m, u)}), the same as in the Ski tab. It tends to miss snow on high summits, and its depth is natural snow off the trails, so it is far below a snowmaking base.`
        : d.in_region ? 'The snow analysis has not loaded.' : 'This mountain is outside the area of the snow analysis, so there is only the weather model (Open-Meteo, at the top of the lifts) to compare with.'}</p>`;
  }
  /** Say it when the resort and the analysis are far apart. Both have their reasons, so no judgement. */
  function verdict(d, u) {
    const pair = ['new24_cm', 'season_cm'].map(k => [k, d.today[k], k === 'season_cm' ? d.analysis?.top?.season_cm : d.analysis?.top?.snow24_cm ?? d.weather?.past24_cm]).find(([, x, y]) => x != null && y != null && Math.abs(x - y) > 8 && Math.max(x, y) > 1.8 * Math.min(x, y));
    if (!pair) return '';
    const [k, x, y] = pair;
    return `<p class="rs-warn">They disagree: the resort reports ${T.snow(x, u)} ${k === 'season_cm' ? 'this season' : 'in 24 h'}, the ${d.analysis?.top ? 'analysis' : 'model'} has ${T.snow(y, u)}.${k === 'new24_cm' ? ' They may not cover the same 24 hours.' : ''}</p>`;
  }

  function uphillHtml(d) {
    const p = d.uphill, t = d.today;
    if (!p) return '<p>No uphill policy could be found. Ask before you go.</p>';
    const rows = [['Pass', p.pass], ['Routes', p.routes], ['Hours', p.hours], ['Dogs', p.dogs], ['Phone', p.phone], ['Season', p.season]].filter(x => x[1]);
    return `<div class="rs-uphill"><b>${RULE[p.allowed]}</b>${t.uphill ? `<p>Today, says ${esc(t.sources.uphill)}: <b>${esc(t.uphill)}</b></p>` : ''}<p>${esc(p.summary)}</p>
      ${rows.length ? `<dl>${rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>` : ''}
      ${p.via ? `<p class="note rs-old">${esc(p.via)}</p>` : ''}<p>${link(p.url, 'Read the full policy')} <span class="note">Checked ${T.day(d.checked)}. Routes can close any day.</span></p></div>`;
  }

  function roadsHtml(r, u) {
    if (r.failed) return '<p class="note">Road information could not be loaded.</p>';
    const s = r.sensors.map(x => `<tr><td>${esc(x.name)}<br><small>${T.imp(u) ? `${Math.round(x.km / 1.609)} mi` : `${Math.round(x.km)} km`} away, ${T.ago(x.time)}</small></td><td>${T.temp(x.road_c, u)}</td><td>${T.temp(x.air_c, u)}</td><td>${esc(x.surface || '–')}</td></tr>`);
    return `${r.closures.map(c => `<p class="rs-warn"><b>${esc(c.road || 'Road')}</b> ${esc(c.text)}</p>`).join('')}
      ${s.length ? `<table><tr><th>Road sensor</th><th>Road</th><th>Air</th><th>Surface</th></tr>${s.join('')}</table>` : ''}
      ${!r.closures.length && !s.length ? `<p class="note">No road sensors or closures listed within ${U() === 'imperial' ? '15 miles' : '25 km'}.</p>` : ''}
      ${r.errors.length ? `<p class="note rs-old">Not everything could be read, so closures may be missing (${r.errors.map(esc).join('; ')}).</p>` : ''}
      <p class="note">${esc(r.credit)}. <a href="https://newengland511.org/" target="_blank" rel="noopener">Full road map</a></p>`;
  }

  function renderDetail() {
    const { d, roads } = shown, u = U(), t = d.today, f = d.facts, w = d.weather, L = d.links || {};
    const fact = [f.vertical_ft && `${T.height(f.vertical_ft / 3.28084, u)} vertical`, f.trails && `${f.trails} trails`, f.lifts && `${f.lifts} lifts`].filter(Boolean).join(' · ');
    const links = [['Website', L.site], ['Snow report', L.report], ['Trail map', L.map], ['Cams', L.cams], ['Tickets', L.tickets], ['Getting there', L.road], ['Social', d.social]].filter(x => x[1]);
    detailEl.innerHTML = `${BACK}<h2>${esc(d.name)}</h2>
      <p class="meta"><i class="rs-dot ${t.open ? 'open' : t.open == null ? 'unknown' : ''}"></i>${t.open ? 'Open today' : t.open === false ? `Closed today${t.status_text ? `. ${esc(t.status_text)}` : ''}` : 'Not known if it is open today'}</p>
      ${d.note ? `<p>${esc(d.note)}</p>` : ''}
      <h3>Today</h3>${compare(d, u)}
      ${d.in_region && ctx.snowReport ? '<p style="margin-top:8px"><button class="rs-btn" type="button" data-hours>Hour by hour at the top</button></p>' : ''}
      <h3>Going uphill</h3>${uphillHtml(d)}
      <h3>Live cams</h3>${camsHtml(d.cams || [], L.cams, 'own')}${d.cams_note ? `<p class="note" style="margin-top:6px">${esc(d.cams_note)}</p>` : ''}
      <h3>Roads</h3>${d.road_note ? `<p>${esc(d.road_note)}</p>` : ''}${d.road_cams.length ? camsHtml(d.road_cams.map(c => ({ ...c, kind: 'road', src: c.url })), null, 'road') : ''}
      <div id="rs-roads" style="margin-top:8px">${roads ? roadsHtml(roads, u) : '<p class="note">Loading road weather…</p>'}</div>
      <h3>Forecast at the top</h3>${w ? `<table class="num"><tr><th>${T.height(w.elev, u)}</th><th>Snow</th><th>Rain</th><th>Low / high</th><th>Gust</th></tr>
        ${w.days.map(x => `<tr><td>${T.day(x.date)}${x.partial ? ' <small>rest</small>' : ''}</td><td>${T.snow(x.snow_cm, u)}</td><td>${x.rain_mm ? T.water(x.rain_mm, u) : '0'}</td><td>${T.temp(x.tmin, u)} / ${T.temp(x.tmax, u)}</td><td>${T.wind(x.gust_max, u)}</td></tr>`).join('')}</table>
        <p class="note">Now ${T.temp(w.now.temp, u)}, wind ${T.compass(w.now.dir)} ${T.wind(w.now.wind, u)}. A model, fetched ${T.ago(w.fetched)}. <a href="https://open-meteo.com/" target="_blank" rel="noopener">Weather data by Open-Meteo.com</a></p>` : '<p class="note">No forecast right now.</p>'}
      <h3>The mountain</h3>${fact ? `<p>${fact} <span class="note">(${link(f.source, 'source')})</span></p>` : ''}
      <p>${d.top ? `Lifts from ${T.height(d.base_m, u)} to ${T.height(d.top.m, u)}.` : `Base at ${T.height(d.base_m, u)}.`} <span class="note">${esc(d.elevations)}</span></p>
      ${d.phone ? `<p>Phone ${esc(d.phone)}</p>` : ''}
      ${links.length ? `<p class="rs-links" style="margin-top:8px">${links.map(([k, v]) => link(v, k)).join('')}</p>` : ''}
      <p class="note" style="margin-top:14px">Facts, links, cams and rules checked ${T.day(d.checked)}.</p>`;
  }

  detailEl.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    if ('back' in b.dataset) return back();
    if (b.dataset.cam) return play(b, detailEl);
    if ('hours' in b.dataset) { const { d } = shown, p = d.top || { lat: d.lat, lon: d.lon, m: d.base_m }; stopCams(); ctx.snowReport(p.lat, p.lon, p.m, d.name); }
  });

  // ---------------------------------------------------------- cams: nothing loads from outside until tapped
  const camList = {};
  function camsHtml(cams, page, key) {
    camList[key] = cams;
    const more = link(page, cams.length ? 'Cam page' : 'Open the cam page', 'rs-btn');
    if (!cams.length && !more) return '';
    return `<div class="rs-cams">${cams.map((c, i) => (c.kind === 'link' ? link(c.src, `${c.label} ↗`, 'rs-btn') : `<button class="rs-btn" type="button" data-cam="${key}:${i}" aria-pressed="false">${c.kind === 'road' || c.kind === 'image' ? '' : '▶ '}${esc(c.label)}</button>`)).join('')}${more}</div><div class="rs-view" data-view="${key}"></div>`;
  }
  let camTicket = 0;
  function play(b, root) {
    const [key, i] = b.dataset.cam.split(':'), c = camList[key][+i], view = root.querySelector(`[data-view="${key}"]`), was = b.getAttribute('aria-pressed') === 'true';
    stopCams();   // one at a time
    if (was) return;
    const mine = camTicket;   // a picture that arrives after the next tap is dropped
    b.setAttribute('aria-pressed', 'true');
    const from = c.by ? `${esc(c.by)}. ${link(c.page, 'Open cam')}` : link(shown?.d.links?.cams, 'Open cam page');
    if (c.kind === 'road' || c.kind === 'image') {
      view.innerHTML = `<p class="note">${c.kind === 'road' ? 'Loading the picture. The state sends all its cameras in one large file, so this can take a minute…' : 'Loading…'}</p>`;
      const img = new Image();
      img.alt = c.label;
      img.onload = () => { if (mine === camTicket) view.replaceChildren(img, note(c.kind === 'road' ? 'A still, downloaded at most 20 minutes ago. New England 511 (Maine, New Hampshire and Vermont DOTs).' : `A still from the resort. ${from}`)); };
      img.onerror = () => { if (mine === camTicket) view.innerHTML = `<p class="note">No picture from this camera right now. ${c.kind === 'road' ? link('https://newengland511.org/cctv', 'Open New England 511') : from}</p>`; };
      img.src = c.kind === 'image' ? `${c.src}?t=${Math.floor(Date.now() / 6e4)}` : c.src;
      return;
    }
    const box = document.createElement('div'), f = document.createElement('iframe');
    box.className = 'frame';
    Object.assign(f, { title: `${c.label}, live cam`, allow: 'autoplay; encrypted-media; fullscreen; picture-in-picture', referrerPolicy: 'strict-origin-when-cross-origin' });
    f.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-presentation allow-popups');
    f.src = c.src.includes('youtube') ? `${c.src}${c.src.includes('?') ? '&' : '?'}autoplay=1&mute=1&playsinline=1` : c.src;
    box.append(f);
    view.replaceChildren(box, note(`If it stays black, the cam is offline or the provider blocks it. ${from}`));
  }
  const note = html => Object.assign(document.createElement('p'), { className: 'note', innerHTML: html });
  function stopCams() {
    camTicket++;
    tabEl.querySelectorAll('.rs-view').forEach(v => v.replaceChildren());
    tabEl.querySelectorAll('[data-cam][aria-pressed="true"]').forEach(b => b.setAttribute('aria-pressed', 'false'));
  }

  // ---------------------------------------------------------- markers (page elements, so base map changes don't touch them)
  let markers = [];
  function pins() {
    markers.forEach(m => m.remove());
    markers = [];
    if (!ctx.isLayerOn('resorts') || !data) return;
    markers = data.resorts.map(r => {
      const el = document.createElement('button'), v = fresh(r);
      el.className = `rs-pin${r.today.open ? ' open' : ''}`;
      el.setAttribute('aria-label', `${r.name}, ${status(r)}`);
      el.innerHTML = `<i></i><span>${esc(r.name)}${v ? ` ${T.snow(v, U())}` : ''}</span>`;
      el.addEventListener('click', e => { e.stopPropagation(); open(r.id); });
      return new ctx.maplibregl.Marker({ element: el }).setLngLat([r.lon, r.lat]).addTo(map);
    });
    named();
  }
  const named = () => map.getContainer().classList.toggle('rs-pins-named', map.getZoom() >= 9);
  addEventListener('trackmap:resort', e => { (data ? Promise.resolve() : load()).then(() => open(e.detail)); });   // a resort pin on the Places layer
  map.on('zoomend', named);
  ctx.addLayerToggle({ id: 'resorts', group: 'Snow and weather', label: 'Ski resorts', desc: 'Tap one for its report, cams and uphill rules', show: () => { data ? pins() : load(); }, hide: pins,
    legend: () => '<i class="rs-dot open"></i>Lifts running today<br><i class="rs-dot"></i>Closed or not known' });

  $('units').addEventListener('click', () => setTimeout(() => {
    if (data) { stopCams(); renderList(); pins(); }
    if (shown) renderDetail();
  }));
  setInterval(() => { if (document.visibilityState === 'visible' && (ctx.currentTab() === 'resorts' || ctx.isLayerOn('resorts')) && !tabEl.querySelector('[data-cam][aria-pressed="true"]')) load(); }, 15 * 6e4);
}
