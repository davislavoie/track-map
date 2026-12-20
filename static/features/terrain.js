// Terrain layers: slope angle, aspect, cast shadows at any time, hours of sun, and a tap readout.
// The server sends one small file per tile and day with a sun/shade bit for every pixel and time step, so moving the
// time slider only repaints tiles in the browser.

const PLANE = 256 * 256 / 8; // bytes per time step
const SHADE = [16, 20, 52, 150];
const SHADE32 = new Uint32Array(new Uint8Array(SHADE).buffer)[0]; // whole pixels at a time
// hours of sun: [up to, label, colour]
export const HOURS = [
  [0.01, 'none', '#2d1e5f'], [1, '< 1', '#5b2a86'], [2, '1–2', '#93308c'], [4, '2–4', '#cb4679'],
  [6, '4–6', '#ed7953'], [8, '6–8', '#fca636'], [Infinity, '8+', '#f5ec5a'],
];
const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
const HOUR_RGB = HOURS.map(h => rgb(h[2]));

/** RGBA pixels for one time step. The last plane says where there is data. */
export function shadePixels(planes, step) {
  const out = new Uint32Array(65536), a = step * PLANE, valid = planes.length - PLANE;
  for (let b = 0; b < PLANE; b++) {
    const dark = planes[valid + b] & ~planes[a + b];
    if (dark) for (let k = 0; k < 8; k++) if (dark & (128 >> k)) out[b * 8 + k] = SHADE32;
  }
  return new Uint8ClampedArray(out.buffer);
}

/** Hours of sun per pixel (-1 = no data). */
export function sunHours(planes, stepMinutes) {
  const out = new Float32Array(65536), steps = planes.length / PLANE - 1;
  for (let b = 0; b < PLANE; b++) {
    let all = 0; // steps when the whole byte is in the sun: most of them
    for (let s = 0; s < steps; s++) {
      const v = planes[s * PLANE + b];
      if (v === 255) all++;
      else if (v) for (let k = 0; k < 8; k++) if (v & (128 >> k)) out[b * 8 + k]++;
    }
    for (let k = 0; k < 8; k++) out[b * 8 + k] += all;
  }
  for (let i = 0; i < 65536; i++) out[i] = planes[steps * PLANE + (i >> 3)] & (128 >> (i & 7)) ? out[i] * stepMinutes / 60 : -1;
  return out;
}

export function hourPixels(planes, stepMinutes) {
  const h = sunHours(planes, stepMinutes), out = new Uint8ClampedArray(65536 * 4);
  for (let i = 0; i < 65536; i++) {
    if (h[i] < 0) continue;
    const c = HOUR_RGB[HOURS.findIndex(x => h[i] < x[0])];
    out[i * 4] = c[0]; out[i * 4 + 1] = c[1]; out[i * 4 + 2] = c[2]; out[i * 4 + 3] = 165;
  }
  return out;
}

const today = () => new Date().toLocaleDateString('en-CA', { timeZone: 'America/New_York' });
const COMPASS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
const minutes = t => +t.slice(0, 2) * 60 + +t.slice(3);

export async function init(ctx) {
  const { map, maplibregl, esc, fmt } = ctx;
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = 'features/terrain.css';
  document.head.append(link);

  const info = await ctx.json('api/terrain/info');
  if (!info.built.slope) return; // nothing to show until the pipeline has run
  const api = new URL('api/terrain/', document.baseURI).href;
  const on = { slope: false, aspect: false, shade: false, hours: false };
  const sun = { date: today(), step: 0, day: null };

  // ---------------------------------------------------------- tiles
  const cache = new Map(); // date/z/x/y -> {data: Promise<Uint8Array | null>, waiting, done, stop}, oldest first
  async function planes(key, signal) {
    let t = cache.get(key);
    if (t) cache.delete(key);
    else {
      const stop = new AbortController();
      t = { waiting: 0, done: false, stop };
      t.data = fetch(`${api}sun/${key}?v=${info.version}`, { signal: stop.signal }).then(async r => {
        if (r.status !== 204 && !r.ok) throw new Error(`sun tile ${r.status}`);
        const d = r.status === 204 ? null : new Uint8Array(await r.arrayBuffer());
        t.done = true;
        return d;
      });
      t.data.catch(() => cache.get(key) === t && cache.delete(key));
    }
    cache.set(key, t);
    if (cache.size > 120) cache.delete(cache.keys().next().value);
    t.waiting++;
    signal?.addEventListener('abort', () => { // moved away before it arrived: don't keep the server busy with it
      if (--t.waiting || t.done) return;
      cache.delete(key);
      t.stop.abort();
    }, { once: true });
    return t.data;
  }
  // tmsun://shade/<date>/<step>/z/x/y and tmsun://hours/<date>/0/z/x/y
  maplibregl.addProtocol('tmsun', async ({ url }, abort) => {
    const [kind, date, step, z, x, y] = url.slice('tmsun://'.length).split('/');
    const p = await planes(`${date}/${z}/${x}/${y}`, abort?.signal);
    const px = !p ? new Uint8ClampedArray(65536 * 4) : kind === 'shade' ? shadePixels(p, +step) : hourPixels(p, info.step_minutes);
    return { data: await createImageBitmap(new ImageData(px, 256, 256)) };
  });

  const urls = {
    slope: () => `${api}slope/{z}/{x}/{y}.png?v=${info.version}`,
    aspect: () => `${api}aspect/{z}/{x}/{y}.png?v=${info.version}`,
    shade: () => `tmsun://shade/${sun.date}/${sun.step}/{z}/{x}/{y}`,
    hours: () => `tmsun://hours/${sun.date}/0/{z}/{x}/{y}`,
  };
  function draw() {
    for (const k of Object.keys(on)) {
      const id = `terrain-${k}`, fixed = k === 'slope' || k === 'aspect', want = on[k] && (fixed || sun.day);
      if (fixed && ctx.showSource(id, want)) continue; // slope and aspect keep their tiles when hidden
      // shadows and sun hours are removed instead: their URLs carry the date, so they are rebuilt from sun.date
      if (!want) {
        if (map.getLayer(id)) map.removeLayer(id);
        if (map.getSource(id)) map.removeSource(id);
      } else if (!map.getSource(id)) {
        map.addSource(id, { type: 'raster', tiles: [urls[k]()], tileSize: 256, minzoom: 9, maxzoom: 15, bounds: info.bounds, attribution: esc(info.attribution) });
        map.addLayer({ id, type: 'raster', source: id, paint: { 'raster-fade-duration': 0, 'raster-resampling': 'linear' } }, ctx.belowTracks());
      }
    }
  }
  ctx.onStyle(draw);

  let pending = null;
  function repaint() { // at most ~16 times a second while dragging; the last position always gets drawn
    pending ??= setTimeout(() => {
      pending = null;
      for (const k of ['shade', 'hours']) map.getSource(`terrain-${k}`)?.setTiles([urls[k]()]);
    }, 60);
  }

  // ---------------------------------------------------------- date and time bar
  const bar = document.createElement('div');
  bar.className = 'sunbar'; bar.hidden = true;
  bar.innerHTML = `<div class="sunbar-row">
      <input type="date" aria-label="Date" min="1950-01-01" max="2100-12-31">
      <button type="button" class="pill" data-play aria-label="Play the day">▶</button>
      <output></output>
    </div>
    <input type="range" min="0" step="1" aria-label="Time of day">
    <p></p>`;
  document.body.append(bar);
  const [dateEl, range] = bar.querySelectorAll('input'), out = bar.querySelector('output'), note = bar.querySelector('p');
  const playBtn = bar.querySelector('[data-play]');
  dateEl.value = sun.date;

  function label() {
    const d = sun.day;
    if (!d) return;
    const az = d.azimuth[sun.step];
    out.textContent = on.shade ? `${d.times[sun.step]} · sun ${Math.round(d.altitude[sun.step])}° up in the ${COMPASS[Math.round(az / 45) % 8]}` : 'Whole day';
    range.setAttribute('aria-valuetext', out.textContent);
    note.textContent = `Sunrise ${d.sunrise}, sunset ${d.sunset} on flat ground. Bare terrain: trees are not included.`;
  }
  function setStep(i) { sun.step = i; range.value = i; label(); repaint(); }
  async function setDate(date) {
    sun.date = date;
    let d;
    try { d = await ctx.json(`api/terrain/sun/${date}`); } catch (e) { note.textContent = `Couldn't load sun times: ${e.message}`; return; }
    if (sun.date !== date) return; // changed again meanwhile
    const now = new Date().toLocaleTimeString('en-GB', { timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit' });
    let want = sun.day ? minutes(sun.day.times[sun.step]) : minutes(now);
    if (!sun.day && (want < minutes(d.times[0]) || want > minutes(d.times.at(-1)))) want = 720;
    const gap = d.times.map(t => Math.abs(minutes(t) - want));
    sun.day = d;
    range.max = d.times.length - 1;
    setStep(gap.indexOf(Math.min(...gap)));
    draw();
  }
  let timer = null;
  function play(go) {
    clearInterval(timer); timer = null;
    playBtn.textContent = go ? '❚❚' : '▶';
    playBtn.setAttribute('aria-label', go ? 'Pause' : 'Play the day');
    if (go) timer = setInterval(() => setStep((sun.step + 1) % sun.day.times.length), 250);
  }
  range.addEventListener('input', () => { play(false); setStep(+range.value); });
  dateEl.addEventListener('change', () => dateEl.value && dateEl.checkValidity() && setDate(dateEl.value));
  playBtn.addEventListener('click', () => sun.day && play(!timer));

  // ---------------------------------------------------------- layers menu
  const swatch = (c, t) => `<span class="sw"><i style="background:${c}"></i>${t}</span>`;
  const toggle = (k, v) => {
    on[k] = v;
    const sunny = on.shade || on.hours;
    bar.hidden = !sunny; range.hidden = playBtn.hidden = !on.shade;
    if (!on.shade) play(false);
    if (sunny && !sun.day) setDate(sun.date); // draws when the times are in
    else label();
    draw();
    if (!Object.values(on).some(Boolean)) popup?.remove();
  };
  const slopes = info.slope_classes.map(([lo, c], i, a) => swatch(c, a[i + 1] ? `${lo}–${a[i + 1][0] - 1}°` : `${lo}°+`)).join('');
  const add = (k, o) => ctx.addLayerToggle({ id: `terrain-${k}`, group: 'Terrain', show: () => toggle(k, true), hide: () => toggle(k, false), ...o });
  add('slope', {
    label: 'Slope angle', desc: '20° and steeper. Most slab avalanches start at 30–45°', exclusive: 'terrain-colour',
    legend: `<div class="sws">${slopes}</div><small>Clear = under 20°. From a 10 m model: short cliffs and rolls can be steeper than shown.</small>`,
  });
  add('aspect', {
    label: 'Aspect', desc: 'Which way slopes of 10° or more face', exclusive: 'terrain-colour',
    legend: `<div class="sws">${info.aspect_colors.map((c, i) => swatch(c, COMPASS[i])).join('')}</div>`,
  });
  if (info.built.horizon) {
    add('shade', {
      label: 'Shadows', desc: 'Cast by the terrain at any date and time. No trees', exclusive: 'terrain-sun',
      legend: `<div class="sws">${swatch(`rgba(${SHADE.slice(0, 3)},${SHADE[3] / 255})`, 'no direct sun')}</div><small>Bare terrain, no trees or clouds</small>`,
    });
    add('hours', {
      label: 'Hours of sun', desc: 'Direct sun on the chosen date, if the sky is clear. No trees', exclusive: 'terrain-sun',
      legend: `<div class="sws">${HOURS.map(h => swatch(h[2], h[1])).join('')}</div><small>Hours, bare terrain, clear sky</small>`,
    });
  }

  // ---------------------------------------------------------- tap readout, while one of these layers is on
  let popup = null, asked = 0;
  function shelterText(s) {
    const e = Object.entries(s).filter(x => x[1] != null).sort((a, b) => b[1] - a[1]);
    const good = e.filter(x => x[1] >= 8).slice(0, 4).map(x => x[0]), open = e.filter(x => x[1] <= 0).map(x => x[0]);
    return [good.length ? `Most sheltered from ${good.join(', ')} wind` : 'Little shelter from any wind',
      open.length && `exposed to ${open.join(', ')}`].filter(Boolean).join('; ');
  }
  /** On a phone the legend and time bar leave no room for a popup, so there it's a card at the top with a dot on the map. */
  function phoneCard(at) {
    const card = document.createElement('div'), dot = document.createElement('div');
    card.className = 'terrain-card'; dot.className = 'terrain-dot';
    const marker = new maplibregl.Marker({ element: dot }).setLngLat(at).addTo(map);
    const me = {
      setHTML(h) {
        card.innerHTML = `<button type="button" aria-label="Close">✕</button>${h}`;
        card.firstChild.addEventListener('click', () => me.remove());
        return me;
      },
      remove() { card.remove(); marker.remove(); },
    };
    document.body.append(card);
    return me;
  }
  /** Open upwards unless near the top, and away from the sides: the time bar and panel cover part of the map. */
  function popupAt(e) {
    if (ctx.PHONE.matches) return phoneCard(e.lngLat);
    const { x, y } = e.point;
    const anchor = (y > 230 ? 'bottom' : 'top') + (x < 552 ? '-left' : x > innerWidth - 140 ? '-right' : '');
    return new maplibregl.Popup({ maxWidth: '270px', className: 'terrain-popup', anchor }).setLngLat(e.lngLat).addTo(map);
  }
  ctx.onMapHold(e => {   // a hold, not a click: a click only picks tracks and pins
    if (!Object.values(on).some(Boolean)) return false;
    const r = 8, box = [[e.point.x - r, e.point.y - r], [e.point.x + r, e.point.y + r]];
    if (map.getLayer('tracks-hit') && map.queryRenderedFeatures(box, { layers: ['tracks-hit'] }).length) return false; // tracks win
    const { lng, lat } = e.lngLat, me = ++asked;
    const [w, s, east, n] = info.bounds;
    if (lng < w || lng > east || lat < s || lat > n) return false;
    popup?.remove();
    popup = popupAt(e).setHTML('Reading the terrain…');
    ctx.json(`api/terrain/point?lat=${lat.toFixed(5)}&lon=${lng.toFixed(5)}&date=${sun.date}`).then(d => {
      if (me !== asked) return;
      const day = new Date(`${d.date}T12:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
      popup.setHTML(`<b>${esc(fmt.elev(d.elevation_m))} · ${d.slope_deg}°${d.aspect ? ` facing ${d.aspect}` : ', flat'}</b>
        <p>${d.sun_hours} h of direct sun on ${esc(day)}${d.sun_spans.length ? `: ${d.sun_spans.map(x => x.join('–')).join(', ')}` : ''}</p>
        <p>${esc(shelterText(d.shelter_deg))}</p><small>${esc(d.note)}</small>`);
    }).catch(err => me === asked && popup.setHTML(`No terrain reading here: ${esc(err.message)}`));
    return true;
  });
}
