// Stats tab, and the small SVG charts it shares with segments.js. Same look as drawChart in app.js.

const CATS = { ride: 'Ride', run: 'Run', hike: 'Hike & walk', ski: 'Ski', water: 'Water', other: 'Other' };
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DAY = 86_400_000;

// ------------------------------------------------------------ dates ('YYYY-MM-DD', no time zone involved)
export const parseDay = s => new Date(`${s}T00:00:00Z`);
export const dayText = d => d.toISOString().slice(0, 10);
export function addPeriod(s, kind, n) {
  const d = parseDay(s);
  if (kind === 'week') return dayText(new Date(+d + 7 * n * DAY));
  if (kind === 'month') return dayText(new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, 1)));
  return dayText(new Date(Date.UTC(d.getUTCFullYear() + n, 0, 1)));
}
/** The start of the week (Monday), month or year that a day is in. */
export function periodStart(s, kind) {
  const d = parseDay(s);
  if (kind === 'week') return dayText(new Date(+d - ((d.getUTCDay() + 6) % 7) * DAY));
  return kind === 'month' ? `${s.slice(0, 7)}-01` : `${s.slice(0, 4)}-01-01`;
}
export const showDay = (s, opts = { month: 'short', day: 'numeric', year: 'numeric' }) =>
  parseDay(s).toLocaleDateString(undefined, { ...opts, timeZone: 'UTC' });
/** Every period from `first` to `last`, with the server's totals or null where nothing was recorded. */
export function fillPeriods(rows, kind, first, last) {
  const by = new Map(rows.map(r => [r.start, r.by])), out = [];
  for (let s = periodStart(first, kind), end = periodStart(last, kind); s <= end; s = addPeriod(s, kind, 1)) out.push({ start: s, by: by.get(s) || null });
  return out;
}
/** Days since 1 January, counted as in a leap year so that the same dates of two years line up. */
export const dayOfYear = s => Math.round((parseDay(`2024-${s.slice(5)}`) - Date.UTC(2024, 0, 1)) / DAY);

// ------------------------------------------------------------ charts
const P = { l: 44, r: 8, t: 10, b: 20 };

/** Crosshair, dots and tooltip for a chart. at(viewX) -> {x, html, dots: [[x, y, color]]} in svg units, or null. */
function hover(box, W, at) {
  const svg = box.querySelector('svg'), g = svg.querySelector('.hov'), tip = box.querySelector('.tip');
  const show = e => {
    const r = svg.getBoundingClientRect(), hit = at((e.clientX - r.left) / r.width * W);
    if (!hit) return hide();
    g.innerHTML = `<line class="cross" x1="${hit.x}" x2="${hit.x}" y1="${P.t}" y2="${svg.viewBox.baseVal.height - P.b}"/>`
      + (hit.dots || []).map(d => `<circle class="dotc" cx="${d[0]}" cy="${d[1]}" r="5" style="fill:${d[2]}"/>`).join('');
    tip.innerHTML = hit.html;
    tip.hidden = false;
    const half = tip.offsetWidth / 2;
    tip.style.left = `${Math.min(Math.max(half, hit.x / W * r.width), Math.max(half, r.width - half))}px`;
    tip.style.top = `${-tip.offsetHeight - 4}px`;
  };
  const hide = () => { g.innerHTML = ''; tip.hidden = true; };
  box.onpointermove = box.onpointerdown = show;
  box.onpointerleave = box.onpointercancel = hide;
}
const frame = (W, H, label, yt, Y, yFmt, inner) => `
  <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${label}">
    ${yt.map(v => `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${Y(v)}" y2="${Y(v)}"/>
      <text class="tick" x="${P.l - 6}" y="${Y(v) + 4}" text-anchor="end">${yFmt(v)}</text>`).join('')}
    ${inner}<g class="hov"></g>
  </svg><div class="tip" hidden></div>`;

export const legend = series => (series.length < 2 ? '' : `<div class="st-legend">${series.map(s =>
  `<span><i style="background:${s.color}"></i>${s.label}</span>`).join('')}</div>`);

/** Bars, stacked when there is more than one series. series: [{color, values}]; labels: [text or '']; tip(i) -> HTML */
export function barChart(box, { label, series, labels, ticks, yFmt, tip }) {
  const W = box.clientWidth || 360, H = box.clientHeight || 150, n = labels.length;
  const top = ticks.at(-1) || 1, slot = (W - P.l - P.r) / n, w = Math.max(1.5, Math.min(26, slot * 0.72));
  const Y = v => P.t + (1 - v / top) * (H - P.t - P.b), mid = i => P.l + (i + 0.5) * slot;
  let inner = '';
  for (let i = 0; i < n; i++) {
    const parts = series.map(s => [s.values[i] || 0, s.color]).filter(p => p[0] > 0);
    let base = 0;
    parts.forEach(([v, color], k) => {
      const last = k === parts.length - 1, gap = last ? 0 : 1.5; // a sliver of background between stacked parts
      const y = Y(base + v) + gap, h = Math.max(0.75, Y(base) - y), r = last ? Math.min(3, w / 2, h) : 0, x = mid(i) - w / 2;
      inner += `<path style="fill:${color}" d="M${x.toFixed(1)},${(y + h).toFixed(1)}v${(r - h).toFixed(1)}q0,${-r} ${r},${-r}h${(w - 2 * r).toFixed(1)}q${r},0 ${r},${r}v${(h - r).toFixed(1)}z"/>`;
      base += v;
    });
    if (labels[i]) inner += `<text class="tick" x="${mid(i).toFixed(1)}" y="${H - 4}" text-anchor="middle">${labels[i]}</text>`;
  }
  box.innerHTML = frame(W, H, label, ticks, Y, yFmt, inner);
  hover(box, W, x => {
    const i = Math.min(n - 1, Math.max(0, Math.floor((x - P.l) / slot)));
    return { x: mid(i), html: tip(i) };
  });
}

/** Lines over a numeric x. series: [{color, pts: [[x, y]], step, dots}]; tip(x) -> {x, html, dots: [[x, y, color]]} */
export function lineChart(box, { label, series, x: [x0, x1], xTicks, ticks, yFmt, tip }) {
  const W = box.clientWidth || 360, H = box.clientHeight || 150, y0 = ticks[0], y1 = ticks.at(-1);
  const X = v => P.l + (v - x0) / (x1 - x0 || 1) * (W - P.l - P.r), Y = v => P.t + (1 - (v - y0) / (y1 - y0 || 1)) * (H - P.t - P.b);
  let inner = xTicks.map(([v, text]) => `<text class="tick" x="${X(v).toFixed(1)}" y="${H - 4}" text-anchor="${X(v) < P.l + 12 ? 'start' : X(v) > W - 24 ? 'end' : 'middle'}">${text}</text>`).join('');
  for (const s of series) {
    const d = s.pts.map(([a, b], i) => (i ? (s.step ? `H${X(a).toFixed(1)}V${Y(b).toFixed(1)}` : `L${X(a).toFixed(1)},${Y(b).toFixed(1)}`) : `M${X(a).toFixed(1)},${Y(b).toFixed(1)}`)).join('');
    inner += `<path class="ln" style="stroke:${s.color}" d="${d}"/>`;
    if (s.dots) inner += s.pts.map(([a, b]) => `<circle class="dotc" cx="${X(a).toFixed(1)}" cy="${Y(b).toFixed(1)}" r="4" style="fill:${s.color}"/>`).join('');
  }
  box.innerHTML = frame(W, H, label, ticks, Y, yFmt, inner);
  hover(box, W, px => {
    const t = tip(x0 + (px - P.l) / (W - P.l - P.r) * (x1 - x0));
    return t && { x: X(t.x), html: t.html, dots: (t.dots || []).map(([a, b, c]) => [X(a), Y(b), c]) };
  });
}

/** A request that changes something (the server insists on JSON). */
export const send = (ctx, method, url, body = {}) =>
  ctx.json(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export function loadCss() {
  if (!document.querySelector('link[href="features/stats.css"]')) {
    document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/stats.css' }));
  }
}

// ------------------------------------------------------------ the tab
export function init(ctx) {
  loadCss();
  const { state, fmt, esc, num, niceTicks, PHONE } = ctx;
  let data = null, loaded = 0, page = 0, units = state.units, busy = false;
  const pref = { cat: 'all', metric: 'distance', period: 'month', best: 'distance', ...JSON.parse(localStorage.getItem('stats') || '{}') };
  const save = () => localStorage.setItem('stats', JSON.stringify(pref));
  const el = ctx.addTab({ id: 'stats', label: 'Stats', onShow() {
    if (PHONE.matches) ctx.setSheet('full');
    render();
    if (Date.now() - loaded > 60_000) load();
  } });
  const open = () => !el.hidden;
  const $$ = s => el.querySelector(s);

  // Metrics: how to turn metres and seconds into what's on the axis, and into text
  const imperial = () => state.units === 'imperial';
  const METRICS = {
    distance: { label: 'Distance', val: t => t.distance / (imperial() ? 1609.344 : 1000), unit: fmt.distUnit, text: t => fmt.dist(t.distance) },
    gain: { label: 'Climbing', val: t => t.gain * (imperial() ? 3.28084 : 1), unit: fmt.elevUnit, text: t => fmt.elev(t.gain) },
    moving: { label: 'Time', val: t => t.moving / 3600, unit: () => 'h', text: t => fmt.dur(t.moving) },
  };
  const catColor = c => `var(--c-${c})`;
  const short = v => (v >= 10_000 ? `${num(v / 1000)}k` : num(v, v % 1 ? (v < 1 ? 2 : 1) : 0));
  const tabs = (name, items, on) => `<div class="tabs" role="tablist" data-set="${name}">${items.map(([k, l]) =>
    `<button role="tab" data-v="${k}" aria-selected="${k === on}">${l}</button>`).join('')}</div>`;
  const card = (title, body, side = '') => `<div class="st-card"><div class="card-head"><h3>${title}</h3>${side}</div>${body}</div>`;
  const plural = (n, one, many = `${one}s`) => `${num(n)} ${n === 1 ? one : many}`;
  const activities = n => plural(n, 'activity', 'activities');

  async function load() {
    if (busy) return;
    busy = true;
    try {
      data = await ctx.json('api/stats');
      loaded = Date.now();
      if (!data.categories.includes(pref.cat)) pref.cat = 'all';
      if (open()) render();
    } catch (e) {
      if (!data) el.innerHTML = `<p class="empty">Stats aren't available yet (${esc(e.message)}). Trying again…</p>`;
      setTimeout(() => open() && load(), 4000);
    } finally { busy = false; }
  }

  function render() {
    if (!data) { el.innerHTML = '<p class="empty">Loading…</p>'; return; }
    if (!data.total.all.n) { el.innerHTML = '<p class="empty">No activities yet.</p>'; return; }
    const scroll = el.scrollTop, name = pref.cat === 'all' ? 'all activities' : CATS[pref.cat].toLowerCase(), t = data.total[pref.cat];
    const focus = document.activeElement?.closest?.('#tab-stats [data-v]'), focusKey = focus && [focus.closest('[data-set]').dataset.set, focus.dataset.v];
    el.innerHTML = `
      <div class="chips" data-set="cat">${['all', ...data.categories].map(c => `<button class="chip" data-v="${c}" aria-pressed="${c === pref.cat}"
        style="--c:${c === 'all' ? 'var(--text-2)' : catColor(c)}"><span class="dot"></span>${c === 'all' ? 'All' : esc(CATS[c])}</button>`).join('')}</div>
      <p class="st-note">${activities(t.n)} on ${plural(t.days, 'day')} since ${showDay(data.first)} · ${fmt.dist(t.distance)} · ${fmt.elev(t.gain)} up · ${num(t.moving / 3600)} h</p>
      ${tabs('metric', Object.entries(METRICS).map(([k, m]) => [k, m.label]), pref.metric)}
      ${card('Totals', `<div id="st-legend"></div><div id="st-bars" class="chart"></div>
        <div class="st-pager"><button class="pill" data-page="1">‹ Earlier</button><span id="st-range"></span><button class="pill" data-page="-1">Later ›</button></div>
        <details><summary>Show as a table</summary><div id="st-table" class="st-scroll"></div></details>`,
      tabs('period', [['week', 'Weeks'], ['month', 'Months'], ['year', 'Years']], pref.period))}
      ${card('This year so far', '<p id="st-ytd-text" class="st-note"></p><div id="st-ytd-legend"></div><div id="st-ytd" class="chart"></div>')}
      ${card('Goals', '<div id="st-goals"></div>')}
      ${card('Records', '<div id="st-records"></div>', tabs('best', [['distance', 'Distance'], ['gain', 'Climbing'], ['moving', 'Time']], pref.best))}
      ${card('Streaks', streaksHtml())}
      ${data.ski.seasons.length && ['all', 'ski'].includes(pref.cat) ? card('Ski seasons', skiHtml()) : ''}
      ${data.eddington && ['all', 'ride'].includes(pref.cat) ? card('Eddington number, rides', eddingtonHtml()) : ''}
      <p class="st-note">${gapsText()} Dates are in New York time (${esc(data.timezone)}). These are the stats for ${name}; the filters in the Activities tab don't apply here.</p>`;
    drawTotals(); drawYtd(); drawGoals(); drawRecords(); drawSki();
    el.scrollTop = scroll;
    if (focusKey) $$(`[data-set="${focusKey[0]}"] [data-v="${focusKey[1]}"]`)?.focus({ preventScroll: true });
  }

  const liftNote = () => (pref.metric === 'gain' && ['all', 'ski'].includes(pref.cat) && data.ski.seasons.some(s => s.resort.n)
    ? ' Climbing includes lift rides on resort days.' : '');

  // ---------------------------------------------------------- totals per week / month / year
  function drawTotals() {
    const m = METRICS[pref.metric], kind = pref.period, size = { week: PHONE.matches ? 20 : 26, month: PHONE.matches ? 18 : 24, year: 30 }[kind];
    const all = fillPeriods(data.periods[kind], kind, data.first, data.today);
    const pages = Math.max(1, Math.ceil(all.length / size));
    page = Math.min(Math.max(0, page), pages - 1);
    const end = all.length - page * size, rows = all.slice(Math.max(0, end - size), end);
    const cats = pref.cat === 'all' ? data.categories : [pref.cat];
    const series = cats.map(c => ({ label: esc(CATS[c]), color: catColor(c), cat: c, values: rows.map(r => (r.by?.[c] ? m.val(r.by[c]) : 0)) }))
      .filter(s => cats.length === 1 || s.values.some(v => v));
    const sum = r => cats.reduce((o, c) => { const b = r.by?.[c]; if (b) for (const k of ['n', 'distance', 'gain', 'moving']) o[k] += b[k]; return o; }, { n: 0, distance: 0, gain: 0, moving: 0 });
    const sums = rows.map(sum), top = Math.max(0, ...sums.map(m.val));
    const title = r => (kind === 'week' ? `Week of ${showDay(r.start)}` : kind === 'month' ? showDay(r.start, { month: 'long', year: 'numeric' }) : r.start.slice(0, 4));
    const tick = (r, i) => {
      const [y, mo] = r.start.split('-').map(Number);
      if (kind === 'year') return String(y);
      if (kind === 'month') return mo === 1 ? String(y) : mo === 7 ? 'Jul' : '';
      const prev = rows[i - 1]?.start.slice(5, 7);
      return i && prev !== r.start.slice(5, 7) && (mo % 2 || !PHONE.matches) ? MONTHS[mo - 1] : '';
    };
    $$('#st-legend').innerHTML = legend(series);
    if (!top) $$('#st-bars').innerHTML = '<p class="empty">No recordings in this stretch.</p>';
    else {
      barChart($$('#st-bars'), {
        label: `${m.label} per ${kind}`, series, labels: rows.map(tick), ticks: niceTicks(0, top, 3), yFmt: v => short(v) + (v ? '' : ` ${m.unit()}`),
        tip: i => {
          const s = sums[i];
          if (!s.n) return `<b>${title(rows[i])}</b><br>No recordings`;
          const parts = cats.length > 1 ? cats.filter(c => rows[i].by[c]).map(c => `<br><i class="key" style="background:${catColor(c)}"></i>${esc(CATS[c])} ${m.text(rows[i].by[c])}`).join('') : '';
          return `<b>${m.text(s)}</b> · ${title(rows[i])}<br>${activities(s.n)}${parts}`;
        },
      });
    }
    $$('#st-range').textContent = `${kind === 'year' ? rows[0].start.slice(0, 4) : showDay(rows[0].start, { month: 'short', year: 'numeric' })} – ${kind === 'year' ? rows.at(-1).start.slice(0, 4) : showDay(rows.at(-1).start, { month: 'short', year: 'numeric' })}`;
    $$('[data-page="1"]').disabled = page >= pages - 1;
    $$('[data-page="-1"]').disabled = page === 0;
    $$('.st-pager').hidden = pages === 1;
    $$('#st-table').innerHTML = `<table><thead><tr><th>${{ week: 'Week of', month: 'Month', year: 'Year' }[kind]}</th><th>Activities</th><th>Distance</th><th>Climbing</th><th>Time</th></tr></thead><tbody>${
      rows.map((r, i) => `<tr><td>${kind === 'week' ? showDay(r.start) : title(r)}</td>${sums[i].n ? `<td>${sums[i].n}</td><td>${fmt.dist(sums[i].distance)}</td><td>${fmt.elev(sums[i].gain)}</td><td>${fmt.dur(sums[i].moving)}</td>` : '<td colspan="4">No recordings</td>'}</tr>`).reverse().join('')}</tbody></table>`;
  }

  // ---------------------------------------------------------- this year against last year
  function drawYtd() {
    const m = METRICS[pref.metric], { this: now, last } = data.ytd[pref.cat], today = dayOfYear(data.today);
    const color = pref.cat === 'all' ? 'var(--accent)' : catColor(pref.cat);
    const pts = (y, until) => [[0, 0], ...y.days.map(d => [dayOfYear(d.day), m.val(d)]), [until, y.days.length ? m.val(y.days.at(-1)) : 0]];
    const series = [
      { label: String(last.year), color: 'var(--c-other)', pts: pts(last, 365), step: true },
      { label: String(now.year), color, pts: pts(now, today), step: true },
    ];
    const diff = m.val(now.to_date) - m.val(last.to_date);
    const until = showDay(data.today, { month: 'short', day: 'numeric' });
    $$('#st-ytd-text').innerHTML = last.days.length
      ? `<b>${m.text(now.to_date)}</b> by ${until}; last year ${m.text(last.to_date)}${diff ? ` (${num(Math.abs(diff), pref.metric === 'gain' ? 0 : 1)} ${m.unit()} ${diff > 0 ? 'more' : 'less'} this year)` : ''}.${liftNote()}`
      : `<b>${m.text(now.to_date)}</b> by ${until}. Nothing was recorded in ${last.year}, so there is nothing to compare.${liftNote()}`;
    $$('#st-ytd-legend').innerHTML = legend(series);
    const top = Math.max(...series.map(s => s.pts.at(-1)[1]));
    if (!top) { $$('#st-ytd').innerHTML = '<p class="empty">No recordings in either year.</p>'; return; }
    const at = (s, x) => s.pts.findLast(p => p[0] <= x)?.[1] ?? 0;
    lineChart($$('#st-ytd'), {
      label: `${m.label} through the year, ${now.year} and ${last.year}`, series, x: [0, 365], ticks: niceTicks(0, top, 3), yFmt: v => short(v) + (v ? '' : ` ${m.unit()}`),
      xTicks: [0, 3, 6, 9].map(k => [Math.round((Date.UTC(2024, k, 1) - Date.UTC(2024, 0, 1)) / DAY), MONTHS[k]]),
      tip: v => {
        const x = Math.min(365, Math.max(0, Math.round(v))), shown = x <= today ? [series[1], series[0]] : [series[0]];
        const when = showDay(dayText(new Date(Date.UTC(2024, 0, 1 + x))), { month: 'short', day: 'numeric' });
        return { x, dots: shown.map(s => [x, at(s, x), s.color]),
          html: `<b>${when}</b>${shown.map(s => `<br><i class="key" style="background:${s.color}"></i>${s.label}: ${num(at(s, x), pref.metric === 'gain' ? 0 : 1)} ${m.unit()}`).join('')}` };
      },
    });
  }

  // ---------------------------------------------------------- goals
  const GOAL = {
    distance: { label: 'Distance', unit: fmt.distUnit, per: () => (imperial() ? 1609.344 : 1000), text: v => fmt.dist(v) },
    gain: { label: 'Climbing', unit: fmt.elevUnit, per: () => (imperial() ? 0.3048 : 1), text: v => fmt.elev(v) },
    moving: { label: 'Time', unit: () => 'hours', per: () => 3600, text: v => `${num(v / 3600)} h` },
    days: { label: 'Active days', unit: () => 'days', per: () => 1, text: v => plural(v, 'day') },
  };
  function drawGoals(message = '') {
    const year = +data.today.slice(0, 4);
    $$('#st-goals').innerHTML = data.goals.map((g, i) => {
      const k = GOAL[g.metric], part = g.done / g.target, want = g.target * g.elapsed, ahead = g.done - want;
      const c = g.category === 'all' ? 'var(--accent)' : catColor(g.category);
      const pace = part >= 1 ? 'Reached' : g.elapsed >= 1 ? 'Year over' : g.elapsed > 0 ? `${k.text(Math.abs(g.metric === 'days' ? Math.round(ahead) : ahead))} ${ahead >= 0 ? 'ahead of' : 'behind'} an even pace` : 'Not started';
      return `<div class="st-goal"><div><b>${g.year} · ${g.category === 'all' ? 'All' : esc(CATS[g.category])}</b>
          <button class="st-x" data-remove="${i}" aria-label="Remove this goal" title="Remove this goal">✕</button></div>
        <div class="st-meter" style="--c:${c}"><span style="width:${Math.min(100, 100 * part).toFixed(1)}%"></span>${g.elapsed > 0 && g.elapsed < 1 ? `<i style="left:${(100 * g.elapsed).toFixed(1)}%" title="Even pace today"></i>` : ''}</div>
        <small>${k.text(g.done)} of ${k.text(g.target)} (${num(100 * part)}%) · ${pace}</small></div>`;
    }).join('') + `
      <form class="st-form">
        <select name="year" aria-label="Year"><option>${year}</option><option>${year + 1}</option></select>
        <select name="category" aria-label="Activity type"><option value="all">All</option>${Object.entries(CATS).map(([k, l]) => `<option value="${k}" ${k === pref.cat ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>
        <select name="metric" aria-label="What to count">${Object.entries(GOAL).map(([k, g]) => `<option value="${k}">${g.label} (${g.unit()})</option>`).join('')}</select>
        <input name="target" type="number" min="1" step="any" required placeholder="Goal" aria-label="Goal" inputmode="decimal">
        <button class="pill">Save</button>
      </form>${message ? `<p class="st-note" role="alert">${esc(message)}</p>` : ''}`;
  }
  async function putGoal(goal) {
    try {
      data.goals = (await send(ctx, 'PUT', 'api/stats/goals', goal)).goals;
      drawGoals();
    } catch (e) { drawGoals(`Not saved: ${e.message}`); }
  }
  el.addEventListener('submit', e => {
    e.preventDefault();
    const f = new FormData(e.target), metric = f.get('metric');
    putGoal({ year: +f.get('year'), category: f.get('category'), metric, target: +f.get('target') * GOAL[metric].per() });
  });

  // ---------------------------------------------------------- records, streaks, seasons, Eddington
  function drawRecords() {
    const r = data.records[pref.cat], m = METRICS[pref.best], k = pref.best;
    const days = r.days[k].map(d => `<li><div><b>${m.text(d)}</b> <span>${showDay(d.day)}</span></div>
      <small>${d.activities.map(a => `<button class="st-link" data-open="${esc(a.id)}">${esc(a.name)}</button>`).join(', ')}</small></li>`).join('');
    const acts = r.activities[k].map(a => `<li><div><b>${m.text(a)}</b> <span>${showDay(a.day)}</span></div>
      <small><button class="st-link" data-open="${esc(a.id)}">${esc(a.name)}</button></small></li>`).join('');
    const what = { distance: 'Longest activities', gain: 'Most climbing in one activity', moving: 'Longest activities by time' }[k];
    $$('#st-records').innerHTML = days || acts ? `<h4>Biggest days</h4><ol class="st-top">${days}</ol><h4>${what}</h4><ol class="st-top">${acts}</ol>`
      : '<p class="empty">Nothing recorded for this.</p>';
  }
  function streaksHtml() {
    const s = data.streaks[pref.cat];
    const row = (kind, r, none) => (r ? `<dd>${plural(r.length, kind)}</dd><small>${showDay(r.from)} – ${showDay(r.to)}</small>` : `<dd>${none}</dd>`);
    return `<dl class="st-tiles">
      <div><dt>Days in a row</dt>${row('day', s.day.longest, '–')}</div><div><dt>Right now</dt>${row('day', s.day.current, 'None')}</div>
      <div><dt>Weeks in a row</dt>${row('week', s.week.longest, '–')}</div><div><dt>Right now</dt>${row('week', s.week.current, 'None')}</div></dl>`;
  }
  const SKI = [['touring', 'Touring', 'var(--c-ski)'], ['resort', 'Resort', 'color-mix(in srgb, var(--c-ski) 45%, var(--surface))']];
  const skiHtml = () => `<p class="st-note">Vertical skied down, November to May.</p>
    <div id="st-ski-legend"></div><div id="st-ski" class="chart"></div>
    <div class="st-scroll"><table><thead><tr><th>Season</th><th>Days</th><th>Down</th><th>Distance</th><th>Best day</th></tr></thead><tbody>${data.ski.seasons.map(s =>
    `<tr><td>${s.season}</td><td>${s.days}</td><td>${fmt.elev(s.loss)}</td><td>${fmt.dist(s.distance)}</td><td>${fmt.elev(s.best_day.loss)}, ${showDay(s.best_day.day, { month: 'short', day: 'numeric' })}</td></tr>`).join('')}</tbody></table></div>
    <p class="st-note">Only days with a recording count; a day without the watch or phone is missing here.${data.ski.outside ? ` ${plural(data.ski.outside, 'ski day')} between June and October ${data.ski.outside === 1 ? 'is' : 'are'} left out.` : ''}</p>`;
  function drawSki() {
    const box = $$('#st-ski');
    if (!box) return;
    const first = +data.ski.seasons.at(-1).start.slice(0, 4), last = +data.ski.seasons[0].start.slice(0, 4);
    const rows = Array.from({ length: last - first + 1 }, (_, i) => data.ski.seasons.find(s => +s.start.slice(0, 4) === first + i));
    const el2 = v => v * (imperial() ? 3.28084 : 1);
    const series = SKI.map(([k, label, color]) => ({ label, color, values: rows.map(s => (s ? el2(s[k].loss) : 0)) })).filter(s => s.values.some(v => v));
    $$('#st-ski-legend').innerHTML = legend(series);
    const top = Math.max(...rows.map(s => (s ? el2(s.loss) : 0)));
    if (!top) { box.innerHTML = '<p class="empty">No elevation recorded.</p>'; return; }
    barChart(box, { label: 'Vertical per ski season', series, labels: rows.map((_, i) => `${first + i}–${String((first + i + 1) % 100).padStart(2, '0')}`), ticks: niceTicks(0, top, 3), yFmt: v => short(v) + (v ? '' : ` ${fmt.elevUnit()}`),
      tip: i => (rows[i] ? `<b>${fmt.elev(rows[i].loss)}</b> · ${plural(rows[i].days, 'day')}${SKI.filter(([k]) => rows[i][k].n).map(([k, l, c]) => `<br><i class="key" style="background:${c}"></i>${l} ${fmt.elev(rows[i][k].loss)}, ${plural(rows[i][k].days, 'day')}`).join('')}` : `<b>${first + i}</b><br>No recordings`) });
  }
  function eddingtonHtml() {
    const u = fmt.distUnit(), e = data.eddington[u];
    return `<p class="st-hero">${e.number}</p><p class="st-note">${e.number ? `On ${plural(e.number, 'day')} you rode at least ${e.number} ${u}. ` : ''}${plural(e.days_needed, 'more day')} of ${e.next} ${u} or more makes it ${e.next}.</p>`;
  }
  function gapsText() {
    if (!data.gaps.length) return '';
    const g = data.gaps, big = [...g].sort((a, b) => b.days - a.days).slice(0, 3);
    return `There ${g.length === 1 ? 'is' : 'are'} ${plural(g.length, 'stretch', 'stretches')} of four weeks or more without any recording, the longest ${big.map(x => `${showDay(x.from)} to ${showDay(x.to)}`).join('; ')}. Totals can't tell rest from a watch left at home.`;
  }

  // ---------------------------------------------------------- events
  el.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.open) return ctx.navigate(b.dataset.open);
    if (b.dataset.remove != null) { const { year, category, metric } = data.goals[b.dataset.remove]; return putGoal({ year, category, metric, target: null }); }
    if (b.dataset.page) { page += +b.dataset.page; return drawTotals(); }
    const set = b.closest('[data-set]')?.dataset.set;
    if (!set) return;
    pref[set] = b.dataset.v;
    if (set === 'period') page = 0;
    save();
    render();
  });
  // app.js redraws the list when the units change or new activities arrive; there is no event for either.
  new MutationObserver(() => {
    if (state.units !== units) { units = state.units; if (open()) render(); }
  }).observe(ctx.$('list'), { childList: true });
  let timer;
  addEventListener('resize', () => { clearTimeout(timer); timer = setTimeout(() => open() && data && render(), 150); });
}
