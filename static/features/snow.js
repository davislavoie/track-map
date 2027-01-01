// Snow: map layers (depth, snowfall, wind, radar, stations), the Ski tab, and a snow report for any spot.
// Other features can open a report with ctx.snowReport(lat, lon, elevMeters, name).
import * as T from './_snow_text.js';
import * as W from './_wx_time.js';
import { inArea } from '../area.js';

const LAYERS = ['snow-depth', 'snow-fall', 'snow-wind', 'snow-temp', 'snow-radar'];   // only one picture at a time

export function init(ctx) {
  const { map, state, esc, $ } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/snow.css' }));
  const U = () => state.units;
  const el = html => Object.assign(document.createElement('div'), { innerHTML: html });

  // ---------------------------------------------------------- map pictures
  // One weather picture at a time. Its switch is in Map settings; its choices (which hours, which model), the time slider with
  // play, and the colour scale live in a bar along the bottom of the map (the dock), like a weather app: pick the layer, the
  // menu closes, and the bar is there to scrub through time.
  let info = null, infoUnits = null, wxEl = null;   // /api/snow/layers; wxEl: the Weather tab (below)
  const active = () => LAYERS.find(ctx.isLayerOn);
  const layerInfo = id => info?.layers.find(l => l.id === id);
  const ready = () => !!map.getSource('tracks');
  const saved = JSON.parse(localStorage.getItem('snow-dock') || '{}');
  if (/^(fall_|obs_\d|fc_|hrrr_)/.test(saved.at?.['snow-fall'] || '')) delete saved.at['snow-fall'];   // running-total steps move every 6 h: open on "now" again
  const keep = () => localStorage.setItem('snow-dock', JSON.stringify(dock.s));

  async function loadInfo(force) {
    if (info && infoUnits === U() && !force) return;
    const units = U();
    info = await ctx.json(`api/snow/layers?units=${units}`);
    infoUnits = units;
  }

  function picture(url, corners, resampling) {
    try { put(url, corners, resampling); }
    catch (e) { if (!/not done loading/.test(e.message)) throw e; map.once('idle', () => picture(url, corners, resampling)); }   // the map was mid style update
  }
  function put(url, corners, resampling) {
    const src = map.getSource('snow-img');
    if (src) src.updateImage({ url, coordinates: corners });
    else map.addSource('snow-img', { type: 'image', url, coordinates: corners });
    if (!map.getLayer('snow-img')) {
      map.addLayer({ id: 'snow-img', type: 'raster', source: 'snow-img', paint: { 'raster-opacity': dock.s.opacity, 'raster-fade-duration': 0 } }, ctx.belowTracks());
    }
    map.setPaintProperty('snow-img', 'raster-resampling', resampling);
  }
  function clearPicture() {
    for (const id of ['snow-arrows', 'snow-img']) {
      if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource(id)) map.removeSource(id);
    }
  }

  const layerUrl = l => `api/snow/layer/${l.id}.png?units=${U()}&v=${encodeURIComponent(l.issued + l.valid_to)}`;
  const arrowsUrl = l => `api/snow/wind/${l.id}?v=${encodeURIComponent(l.issued)}`;
  const ahead = new Map();   // asked for before anybody needs it, and kept: playing through the hours never waits on the network
  function fetchAhead(l) {
    for (const url of [layerUrl(l), ...(l.kind === 'wind' ? [arrowsUrl(l)] : [])]) {
      if (ahead.has(url)) continue;
      const img = new Image(); img.src = url; ahead.set(url, img);
      img.onerror = () => ahead.delete(url);
    }
  }
  /** Opening Map settings: get the weather layers ready while the user is still choosing. */
  async function getReady() {
    try {
      await loadInfo();
      for (const key of ['snow-depth', 'snow-fall', 'snow-wind']) { const l = layerInfo(current(key)); if (l && !l.missing) fetchAhead(l); }
      if (!radar.data || Date.now() - radar.at > 120e3) await radar.load();
    } catch (e) { console.warn('snow layers ahead of time', e); }
  }
  document.getElementById('layers-btn')?.addEventListener('click', getReady);
  setTimeout(() => loadInfo().catch(() => {}), 2500);

  // ---------------------------------------------------------- what each layer can show
  // The bar, weather.com style (Davis, 1 Jan): a row of chips for the time window (or the choice the layer has), a play button with
  // the time in big type and NOW, a slider with hour ticks, and a thin colour scale. Each layer:
  //   wins: the chips, first one the default; win(): the one picked. steps(): the slider, in time order: [id, tick label, time ms].
  //   play: [from, to] step range for the play button, speed (ms a step).
  const fallLine = () => (info?.layers || []).filter(l => l.timeline === dock.s.model);
  const nowStep = () => { const f = fallLine(); return f.length ? f.filter(l => l.past).length - 1 : 0; };   // the last measured step
  const HOURS = [0, 6, 12, 24, 36, 48], TEMP_HOURS = [0, 3, 6, 9, 12, 18, 24, 36, 48];
  const timeOf = id => { const l = layerInfo(id); return l ? Date.parse(l.valid_to) : null; };
  const pickWin = (key, list) => { const w = dock.s.win?.[key]; return list.some(([v]) => v === w) ? w : list[0][0]; };
  const FALL_WINS = [['next72', 'Next 72 h'], ['hrrr48', 'HRRR 48 h'], ['past72', 'Past 72 h'], ['storm', '3 days back + ahead'], ['season', 'Season']];
  const KINDS = {
    'snow-radar': {
      title: 'Radar', radar: true, wins: () => W.RADAR_WINDOWS, win: () => pickWin('snow-radar', W.RADAR_WINDOWS),
      steps: () => (radar.frames || []).map(f => [f.id, '', Date.parse(f.time)]),
    },
    'snow-fall': {
      title: 'Snowfall', wins: () => FALL_WINS, win: () => pickWin('snow-fall', FALL_WINS),
      steps() {
        const w = this.win(), at = id => [id, '', timeOf(id)];
        if (w === 'next72') return ['fc_24h', 'fc_48h', 'fc_72h'].map(at);
        if (w === 'hrrr48') return ['hrrr_24h', 'hrrr_48h'].map(at);
        if (w === 'past72') return ['obs_24h', 'obs_48h', 'obs_72h'].map(id => [id, '', null]);
        if (w === 'season') return [['obs_season', '', null]];
        return fallLine().map(l => [l.id, '', Date.parse(l.valid_to)]);   // one running total from 3 days back into the forecast
      },
      get play() { const n = this.steps().length; return n > 1 ? [0, n - 1] : null; }, speed: 700,
    },
    'snow-wind': {
      title: 'Wind', get wins() { return () => [['sfc', 'Ground gusts'], ['ridge', U() === 'imperial' ? 'Ridge, 4,750 ft' : 'Ridge, 1,450 m']]; },
      win: () => dock.s.level, setWin: v => { dock.s.level = v; },
      steps: () => HOURS.map(h => { const id = `wind_${dock.s.level}_${String(h).padStart(2, '0')}`; return [id, '', timeOf(id)]; }), play: [0, 5], speed: 1300,
    },
    'snow-temp': {   // HRRR 2 m temperature moved to our ground height; the freezing line on top (snow above it, rain below)
      title: 'Temperature', wins: () => [['48', 'Next 48 h']], win: () => '48',
      steps: () => TEMP_HOURS.map(h => { const id = `temp_${String(h).padStart(2, '0')}`; return [id, '', timeOf(id)]; }), play: [0, TEMP_HOURS.length - 1], speed: 900,
    },
    'snow-depth': {
      title: 'Snow depth', wins: () => [['depth_est', 'Best estimate'], ['snodas_depth', 'Model only'], ['snodas_swe', 'Water in it']],
      win: () => current('snow-depth'), setWin: v => { dock.s.at['snow-depth'] = v; }, steps: () => [[current('snow-depth'), '', null]],
    },
  };
  const LAYER_CHIPS = [['snow-radar', 'Radar'], ['snow-fall', 'Snowfall'], ['snow-wind', 'Wind'], ['snow-temp', 'Temp'], ['snow-depth', 'Snow depth'], ['snow-stations', 'Stations']];
  const startAt = { 'snow-depth': 'depth_est' };
  /** The layer id shown now for this switch. */
  function current(key) {
    if (key === 'snow-radar') return radar.frames?.[radar.i]?.id;
    if (key === 'snow-depth') { const w = dock.s.at['snow-depth']; return ['depth_est', 'snodas_depth', 'snodas_swe'].includes(w) ? w : startAt[key]; }
    const st = steps(key), want = dock.s.at[key];
    const first = key === 'snow-fall' && KINDS[key].win() === 'storm' ? st[nowStep()]?.[0] : st.find(([id]) => id)?.[0];
    const hit = st.find(([id]) => id && id === want) || st.find(([id]) => id === first) || st.find(([id]) => id);
    return hit?.[0];
  }

  // ---------------------------------------------------------- the dock
  const dock = {
    s: { model: 'nbm', level: 'sfc', at: {}, win: {}, ...saved, ...(saved.look === 2 ? {} : { opacity: .8, look: 2 }) },   // look 2: brighter scale, more opaque
    el: el(`<div class="wx-dock" role="region" aria-label="Weather layer">
      <div class="wx-layers" role="group" aria-label="Weather layer"></div>
      <div class="wx-wins" role="group" aria-label="Time window"></div>
      <div class="wx-now-row"><button type="button" class="wx-play" data-play aria-label="Play">▶</button>
        <div class="wx-clock"><b class="wx-big"></b><span class="wx-tag"></span></div>
        <button type="button" class="wx-icon" data-more aria-expanded="false" aria-label="About this layer" title="About this layer">i</button>
        <button type="button" class="wx-icon" data-off aria-label="Turn this layer off" title="Turn off">×</button></div>
      <div class="wx-track"><div class="wx-rail"><input type="range" min="0" max="1000" value="0" step="1" aria-label="Time"></div><div class="wx-ticks"></div></div>
      <div class="wx-scale"></div>
      <div class="wx-more" hidden></div>
    </div>`).firstElementChild,
    timer: null, playing: false,
  };
  const $d = q => dock.el.querySelector(q);

  // a step whose layer the server doesn't have (ridge wind stops at +36 h, HRRR at 48 h) is skipped
  function steps(key) { return KINDS[key].steps().map(([id, t, ms]) => [id && (KINDS[key].radar || !info || layerInfo(id)) ? id : null, t, ms]); }
  function index(key) {
    const id = current(key);
    return Math.max(0, steps(key).findIndex(([x]) => x === id));
  }
  function go(key, i) {   // show step i
    const st = steps(key);
    if (!st.length) return;
    i = Math.max(0, Math.min(st.length - 1, i));
    if (!st[i][0]) return;   // this model has no such hour
    if (key === 'snow-radar') radar.i = i;
    else { dock.s.at[key] = st[i][0]; keep(); }
    draw();
  }
  function playRange(key) { const st = steps(key); return KINDS[key].radar ? (st.length > 1 ? [0, st.length - 1] : null) : KINDS[key].play; }
  function stop() { clearTimeout(dock.timer); dock.timer = null; dock.playing = false; $d('[data-play]').textContent = '▶'; $d('[data-play]').setAttribute('aria-label', 'Play'); }
  function play() {
    const key = active();
    if (!key || !playRange(key)) return;
    dock.playing = true; $d('[data-play]').textContent = '❚❚'; $d('[data-play]').setAttribute('aria-label', 'Pause');
    const st = steps(key), [a, end] = playRange(key);
    let b = end; while (b > a && !st[b][0]) b--;   // HRRR has no third day: loop back after its last
    for (const [id] of st.slice(a, b + 1)) { const l = layerInfo(id); if (l && !l.missing) fetchAhead(l); }
    const tick = () => {
      if (!dock.playing || active() !== key) return stop();
      let i = index(key);
      const last = i >= b;
      if (KINDS[key].radar && last && Date.now() - radar.at > 120e3) { radar.load().then(() => { radar.i = 0; draw(); }).catch(() => {}); }
      else if (document.visibilityState === 'visible') { i = last || i < a ? a : i + 1; while (i < b && !st[i][0]) i++; go(key, i); }
      dock.timer = setTimeout(tick, KINDS[key].radar ? (index(key) >= b ? 1600 : 220) : (index(key) >= b ? KINDS[key].speed * 1.8 : KINDS[key].speed));
    };
    dock.timer = setTimeout(tick, index(key) >= b ? (KINDS[key].radar ? 1600 : KINDS[key].speed) : 200);   // starting on the last step: show it a moment first
  }

  dock.el.addEventListener('click', e => {
    const key = active();
    if (!key) return;
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.off !== undefined) { stop(); ctx.setLayer(key, false); return; }
    if (b.dataset.more !== undefined) { const m = $d('.wx-more'); m.hidden = !m.hidden; b.setAttribute('aria-expanded', `${!m.hidden}`); return; }
    if (b.dataset.play !== undefined) { dock.playing ? stop() : play(); return; }
    if (b.dataset.pick) {   // another layer (Stations is a switch of its own, on top of any picture)
      const id = b.dataset.pick;
      if (id === 'snow-stations') ctx.setLayer(id, !ctx.isLayerOn(id));
      else if (id !== key) { stop(); ctx.setLayer(id, true); localStorage.setItem('wx-last', id); }
      renderDock(); return;
    }
    if (b.dataset.win) {   // another window (or forecast model, wind height, depth source): stay on the same time if it has it
      const K = KINDS[key], was = steps(key)[index(key)]?.[2];
      stop();
      if (K.setWin) K.setWin(b.dataset.win); else { dock.s.win = { ...dock.s.win, [key]: b.dataset.win }; if (key === 'snow-fall') delete dock.s.at[key]; }
      keep();
      if (key === 'snow-radar') { radar.data = null; radar.started = false; draw(); return; }   // load that window, start at now
      const st = steps(key), same = was != null && st.find(([id, , ms]) => id && ms === was);
      if (key !== 'snow-depth') dock.s.at[key] = (same || [current(key)])[0];
      keep(); draw();
    }
  });
  const slide = e => { stop(); const key = active(); if (!key) return; const st = steps(key), pos = W.positions(st.map(s => s[2]));
    go(key, W.nearestStep(pos, +e.target.value / 1000, st.map(s => !!s[0]))); };
  $d('input[type=range]').addEventListener('input', slide);
  $d('input[type=range]').addEventListener('change', e => { const key = active(); if (key) renderDock(); void e; });   // snap the thumb onto the step
  dock.el.addEventListener('input', e => {
    if (!e.target.matches('[data-opacity]')) return;
    dock.s.opacity = +e.target.value; keep();
    if (map.getLayer('snow-img')) map.setPaintProperty('snow-img', 'raster-opacity', dock.s.opacity);
  });
  dock.el.addEventListener('keydown', e => {   // arrow keys step through time when the bar has focus
    const key = active();
    if (!key || e.target.matches('input')) return;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); stop(); go(key, index(key) + (e.key === 'ArrowRight' ? 1 : -1)); }
    if (e.key === ' ' && !e.target.closest('button')) { e.preventDefault(); dock.playing ? stop() : play(); }
  });

  // the colour scale: a thin smooth bar with a few readable numbers under it (Davis: the old blocks were unreadable)
  function scaleBar(colors, labels, title) {
    const n = colors.length, pick = (labels.length <= 6 ? labels.map((_, k) => k) : [0, 1, 2, 3, 4].map(k => Math.round(k * (labels.length - 1) / 4))).filter(k => labels[k]);
    return `<div class="wx-lg">${title ? `<span class="wx-lg-t">${esc(title)}</span>` : ''}<div class="wx-lg-b"><i class="wx-grad" style="background:linear-gradient(90deg,${colors.join(',')})"></i>
      <div class="wx-lg-n">${[...new Set(pick)].map(k => `<span class="${k === labels.length - 1 && k ? 'end' : ''}" style="left:${n > 1 ? (k / (labels.length - 1)) * 100 : 0}%">${esc(labels[k])}</span>`).join('')}</div></div></div>`;
  }
  // Playing steps the bar 4+ times a second: rebuild a part only when it changes, or a chip or slider under the finger is replaced
  // mid-tap (iOS then drops the tap; Playwright saw the same as 'element not stable').
  const setHTML = (el, html) => { if (el.__html !== html) { el.innerHTML = html; el.__html = html; } };
  const hoursFrom = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 36e5);
  function renderDock() {
    const key = active();
    if (wxEl && !wxEl.hidden) wxStatus();
    if (!key) { stop(); ctx.setDock?.(null, 'weather'); return; }
    const K = KINDS[key], st = steps(key), i = index(key);
    // two chip rows (Davis, 1 Jan): the layers, then the time windows (or the choice) of the one shown
    setHTML($d('.wx-layers'), LAYER_CHIPS.map(([id, t]) => `<button type="button" data-pick="${id}" aria-pressed="${ctx.isLayerOn(id)}">${esc(t)}</button>`).join(''));
    setHTML($d('.wx-wins'), K.wins().length > 1 ? K.wins().map(([v, t]) => `<button type="button" data-win="${v}" aria-pressed="${v === K.win()}">${esc(t)}</button>`).join('') : '');
    $d('.wx-wins').hidden = K.wins().length < 2;
    // the big time, and what it is
    let big = '', tag = '', about = '', scale = '', nowAt = null;
    if (K.radar) {
      const d = radar.data, f = radar.frames?.[radar.i];
      nowAt = radar.now;
      if (radar.error) big = 'Not available';
      else if (!f) big = 'Loading…';
      else {
        big = W.clockLabel(new Date(f.time));
        tag = f.model ? `Forecast · ${f.model}${f.model === 'GFS' ? ' (coarse)' : ''}` : radar.i === radar.now ? (Date.now() - Date.parse(f.time) > 30 * 6e4 ? `NOW · newest, ${T.ago(f.time)}` : 'NOW') : `Radar · ${T.ago(f.time)}`;
      }
      if (d) {
        const imp = T.imp(U()), n = d.rates_mm_h.length, words = d.rates_mm_h.map((_, k) => (k === 0 ? 'Light' : k === n - 1 ? 'Heavy' : ''));
        const rate = x => (imp ? `${+(x / 25.4).toFixed(2)}`.replace(/^0\./, '.') : `${x}`);
        scale = `<div class="wx-two">${scaleBar(d.snow, words, 'Snow')}${scaleBar(d.rain, words, 'Rain')}</div>`;
        var rateNote = ` How hard it falls: light under ${rate(d.rates_mm_h[1])}, heavy over ${rate(d.rates_mm_h[n - 2])} ${imp ? 'in' : 'mm'} an hour.`;
        about = `${esc(d.source)}. Snow or rain is worked out from temperature near the ground. Mountains block the beam: low snow showers can be missed.`
          + ' Ahead of now it is not radar: it is what the models expect it to show. NOAA HRRR hourly to 48 hours (3 km), then GFS every 3 hours (about 25 km, so blurry).' + rateNote;
      }
    } else {
      const l = layerInfo(current(key));
      if (failed && !info) big = 'Not available';
      else if (!l) big = 'Loading…';
      else if (l.missing) { big = 'No data'; tag = l.error || 'not yet'; }
      else {
        const w = K.win();
        if (key === 'snow-fall' && (w === 'next72' || w === 'hrrr48')) { big = `Next ${hoursFrom(l.valid_from, l.valid_to)} h`; tag = `to ${W.clockLabel(new Date(l.valid_to))} · ${w === 'hrrr48' ? 'HRRR' : 'NWS blend'}`; }
        else if (key === 'snow-fall' && w === 'past72') { big = `Last ${hoursFrom(l.valid_from, l.valid_to)} h`; tag = `measured to ${W.clockLabel(new Date(l.valid_to))}`; }
        else if (key === 'snow-fall' && w === 'season') { big = 'Season so far'; tag = `measured to ${W.clockLabel(new Date(l.valid_to))}`; }
        else if (key === 'snow-fall') { big = `${W.dayName(new Date(l.valid_from))} → ${W.clockLabel(new Date(l.valid_to))}`; tag = l.past ? 'Measured' : `Measured, then forecast`; nowAt = nowStep(); }
        else if (key === 'snow-depth') { big = K.wins().find(([v]) => v === w)?.[1] || l.label; tag = `as of ${W.clockLabel(new Date(l.valid_to))}`; }
        else { const ms = Date.parse(l.valid_to); big = W.clockLabel(new Date(ms)); tag = i === 0 ? 'NOW' : `Forecast · in ${Math.round((ms - Date.now()) / 36e5)} h`; nowAt = 0; }
        const labels = l.scale.map(s => `${s.from}`);
        scale = scaleBar(l.scale.map(s => s.color), labels, l.unit);   // the unit is the scale's title; the rest is behind (i)
        about = `${esc(l.label)}. ${l.kind === 'temp' ? 'The dark green line is freezing. ' : `Most in the region: ${l.max} ${esc(l.unit)}. `}${esc(l.source)}.${key === 'snow-wind' ? ' Arrows point where the wind blows to.' : ''}${key === 'snow-fall' && K.win() === 'hrrr48' ? ' HRRR runs every hour and reaches 48 hours.' : ''}`;
      }
    }
    $d('.wx-big').textContent = big;
    $d('.wx-tag').textContent = tag;
    $d('.wx-tag').classList.toggle('now', /^NOW/.test(tag));
    // the slider: positions by time when the steps have times, hour or day ticks under it, NOW marked
    const slider = st.length > 1, track = $d('.wx-track');
    track.hidden = !slider; $d('[data-play]').hidden = !slider || !playRange(key);
    if (slider) {
      const times = st.map(s => s[2]), pos = W.positions(times), r = $d('input[type=range]'), timed = times.every(Number.isFinite);
      r.value = Math.round(pos[i] * 1000);
      dock.el.dataset.span = timed ? `${times[0]} ${nowAt != null ? times[nowAt] : ''} ${times.at(-1)}` : '';   // for the tests: first, now, last
      r.setAttribute('aria-valuetext', `${big} ${tag}`.trim());
      const at = p => `${(p * 100).toFixed(2)}%`;
      const totals = key === 'snow-fall' && K.win() !== 'storm';   // a few totals: each step named (Fri 1p, Sat 1p … or 24 h, 48 h, 72 h)
      const marks = totals ? st.map((s, k) => ({ p: pos[k], label: timed ? W.clockLabel(new Date(times[k])) : `${(k + 1) * 24} h` }))
        : timed ? W.ticks(times[0], times.at(-1)).map(x => ({ p: (x.t - times[0]) / (times.at(-1) - times[0]), label: x.label }))
          : st.map((s, k) => ({ p: pos[k], label: '' }));
      setHTML($d('.wx-ticks'), marks.map(m => `<span class="${m.label ? '' : 'minor'}" style="left:${at(m.p)}">${m.label ? `<b>${esc(m.label)}</b>` : ''}</span>`).join('')
        + (nowAt != null && pos[nowAt] != null ? `<i class="wx-now" style="left:${at(pos[nowAt])}"></i>` : ''));
    }
    setHTML($d('.wx-scale'), scale);
    setHTML($d('.wx-more'), `${about}${K.radar ? '' : `<label class="wx-op">Opacity <input type="range" data-opacity min=".2" max="1" step=".05" value="${dock.s.opacity}"></label>`}`);
    ctx.setDock?.(dock.el, 'weather');
  }

  let drawing = 0, failed = null;
  async function draw() {
    const on = active();
    if (on !== 'snow-wind' && map.getLayer('snow-arrows')) { map.removeLayer('snow-arrows'); map.removeSource('snow-arrows'); }
    if (on !== 'snow-temp' && map.getSource('snow-freeze')) { for (const id of ['snow-freeze-label', 'snow-freeze', 'snow-freeze-halo']) map.getLayer(id) && map.removeLayer(id); map.removeSource('snow-freeze'); }
    if (!on) { clearPicture(); renderDock(); return; }
    renderDock();
    if (!ready()) return;
    const mine = ++drawing;
    if (on === 'snow-radar') return radar.show(mine);
    try {
      await loadInfo();
      const l = layerInfo(current(on));
      if (mine !== drawing || active() !== on || !ready()) return;
      renderDock();
      if (!l || l.missing) return clearPicture();
      picture(layerUrl(l), info.corners, l.id.startsWith('snodas') ? 'nearest' : 'linear');
      const st = steps(on), i = index(on);   // the neighbours: stepping or playing is then instant
      for (const k of [i - 1, i + 1]) { const n = st[k] && layerInfo(st[k][0]); if (n && !n.missing) fetchAhead(n); }
      if (on === 'snow-wind') {
        const data = await ctx.json(arrowsUrl(l));
        if (mine === drawing && active() === on && ready()) arrows(data);
      }
      if (on === 'snow-temp') {
        const data = await ctx.json(`api/snow/freezing/${l.id}?v=${encodeURIComponent(l.issued)}`);
        if (mine === drawing && active() === on && ready()) freezeLine(data);
      }
    } catch (e) { failed = e.message; renderDock(); console.error('snow layer', e); }
  }

  /** The 0 C line: a bold forest-green line on a white halo, labelled with the freezing point along it. */
  function freezeLine(data) {
    if (map.getSource('snow-freeze')) return map.getSource('snow-freeze').setData(data);
    map.addSource('snow-freeze', { type: 'geojson', data });
    const z = (a, b) => ['interpolate', ['linear'], ['zoom'], 6, a, 12, b];
    map.addLayer({ id: 'snow-freeze-halo', type: 'line', source: 'snow-freeze', layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': '#ffffff', 'line-width': z(4, 7), 'line-opacity': .85 } });
    map.addLayer({ id: 'snow-freeze', type: 'line', source: 'snow-freeze', layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': '#14452f', 'line-width': z(1.8, 3.2) } });
    map.addLayer({ id: 'snow-freeze-label', type: 'symbol', source: 'snow-freeze', minzoom: 8, layout: { 'symbol-placement': 'line', 'text-field': T.imp(U()) ? '32°F' : '0°C', 'text-size': 11, 'symbol-spacing': 320, 'text-font': ['Noto Sans Bold'] },
      paint: { 'text-color': '#14452f', 'text-halo-color': '#ffffff', 'text-halo-width': 1.6 } });
  }

  function arrows(data) {
    if (!map.hasImage('snow-arrow')) {
      const c = document.createElement('canvas'), s = 48;
      c.width = c.height = s;
      const g = c.getContext('2d', { willReadFrequently: true });
      g.lineCap = g.lineJoin = 'round';
      for (const [color, w] of [['rgba(255,255,255,.9)', 9], ['#191919', 4]]) {
        g.strokeStyle = color; g.lineWidth = w;
        g.beginPath(); g.moveTo(24, 6); g.lineTo(24, 41); g.moveTo(14, 31); g.lineTo(24, 41); g.lineTo(34, 31); g.stroke();
      }
      map.addImage('snow-arrow', g.getImageData(0, 0, s, s), { pixelRatio: 2 });   // points south: where a north wind blows to
    }
    if (map.getSource('snow-arrows')) return map.getSource('snow-arrows').setData(data);
    map.addSource('snow-arrows', { type: 'geojson', data });
    map.addLayer({
      id: 'snow-arrows', type: 'symbol', source: 'snow-arrows',
      layout: { 'icon-image': 'snow-arrow', 'icon-rotate': ['get', 'from'], 'icon-rotation-alignment': 'map', 'icon-padding': 14,
        'icon-size': ['interpolate', ['linear'], ['get', 'ms'], 2, 0.45, 25, 1.25] },
    }, ctx.belowTracks());
  }

  // ---------------------------------------------------------- radar frames
  // One request gives the measured frames (hours back) and the model frames ahead; the window picks from them (_wx_time.js).
  const radar = {
    data: null, frames: [], now: 0, i: 0, at: 0, error: null, started: false, win: null,   // started: since it was turned on
    async load() {
      const win = KINDS['snow-radar'].win();
      this.data = await ctx.json(`api/snow/radar?hours=${W.radarHours(win)}`);
      const w = W.radarWindow(this.data.frames, this.data.forecast || [], win);
      this.frames = w.frames; this.now = w.now; this.win = win;
      this.at = Date.now();
      this.frames.forEach(f => { new Image().src = this.url(f); });   // so the loop doesn't blink
    },
    url: f => `api/snow/radar/${f.id}.png`,
    async show(mine) {
      const fresh = !this.data || Date.now() - this.at > 120e3 || this.win !== KINDS['snow-radar'].win();
      try { if (fresh) await this.load(); } catch (e) { this.error = e.message; renderDock(); return; }
      if (!this.started) this.i = this.now;   // opens on now
      this.error = null;
      if (mine !== drawing || active() !== 'snow-radar' || !ready()) return;
      this.i = Math.min(this.i, this.frames.length - 1);
      const f = this.frames[this.i];
      if (f) picture(this.url(f), this.data.corners, 'nearest');
      renderDock();
      if (!this.started) { this.started = true; if (!dock.playing && this.win !== 'next6') play(); }   // a past loop plays by itself; the default opens still on now
    },
  };

  // The switches: no choices or legend in the menu any more (they are in the dock); turning one on closes the menu so the bar shows.
  const add = (id, label, desc) => ctx.addLayerToggle({ id, group: 'Snow and weather', label, desc, exclusive: 'snow-picture',
    show: () => { draw(); if (document.readyState === 'complete' && performance.now() > 4000) ctx.closeSettings?.(); }, hide: () => { stop(); radar.started = false; draw(); } });
  add('snow-depth', 'Snow depth', 'What is on the ground');
  add('snow-fall', 'Snowfall', 'Measured, and forecast up to 3 days');
  add('snow-wind', 'Wind', 'Gusts and ridge wind, now to 48 h');
  add('snow-temp', 'Temperature', 'And the freezing line: snow above it, rain below, now to 48 h');
  add('snow-radar', 'Radar: snow and rain', 'The last 6, 24 or 72 hours, looping');

  // ---------------------------------------------------------- stations (drawn labels: raster base maps have no fonts)
  let stations = null;
  function label(text, bare) {
    const id = `snow-st-${text}-${bare ? 0 : 1}`;
    if (map.hasImage(id)) return id;
    const c = document.createElement('canvas'), g = c.getContext('2d', { willReadFrequently: true }), font = '600 24px system-ui, sans-serif';
    g.font = font;
    c.width = Math.ceil(g.measureText(text).width) + 22; c.height = 38;
    g.font = font; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.beginPath(); g.roundRect(2, 2, c.width - 4, 34, 10);
    g.fillStyle = bare ? '#ffffff' : '#2453a8'; g.fill();
    g.strokeStyle = bare ? '#8a8a8a' : '#ffffff'; g.lineWidth = 2; g.stroke();
    g.fillStyle = bare ? '#666666' : '#ffffff'; g.fillText(text, c.width / 2, 20);
    map.addImage(id, g.getImageData(0, 0, c.width, c.height), { pixelRatio: 2 });
    return id;
  }
  async function drawStations() {
    if (!ready()) return;
    if (!ctx.isLayerOn('snow-stations')) {
      if (map.getLayer('snow-stations')) { map.removeLayer('snow-stations'); map.removeLayer('snow-stations-0'); map.removeSource('snow-stations'); }
      return;
    }
    try { stations ??= (await ctx.json('api/snow/stations')).stations; } catch (e) { stations = null; console.error('stations', e); return; }
    if (!ready() || !ctx.isLayerOn('snow-stations')) return;
    const data = { type: 'FeatureCollection', features: stations.map((s, i) => [s, i]).filter(([s]) => s.depth_cm != null).map(([s, i]) => ({
      type: 'Feature', geometry: { type: 'Point', coordinates: [s.lon, s.lat] },
      properties: { i, depth: s.depth_cm, zero: !s.depth_cm && !s.trace, icon: label(s.depth_cm ? `${T.snow(s.depth_cm, U(), false)}${T.imp(U()) ? '"' : ' cm'}` : s.trace ? 'T' : T.imp(U()) ? '0"' : '0 cm', !s.depth_cm) } })) };   // inches, or cm with the km switch
    if (map.getSource('snow-stations')) return map.getSource('snow-stations').setData(data);
    map.addSource('snow-stations', { type: 'geojson', data });
    const layout = { 'icon-image': ['get', 'icon'], 'symbol-sort-key': ['-', 0, ['get', 'depth']], 'icon-padding': 1 };
    map.addLayer({ id: 'snow-stations', type: 'symbol', source: 'snow-stations', filter: ['!', ['get', 'zero']], layout });
    map.addLayer({ id: 'snow-stations-0', type: 'symbol', source: 'snow-stations', filter: ['get', 'zero'], minzoom: 10, layout });   // bare 0" labels only close up (Davis)
  }
  ctx.addLayerToggle({ id: 'snow-stations', group: 'Snow and weather', label: 'Measured snow depth', desc: 'Stations and volunteers; tap one', show: drawStations, hide: drawStations,
    legend: () => `Latest reading, in ${T.imp(U()) ? 'inches' : 'cm'}. T = trace.<br><small>NWS co-op, airports, CoCoRaHS via ACIS</small>` });

  ctx.onStyle(() => { draw(); drawStations(); });
  setInterval(() => { if (document.visibilityState !== 'visible') return; stations = null; loadInfo(true).then(() => { if (active() !== 'snow-radar') draw(); drawStations(); }, () => {}); }, 20 * 6e4);

  // ---------------------------------------------------------- taps
  let armed = false, marker = null;
  ctx.onMapClick(e => {
    if (armed) { arm(false); report(e.lngLat.lat, e.lngLat.lng); return true; }
    const f = map.getLayer('snow-stations') && map.queryRenderedFeatures(e.point, { layers: ['snow-stations', 'snow-stations-0'] })[0];
    if (!f) return false;
    const s = stations[f.properties.i];
    new ctx.maplibregl.Popup({ closeButton: false }).setLngLat(f.geometry.coordinates).setHTML(
      `<b>${esc(title(s.name))}</b>, ${T.height(s.elev, U())}<br>${s.trace && !s.depth_cm ? 'Trace' : T.snow(s.depth_cm, U())} on the ground, ${T.day(s.depth_date)}
       <br>${s.snow_cm == null ? 'Snowfall not reported' : `${T.snow(s.snow_cm, U())} fell in the last 10 days${s.missing_days ? ` (${s.missing_days} days not reported)` : ''}`}`).addTo(map);
    return true;
  });
  const title = s => s.toLowerCase().replace(/(^|[\s.-])\w/g, c => c.toUpperCase()).replace(/\b([NSEW]{1,3})\b/gi, c => (/^[nsew]+$/i.test(c) && c.length < 4 && !/^(see|new)$/i.test(c) ? c.toUpperCase() : c));
  function arm(on) {
    armed = on;
    map.getCanvas().style.cursor = on ? 'crosshair' : '';
    const b = tabEl.querySelector('#snow-pick');
    b.setAttribute('aria-pressed', on);
    b.textContent = on ? 'Now tap the map (or tap here to cancel)' : 'Snow report for a spot on the map';
    if (on && ctx.PHONE.matches) ctx.setSheet('peek');
  }

  // ---------------------------------------------------------- Ski tab
  const tabEl = ctx.addTab({ id: 'ski', label: 'Ski', onShow: () => loadSki(), onHide: () => arm(false) });
  tabEl.innerHTML = `<div id="ski-spots"></div><div class="snow">
    <button id="snow-pick" class="action" type="button" aria-pressed="false">Snow report for a spot on the map</button>
    <div id="snow-report"></div><div id="snow-now"><p class="note">Loading conditions…</p></div></div>
    <button type="button" class="row-link" data-about>About this map <span aria-hidden="true">›</span></button>`;
  tabEl.querySelector('[data-about]').addEventListener('click', () => ctx.about?.());   // about.js
  tabEl.querySelector('#snow-pick').addEventListener('click', () => arm(!armed));

  // ---------------------------------------------------------- Weather tab (phone pill, computer tab row): which weather picture,
  // its time bar (the dock, at the top of the sheet), what fell and what is coming at the middle of the map, the next 10 days, Sun & Moon.
  // Opening the tab draws nothing by itself (Davis, 1 Jan): it shows the layer choices until one is tapped; a layer picked earlier stays on.
  wxEl = ctx.addTab({ id: 'weather', label: 'Weather', onShow() { wxStatus(); wxHere(); } });
  wxEl.innerHTML = `<div class="wx-start"><div class="wx-layers" role="group" aria-label="Weather on the map"></div><p class="wx-hint">Pick a layer to see it on the map, with its time slider and scale.</p></div>
    <div class="wx-here snow"><p class="wx-sum" aria-live="polite"></p><div class="wx-totals"></div>
      <div class="snow-chart wx-hours"></div><div class="wx-days-box"></div></div>`;
  /** No picture on: the layer chips and a hint, in the place the bar takes once a layer is on. */
  function wxStatus() {
    const start = wxEl.querySelector('.wx-start');
    start.hidden = !!active();
    if (!start.hidden) setHTML(start.firstElementChild, LAYER_CHIPS.map(([id, t]) => `<button type="button" data-pick="${id}" aria-pressed="${ctx.isLayerOn(id)}">${esc(t)}</button>`).join(''));
  }
  wxEl.addEventListener('click', e => {
    const id = e.target.closest('.wx-start [data-pick]')?.dataset.pick;
    if (id) { const on = id !== 'snow-stations' || !ctx.isLayerOn(id); ctx.setLayer(id, on); if (id !== 'snow-stations') localStorage.setItem('wx-last', id); wxStatus(); }
  });
  let wxAt = '', wxTimer = 0;
  // The full sheet: what falls at the middle of the map now and soon, totals ahead, the hourly graph (12 h back to 48 h ahead: temperature
  // with the freezing line, snow, rain, wind; the spot report's chart) and the 10 days. Numbers from /api/snow/point (NBM totals, Open-Meteo hours).
  async function wxHere() {
    if (ctx.currentTab() !== 'weather') return;
    const c = map.getCenter(), key = `${c.lng.toFixed(2)},${c.lat.toFixed(2)},${U()}`, $w = q => wxEl.querySelector(q), sum = $w('.wx-sum');
    if (key === wxAt) return;
    wxAt = key;
    if (!inArea(c.lng, c.lat)) { sum.textContent = 'Move the map over Vermont or New Hampshire for the forecast here.'; for (const q of ['.wx-totals', '.wx-hours', '.wx-days-box']) $w(q).innerHTML = ''; return; }
    try {
      const d = await ctx.json(`api/snow/point?lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`);
      if (key !== wxAt) return;
      const u = U(), n = d.now, w = d.weather, h = w?.hourly, ni = w?.now_index ?? 0;
      const add = (k, from, to) => (h ? h[k].slice(from, to).reduce((a, x) => a + (x || 0), 0) : null);
      const falling = !h ? '' : (() => {
        const sn = h.snow[ni] || 0, rn = h.rain[ni] || 0, s6 = add('snow', ni, ni + 6), r6 = add('rain', ni, ni + 6);
        const now = sn >= .05 ? 'Snowing now' : rn >= .1 ? 'Raining now' : 'Dry now';
        const soon = s6 >= .1 || r6 >= .2 ? [s6 >= .1 && `${T.snow(s6, u)} of snow`, r6 >= .2 && `${T.water(r6, u)} of rain`].filter(Boolean).join(' and ') + ' in the next 6 h' : 'nothing in the next 6 h';
        return `${now}, ${soon}.`;
      })();
      sum.innerHTML = `<b class="wx-fall">${esc(falling)}</b><small>At the middle of the map, ${T.height(d.elev, u)}. Last 24 h: ${T.snow(n.snow24_cm, u)} of snow.</small>`;
      const tile = (v, t) => `<div><b>${v}</b><span>${t}</span></div>`;
      $w('.wx-totals').innerHTML = `<div class="wx-tiles"><span class="wx-tl">Snow ahead</span>${tile(T.snow(n.fc24_cm, u), '24 h')}${tile(T.snow(n.fc48_cm, u), '48 h')}${tile(T.snow(n.fc72_cm, u), '72 h')}</div>`
        + (h ? `<div class="wx-tiles"><span class="wx-tl">Rain ahead</span>${tile(T.water(add('rain', ni, ni + 24), u), '24 h')}${tile(T.water(add('rain', ni, ni + 48), u), '48 h')}</div>` : '');
      if (h) {
        const back = Math.min(12, ni), cut = o => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v.slice(ni - back, ni + 49)]));
        drawHours($w('.wx-hours'), { ...w, hourly: cut(h), now_index: back }, u);
      } else $w('.wx-hours').innerHTML = '<p class="note">Hourly weather is not available here right now.</p>';
      // the days from the same answer (its hourly cells reach 8 days ahead): no second weather request, so no second chance to be refused
      const ahead = (w?.daily || []).filter(x => x.forecast).map(x => ({ ...x, chance: x.chance ?? null }));
      snowDays($w('.wx-days-box'), c.lat, c.lng, d.elev, ahead.length >= 3 ? { days: ahead, elev: d.elev, source: `${w.source}, from the hourly forecast`, fetched: w.fetched } : null);
    } catch { if (key === wxAt) sum.textContent = 'The forecast here is not available right now.'; }
  }
  map.on('moveend', () => { clearTimeout(wxTimer); wxTimer = setTimeout(wxHere, 400); });

  let skiData = null, skiAt = 0;
  async function loadSki() {
    if (skiData && Date.now() - skiAt < 10 * 6e4) return;
    try { skiData = await ctx.json('api/snow/ski'); skiAt = Date.now(); renderSki(); }
    catch (e) { tabEl.querySelector('#snow-now').innerHTML = `<p class="note">Conditions could not be loaded (${esc(e.message)}).</p>`; }
  }

  function renderSki() {
    const d = skiData, u = U(), s = d.stake;
    const open = new Set([...tabEl.querySelectorAll('details[open][data-k]')].map(x => x.dataset.k));
    tabEl.querySelector('#snow-now').innerHTML = [cover(d, u), alerts(d), outlook(d, u), `<h2>Mountains</h2>${d.mountains.map(m => mountain(m, u)).join('')}`,
      s ? stakeHtml(s, u) : '', avalanche(d.avalanche), `<p class="note" style="margin-top:22px">Depths come from a model corrected with stations, and the hourly weather from forecast models; only the stake and station
        readings are measured. Nothing here replaces looking at the snow.</p>
      <p class="note">Data: NOAA SNODAS (NSIDC), NOHRSC snowfall analysis, NBM, HRRR and MRMS; National Weather Service; ACIS and CoCoRaHS stations;
        <a href="https://open-meteo.com/">Weather data by Open-Meteo.com</a> (CC BY 4.0); Mount Washington Avalanche Center / avalanche.org. Updated ${T.ago(d.updated)}.</p>
      ${d.errors.length ? `<details class="more"><summary>${d.errors.length} source${d.errors.length > 1 ? 's' : ''} missing right now</summary><p class="note">${d.errors.map(esc).join('<br>')}</p></details>` : ''}`].join('');
    tabEl.querySelectorAll('details[data-k]').forEach(x => { x.open = open.has(x.dataset.k); });
    tabEl.querySelectorAll('[data-report]').forEach(b => b.addEventListener('click', () => {
      const m = d.mountains[+b.dataset.report];
      report(m.lat, m.lon, m.elev, m.name);
    }));
  }

  function cover(d, u) {
    const s = d.stake, lines = [];
    let head = 'Snow cover is unknown: no recent measurements';
    if (s && s.age_days <= 4) {
      const c = s.depth_cm;
      head = c < 8 ? 'Almost no snow, even up high' : c < 30 ? 'Snow is very thin, even up high' : c < 60 ? 'Early-season cover' : c < 100 ? 'Building: fair cover up high' : 'Good cover up high';
      lines.push(`${T.snow(c, u)} at the Mansfield stake (${T.height(s.elev, u)}) on ${T.day(s.date)}. Normal for the date: ${T.snow(s.median_cm, u)}.
        ${c < 100 ? `A common local rule of thumb is to wait for about ${T.imp(u) ? '40 in' : '100 cm'} there before skiing the woods.` : ''}`);
    } else if (s) lines.push(`The last Mansfield stake reading is ${s.age_days} days old (${T.snow(s.depth_cm, u)} on ${T.day(s.date)}).`);
    if (d.stations_reporting) lines.push(`${d.stations_bare} of ${d.stations_reporting} stations in the region report bare ground.`);
    return `<div class="snow-cover"><b>${head}</b><p>${lines.join('</p><p>')}</p></div>`;
  }

  function alerts(d) {
    if (!d.alerts) return '<p class="note">Weather warnings could not be checked.</p>';
    if (!d.alerts.length) return '<p class="note">No winter weather alerts from NWS Burlington or Gray right now.</p>';
    return d.alerts.map((a, i) => `<details class="snow-alert ${/Severe|Extreme/.test(a.severity) ? 'severe' : ''}" data-k="a${i}"><summary><b>${esc(a.event)}</b> until ${T.hour(a.ends)}
      <br><small>${esc(a.areas)}</small></summary><pre>${esc(a.text)}</pre></details>`).join('');
  }

  const SOURCES = ['NWS', 'NBM', 'HRRR', 'Open-Meteo'];
  // A forecast that ends early (HRRR) still counts with what it has by then: totals never go down.
  const soFar = (f, h) => f && [72, 48, 24].filter(k => k <= h).map(k => f[k]).find(v => v != null);
  function outlook(d, u) {
    const rows = d.mountains.map(m => `<tr><td>${esc(m.name)}</td>${[24, 48, 72].map(h => `<td>${T.range(SOURCES.map(s => soFar(m.forecast[s], h)), u)}</td>`).join('')}</tr>`);
    return `<h2>Storm outlook</h2><p class="note">Snow expected from ${T.dayHour(d.window_start)}: lowest and highest of four forecasts (NWS office, NBM, HRRR, Open-Meteo at summit height). HRRR stops before 48 h; its total so far is kept.</p>
      <div class="scroll"><table><tr><th>Summit</th><th>24 h</th><th>48 h</th><th>72 h</th></tr>${rows.join('')}</table></div>`;
  }

  function mountain(m, u) {
    const s = m.summit, a = s?.analysis;
    const word = a && { none: 'Little or no base', thin: 'Thin base', shallow: 'Shallow base', fair: 'Fair base', deep: 'Deep base', unknown: 'Base unknown' }[a.summary.base];
    const sub = s ? `${word}. ${a.summary.surface[0].toUpperCase()}${a.summary.surface.slice(1)} on top. Now ${T.temp(s.now.temp, u)}, wind ${T.compass(s.now.dir)} ${T.wind(s.now.wind, u)} at the summit.` : 'No hourly weather right now.';
    const fc = SOURCES.map(k => `<tr><td>${k}</td>${[24, 48, 72].map(h => `<td>${T.snow(m.forecast[k]?.[h], u)}</td>`).join('')}</tr>`).join('');
    const part = (p, name, e) => (p ? `<p><b>${name}, ${T.height(e, u)}.</b> ${T.describe(p.analysis, u).join(' ')}</p>` : '');
    return `<details class="snow-card" data-k="${esc(m.name)}"><summary><b>${esc(m.name)}</b><span class="depth">~${T.snow(m.depth_est_cm, u)}</span><small>${sub}</small></summary><div class="body">
      ${part(s, 'Summit', m.elev)}${part(m.mid, 'Lower slopes', m.mid_elev)}
      <p>Measured nearby: ${m.stations.length ? m.stations.map(x => `${esc(title(x.name))} (${T.height(x.elev, u)}) ${x.trace && !x.depth_cm ? 'trace' : T.snow(x.depth_cm, u)}, ${T.day(x.depth_date)}`).join('; ') : 'no stations within 12 km'}.
        The SNODAS model alone says ${T.snow(m.snodas_cm, u)} at the summit.</p>
      <p>Fell there (snowfall analysis): ${T.snow(m.obs['24'], u)} in 24 h, ${T.snow(m.obs['72'], u)} in 72 h, ${T.snow(m.obs.season, u)} this season.</p>
      <table><tr><th>Forecast snow</th><th>24 h</th><th>48 h</th><th>72 h</th></tr>${fc}</table>
      ${s ? `<table><tr><th>Summit, next days</th><th>Snow</th><th>Rain</th><th>Low / high</th><th>Gust</th></tr>${s.days.map(x => dayRow(x, u)).join('')}</table>` : ''}
      <button class="action" type="button" data-report="${skiData.mountains.indexOf(m)}">Hour by hour</button></div></details>`;
  }
  const dayRow = (x, u, obs) => `<tr class="${x.forecast ? 'future' : ''}"><td>${T.day(x.date)}</td>${obs === undefined ? '' : `<td>${T.snow(obs, u)}</td>`}<td>${T.snow(x.snow_cm, u)}</td><td>${x.rain_mm ? T.water(x.rain_mm, u) : '0'}</td>
    <td>${T.temp(x.tmin, u)} / ${T.temp(x.tmax, u)}</td><td>${T.wind(x.gust_max, u)}</td></tr>`;

  function stakeHtml(s, u) {
    const r = s.recent.filter(x => x.depth_cm != null), W = 340, H = 90, P = { l: 30, r: 8, t: 8, b: 16 };
    const conv = v => (T.imp(u) ? v / 2.54 : v), t0 = +T.when(s.recent[0].date), t1 = +T.when(s.recent[s.recent.length - 1].date);
    const ticks = ctx.niceTicks(0, Math.max(...r.map(x => conv(x.depth_cm)), 1), 3), top = ticks[ticks.length - 1];
    const x = d => P.l + (W - P.l - P.r) * (+T.when(d) - t0) / (t1 - t0 || 1), y = v => H - P.b - (H - P.t - P.b) * conv(v) / top;
    return `<h2>Mount Mansfield stake</h2><p>${T.snow(s.depth_cm, u)} on ${T.day(s.date)} (${s.age_days === 0 ? 'today' : s.age_days === 1 ? 'yesterday' : `${s.age_days} days ago`}), measured at ${T.height(s.elev, u)}.
        Of ${s.years} other winters since 1954, ${s.lower_years} had less on this date. Median ${T.snow(s.median_cm, u)}, most on this date ${T.snow(s.max_cm, u)}.</p>
      <div class="snow-chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Snow depth at the stake, last 45 days">
        ${ticks.map(v => `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${H - P.b - (H - P.t - P.b) * v / top}" y2="${H - P.b - (H - P.t - P.b) * v / top}"/><text x="${P.l - 5}" y="${H - P.b - (H - P.t - P.b) * v / top + 3.5}" text-anchor="end">${v}</text>`).join('')}
        <polyline points="${r.map(p => `${x(p.date).toFixed(1)},${y(p.depth_cm).toFixed(1)}`).join(' ')}" fill="none" stroke="var(--snow)" stroke-width="2" stroke-linejoin="round"/>
        ${r.map(p => `<circle cx="${x(p.date).toFixed(1)}" cy="${y(p.depth_cm).toFixed(1)}" r="2.5" fill="var(--snow)"><title>${T.day(p.date)}: ${T.snow(p.depth_cm, u)}</title></circle>`).join('')}
        <text x="${P.l}" y="${H - 3}">${T.day(s.recent[0].date)}</text><text x="${W - P.r}" y="${H - 3}" text-anchor="end">${T.day(s.recent[s.recent.length - 1].date)}</text></svg></div>
      <p class="note">${T.imp(u) ? 'Inches' : 'Centimetres'} on the ground. Lines bridge days without a reading.</p>
      ${s.rose_cm > 2 * s.analysis_cm + 2 ? `<p>The map misses snow up here: since ${T.day(s.since)} the stake rose ${T.snow(s.rose_cm, u)} in all, while the snowfall analysis has only ${T.snow(s.analysis_cm, u)} falling there. Expect summits to have had more than the snowfall layers show.</p>` : ''}`;
  }

  function avalanche(a) {
    if (!a) return '<h2>Avalanche danger</h2><p>The Mount Washington forecast could not be loaded. Check <a href="https://www.mountwashingtonavalanchecenter.org/" target="_blank" rel="noopener">their site</a>.</p>';
    const rated = a.level > 0;
    return `<h2>Avalanche danger</h2><p><b>${esc(a.zone)}</b>: <span class="danger" style="background:${esc(a.color)};color:${a.level >= 1 && a.level <= 3 ? '#191919' : '#fff'}">${rated ? `${a.level} ${esc(a.danger)}` : 'No rating'}</span>
        ${a.expired ? '<span class="snow-old">This forecast has expired.</span>' : ''}</p>
      ${a.warning ? '<p class="snow-old">An avalanche warning or special product is in effect.</p>' : ''}
      ${rated ? '' : `<p>No rating does not mean no danger: the center is ${a.off_season ? 'out of season' : 'not issuing daily ratings yet'}.</p>`}
      ${a.bottom_line ? `<p>${esc(a.bottom_line)}</p>` : `<p>${esc(a.advice)}</p>`}
      <p class="note">Issued ${T.dayHour(a.issued)}${a.expires ? `, valid to ${T.dayHour(a.expires)}` : ''}. <a href="${esc(/^https:\/\//.test(a.link) ? a.link : 'https://www.mountwashingtonavalanchecenter.org/')}" target="_blank" rel="noopener">${esc(a.center)}</a></p>
      <p class="note">It covers only the Presidential Range. No avalanche danger rating is shown for Vermont, but avalanches do happen there, for example in Smugglers' Notch. NWS Burlington has an <a href="https://www.weather.gov/btv/AvalancheWeather" target="_blank" rel="noopener">avalanche weather page</a>: weather for judging it yourself, not a rating.</p>`;
  }

  // ---------------------------------------------------------- report for one spot
  let shown = null, request = 0;
  async function report(lat, lon, elev, name) {
    const mine = ++request, box = tabEl.querySelector('#snow-report');
    ctx.showTab('ski');
    if (!inArea(lon, lat)) {
      shown = null;
      box.innerHTML = '<div class="snow-report"><p>That spot is outside the area with snow data (Vermont and most of New Hampshire).</p></div>';
      return;
    }
    if (ctx.PHONE.matches) ctx.setSheet('half');
    marker?.remove();
    marker = new ctx.maplibregl.Marker({ color: '#2453a8' }).setLngLat([lon, lat]).addTo(map);
    box.innerHTML = '<div class="snow-report"><p class="note">Loading the snow report…</p></div>';
    box.scrollIntoView({ block: 'start' });
    try {
      const q = new URLSearchParams({ lat: lat.toFixed(5), lon: lon.toFixed(5), ...(elev != null && { elev: Math.round(elev) }) });
      const d = await ctx.json(`api/snow/point?${q}`);
      if (mine !== request) return;
      shown = { d, name };
      renderReport();
      for (let i = 0; i < 4 && shown.d.weather?.near; i++) {   // drawn from the next cell's weather; this one's own is on its way
        await new Promise(r => setTimeout(r, 2500));
        if (mine !== request) return;
        const own = await ctx.json(`api/snow/point?${q}`).catch(() => null);
        if (mine !== request) return;
        if (own?.weather && !own.weather.near) { shown = { d: own, name }; renderReport(); }
      }
    } catch (e) {
      if (mine !== request) return;
      shown = null;
      box.innerHTML = `<div class="snow-report"><p>No snow report here: ${esc(e.message)}.</p></div>`;
    }
  }
  ctx.snowReport = report;

  // ---------------------------------------------------------- the next 10 days at one place: a chart (spot report and resort page)
  /** Fill el with a 10-day chart for this place: snow bars in the map's snowfall colours, chance, rain, low and high. */
  async function snowDays(el, lat, lon, elev, have = null) {   // have: days already at hand ({days, elev, source, fetched}): no request
    if (!el) return;
    let d = have;
    if (!d) el.innerHTML = '<p class="note">Loading the next 10 days…</p>';
    if (!d && inArea(lon, lat)) {   // the spot's hourly forecast (cached, within the weather budget) has 8 days: only ask for 10 where it has none
      const p = await ctx.json(`api/snow/point?lat=${lat.toFixed(4)}&lon=${lon.toFixed(4)}${elev != null ? `&elev=${Math.round(elev)}` : ''}`).catch(() => null);
      const ahead = (p?.weather?.daily || []).filter(x => x.forecast);
      if (ahead.length >= 3) d = { days: ahead.map(x => ({ ...x, chance: x.chance ?? null })), elev: p.elev, source: `${p.weather.source}, from the hourly forecast`, fetched: p.weather.fetched };
    }
    if (!d) try { d = await ctx.json(`api/snow/days?lat=${lat.toFixed(4)}&lon=${lon.toFixed(4)}${elev != null ? `&elev=${Math.round(elev)}` : ''}`); }
    catch (e) { el.innerHTML = '<p class="note">No 10-day forecast right now. Try again in a little while.</p>'; console.warn('10 days', e.message); return; }
    const u = U(), F = T.imp(u), days = d.days, W = Math.max(300, el.clientWidth || 340), cw = W / days.length, BAR = 70, TOP = 30, H = TOP + BAR + 58;
    const v = cm => (F ? cm / 2.54 : cm), most = Math.max(F ? 4 : 10, ...days.map(x => v(x.snow_cm || 0)));
    const scale = (info?.layers || []).find(l => l.kind === 'fall' && l.scale)?.scale || [];
    const colour = cm => { const x = v(cm); let c = '#6aa2e2'; for (const s of scale) if (x >= s.from) c = s.color; return c; };
    const day = t => new Date(`${t}T12:00`);
    let svg = '';
    days.forEach((x, i) => {
      const cx = i * cw + cw / 2, h = x.snow_cm > 0 ? Math.max(2, v(x.snow_cm) / most * BAR) : 0, wd = day(x.date).toLocaleDateString(undefined, { weekday: 'short' });
      svg += `<text x="${cx}" y="12" class="d-wd${i === 0 ? ' on' : ''}">${i === 0 ? 'Today' : esc(wd)}</text>`
        + `<text x="${cx}" y="24" class="d-pc">${x.chance != null ? `${x.chance}%` : ''}</text>`
        + (h ? `<rect x="${cx - cw * .32}" y="${TOP + BAR - h}" width="${cw * .64}" height="${h}" rx="3" fill="${colour(x.snow_cm)}"/>` : `<line x1="${cx - cw * .25}" x2="${cx + cw * .25}" y1="${TOP + BAR - .5}" y2="${TOP + BAR - .5}" class="d-zero"/>`)
        + (x.snow_cm >= .25 ? `<text x="${cx}" y="${TOP + BAR - h - 4}" class="d-sn">${T.snow(x.snow_cm, u, false)}</text>` : '')
        + `<text x="${cx}" y="${TOP + BAR + 14}" class="d-rn">${x.rain_mm >= 1 ? `${F ? (x.rain_mm / 25.4).toFixed(2).replace(/^0/, '') : Math.round(x.rain_mm)} rain` : ''}</text>`
        + `<text x="${cx}" y="${TOP + BAR + 32}" class="d-hi">${T.temp(x.tmax, u).replace(/[FC]$/, '')}</text><text x="${cx}" y="${TOP + BAR + 48}" class="d-lo">${T.temp(x.tmin, u).replace(/[FC]$/, '')}</text>`;
    });
    el.innerHTML = `<p class="d-title"><b>Next ${days.length} days</b> <small>snow in ${F ? 'inches' : 'cm'}, chance of snow or rain, high / low at ${T.height(d.elev, u)}</small></p>
      <svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" class="snow-days" role="img" aria-label="${esc(days.map(x => `${x.date}: ${T.snow(x.snow_cm, u)} snow, ${T.temp(x.tmin, u)} to ${T.temp(x.tmax, u)}`).join('; '))}">${svg}</svg>
      <p class="note">${esc(d.source)}, fetched ${T.ago(d.fetched)}. Past a few days these are trends, not amounts.</p>`;
  }
  ctx.snowDays = snowDays;

  function renderReport() {
    const { d, name } = shown, u = U(), w = d.weather, a = d.analysis, box = tabEl.querySelector('#snow-report');
    const seen = new Map(d.observed_days.map(x => [x.date, x.snow_cm])), i = d.info;
    const t = (x, k) => (x ? `${T.dayHour(x[k])}${x.old ? ' (old)' : ''}` : 'never loaded');
    box.innerHTML = `<div class="snow-report"><div class="top"><div><h2>${esc(name || 'Snow report')}</h2><small>${T.height(d.elev, u)} · ${d.lat.toFixed(4)}, ${d.lon.toFixed(4)}</small></div>
        <button class="close" type="button" aria-label="Close report">✕</button></div>
      ${a ? `<p>${T.describe(a, u).join(' ')}</p>` : '<p>Hourly weather is not available right now, so there is no analysis.</p>'}
      <dl class="stats" style="margin:12px 0">
        <div><dt>On the ground</dt><dd>${T.snow(d.now.depth_est_cm, u)}</dd></div><div><dt>Fell in 72 h</dt><dd>${T.snow(d.now.snow72_cm, u)}</dd></div><div><dt>Next 48 h</dt><dd>${T.range([d.now.fc48_cm, d.now.hrrr48_cm], u)}</dd></div></dl>
      <p class="note">Depth as of ${t(i.depth_est_cm, 'valid_to')}; the SNODAS model alone says ${T.snow(d.now.depth_cm, u)}. Snowfall to ${t(i.snow72_cm, 'valid_to')}.</p>
      <div id="snow-days" class="snow-days-box"></div>
      ${w ? `<div class="snow-chart" id="snow-hours"></div><div class="scroll"><table><tr><th>Day</th><th>Fell (analysis)</th><th>Snow (model)</th><th>Rain</th><th>Low / high</th><th>Gust</th></tr>
        ${w.daily.map(x => dayRow(x, u, seen.get(x.date) ?? null)).join('')}</table></div>
      ${a.crusts.length ? `<p style="margin-top:8px"><b>Layers, newest first</b></p>${[...a.crusts].reverse().map(c => `<p>${c.kind[0].toUpperCase()}${c.kind.slice(1)} from ${T.dayHour(c.formed)}, now under ${T.snow(c.buried_cm, u)} of later snow (before settling).</p>`).join('')}` : ''}
      <p class="note">This is a model, not a snow pit: the weather is for a cell about 3 to 5 km wide, moved from ${T.height(w.model_elev, u)} to this height. Trees, sun, and small terrain change everything.
        Wind is for open ground at this height; woods see far less. "Analysis" days end at 7 am. Weather fetched ${T.ago(w.fetched)}${w.near ? ', for a place nearby: updating' : ''}. <a href="https://open-meteo.com/">Weather data by Open-Meteo.com</a></p>` : ''}</div>`;
    box.querySelector('.close').addEventListener('click', () => { shown = null; request++; box.innerHTML = ''; marker?.remove(); marker = null; });
    if (w) drawHours(box.querySelector('#snow-hours'), w, u);
    snowDays(box.querySelector('#snow-days'), d.lat, d.lon, d.elev);
  }

  /** Four small charts with one time axis: temperature, snow, rain, wind. */
  function drawHours(box, w, u) {
    const h = w.hourly, N = h.time.length, W = Math.max(280, box.clientWidth || 340), P = { l: 34, r: 6 }, RH = 58, GAP = 24, F = T.imp(u);
    const c3 = k => { const o = []; for (let i = 0; i < N; i += 3) { const s = h[k].slice(i, i + 3).filter(v => v != null); o.push(s.length ? s.reduce((p, q) => p + q, 0) : null); } return o; };
    const rows = [
      { name: `Temperature, °${F ? 'F' : 'C'}`, lines: [{ v: h.temp.map(x => (x == null ? null : F ? x * 1.8 + 32 : x)), c: 'var(--temp)' }], ref: F ? 32 : 0 },
      { name: `Snow, ${F ? 'in' : 'cm'} per 3 h`, bars: c3('snow').map(x => x && x / (F ? 2.54 : 1)), c: 'var(--snow)' },
      { name: `Rain, ${F ? 'in' : 'mm'} per 3 h`, bars: c3('rain').map(x => x && x / (F ? 25.4 : 1)), c: 'var(--rain)' },
      { name: `Wind (solid) and gusts (faint), ${F ? 'mph' : 'km/h'}`, zero: true, lines: [{ v: h.gust.map(x => x && x * (F ? 2.23694 : 3.6)), c: 'var(--wind)', o: .4 }, { v: h.wind.map(x => x && x * (F ? 2.23694 : 3.6)), c: 'var(--wind)' }] },
    ];
    const X = i => P.l + (W - P.l - P.r) * i / (N - 1), H = rows.length * (RH + GAP) + 18;
    let svg = `<rect class="future" x="${X(w.now_index)}" y="0" width="${W - P.r - X(w.now_index)}" height="${H - 18}"/>`;
    rows.forEach((r, k) => {
      const y0 = k * (RH + GAP) + GAP, vals = (r.bars || r.lines.flatMap(l => l.v)).filter(v => v != null);
      const ticks = ctx.niceTicks(r.bars || r.zero ? 0 : Math.min(...vals), Math.max(...vals, r.bars ? (F ? .1 : 1) : -99), 2), lo = ticks[0], hi = ticks[ticks.length - 1];
      const Y = v => y0 + RH - RH * (v - lo) / (hi - lo || 1);
      svg += `<text class="title" x="${P.l}" y="${y0 - 8}">${r.name}</text>` + ticks.map(v => `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${P.l - 5}" y="${Y(v) + 3.5}" text-anchor="end">${+v.toFixed(2)}</text>`).join('');
      if (r.ref != null && r.ref > lo && r.ref < hi) svg += `<line class="now" x1="${P.l}" x2="${W - P.r}" y1="${Y(r.ref)}" y2="${Y(r.ref)}"/><text x="${W - P.r}" y="${Y(r.ref) - 3}" text-anchor="end">freezing</text>`;
      if (r.bars) {
        const bw = Math.max(1.2, X(3) - X(0) - 1);
        svg += r.bars.map((v, i) => (v > 0 ? `<rect x="${X(i * 3)}" y="${Y(v)}" width="${bw}" height="${Math.max(.5, Y(0) - Y(v))}" fill="${r.c}"/>` : '')).join('');
      } else for (const l of r.lines) {
        let path = '', pen = false;
        l.v.forEach((v, i) => { if (v == null) { pen = false; return; } path += `${pen ? 'L' : 'M'}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`; pen = true; });
        svg += `<path d="${path}" fill="none" stroke="${l.c}" stroke-opacity="${l.o || 1}" stroke-width="${l.o ? 1.5 : 2}" stroke-linejoin="round"/>`;
      }
    });
    const step = Math.ceil(N / 24 / Math.floor(W / 62)) * 24;
    let first = h.time.findIndex(t => new Date(t * 1000).getHours() === 0);
    for (let i = first; i < N; i += step) svg += `<text x="${X(i)}" y="${H - 4}">${new Date(h.time[i] * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}</text>`;
    svg += `<line class="now" x1="${X(w.now_index)}" x2="${X(w.now_index)}" y1="0" y2="${H - 18}"/><text x="${X(w.now_index) + 3}" y="9">forecast</text><line class="cross" y1="0" y2="${H - 18}" visibility="hidden"/>`;
    box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Hourly temperature, snow, rain and wind; the table below has daily values">${svg}</svg><div class="tip" hidden></div>`;
    const tip = box.querySelector('.tip'), cross = box.querySelector('.cross');
    const move = e => {
      const b = box.getBoundingClientRect(), i = Math.max(0, Math.min(N - 1, Math.round(((e.clientX - b.left) * W / b.width - P.l) / (W - P.l - P.r) * (N - 1))));
      const k = Math.floor(i / 3) * 3, sum = key => h[key].slice(k, k + 3).reduce((p, q) => p + (q || 0), 0);
      cross.setAttribute('x1', X(i)); cross.setAttribute('x2', X(i)); cross.setAttribute('visibility', 'visible');
      tip.hidden = false;
      tip.style.left = `${Math.max(90, Math.min(b.width - 90, X(i) * b.width / W))}px`;
      tip.innerHTML = `<b>${T.dayHour(h.time[i])}</b>${i >= w.now_index ? ' (forecast)' : ''}<br>${T.temp(h.temp[i], u)}, wind ${h.dir[i] == null ? '' : T.compass(h.dir[i])} ${T.wind(h.wind[i], u, false)}, gust ${T.wind(h.gust[i], u)}<br>3 h: snow ${T.snow(sum('snow'), u)}, rain ${T.water(sum('rain'), u)}`;
    };
    const out = () => { tip.hidden = true; cross.setAttribute('visibility', 'hidden'); };
    box.addEventListener('pointermove', move); box.addEventListener('pointerdown', move); box.addEventListener('pointerleave', out);
  }

  // the units button belongs to the app; redraw after it has changed state.units
  $('units').addEventListener('click', () => setTimeout(() => {
    ctx.refreshLegend(); draw(); drawStations();
    if (skiData) renderSki();
    if (shown) renderReport();
  }));
  let wide = innerWidth;
  addEventListener('resize', () => { if (innerWidth !== wide && shown?.d.weather) { wide = innerWidth; renderReport(); } });
}
