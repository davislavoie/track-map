// Place search: type a name or a coordinate in the Activities search box and jump there. Results come from /api/places (app/features/places.py).
const ICON = {
  peak: '<path d="M2.5 17 9 6l4 6 2.5-3.5L18 17z" />',
  trail: '<path d="M3 10h3M8.5 10h3M14 10h3" />',
  ski: '<path d="M3.5 15 14.5 4M7 18.5 17.5 7.5" /><circle cx="16" cy="3.8" r="1.2" class="fill" />',
  parking: '<rect x="3" y="3" width="14" height="14" rx="3" /><path d="M8 14V6h2.6a2.4 2.4 0 0 1 0 4.8H8" />',
  hut: '<path d="M3.5 16.5V9.5L10 4l6.5 5.5v7z" /><path d="M8.5 16.5v-4h3v4" />',
  water: '<path d="M10 3.2c-2.6 3.4-5.2 6.4-5.2 9a5.2 5.2 0 0 0 10.4 0c0-2.6-2.6-5.6-5.2-9z" />',
  pin: '<path d="M10 17.5c-.5-.6-5.5-6.1-5.5-9.3a5.5 5.5 0 0 1 11 0c0 3.2-5 8.7-5.5 9.3z" /><circle cx="10" cy="8.2" r="1.9" class="fill" />',
};
const ICON_OF = { peak: 'peak', saddle: 'peak', trail: 'trail', ski: 'ski', line: 'ski', resort: 'ski', parking: 'parking', trailhead: 'pin', hut: 'hut', water: 'water' };
const svg = kind => `<svg class="ico" viewBox="0 0 20 20" aria-hidden="true">${ICON[ICON_OF[kind]] || ICON.pin}</svg>`;

const DEBOUNCE = 90;   // the server answers in ~2 ms; most of the wait was this
const PEEK = 0.34;   // about the phone sheet's middle size (a third of the screen) plus a margin

export function init(ctx) {
  const { map, esc, fmt, $, PHONE } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/places.css' }));
  const input = $('search');
  const list = $('list');
  if (!input || !list) return console.error('places: the Activities search is missing');
  input.placeholder = ctx.MINE ? 'Search activities and places' : 'Search places';

  const box = document.createElement('section');
  box.id = 'places';
  box.className = 'places';
  box.hidden = true;
  box.setAttribute('aria-labelledby', 'places-title');
  box.innerHTML = '<h3 id="places-title">Places</h3><ul class="places-list" role="listbox" aria-labelledby="places-title"></ul>';
  list.before(box);
  const ul = box.querySelector('ul');

  let results = [], active = -1, timer = 0, seq = 0, pin = null;

  // ------------------------------------------------------------ search box
  function hide() {
    results = []; active = -1;
    box.hidden = true;
    ul.innerHTML = '';
  }
  function draw() {
    box.hidden = !results.length;
    ul.innerHTML = results.map((p, i) => `
      <li role="presentation"><button class="place${i === active ? ' on' : ''}" role="option" aria-selected="${i === active}" data-i="${i}">
        ${svg(p.kind)}
        <span class="nm">${esc(p.name)}</span>
        <span class="sub">${esc(p.label)}${p.ele_m != null ? ` · ${esc(fmt.elev(p.ele_m))}` : ''}</span>
      </button></li>`).join('');
  }
  const cache = new Map();
  async function run(q) {
    const me = ++seq;
    const c = map.getCenter();
    const params = new URLSearchParams({ q, lat: c.lat.toFixed(4), lon: c.lng.toFixed(4) });
    let data = cache.get(q.toLowerCase());   // typed before (backspacing, retyping): no wait at all
    if (!data) { try { data = await ctx.json(`api/places?${params}`); } catch { data = null; } if (data) { cache.set(q.toLowerCase(), data); if (cache.size > 200) cache.delete(cache.keys().next().value); } }
    if (me !== seq || input.value.trim() !== q) return;   // stale: the box has moved on
    results = data?.places || [];
    active = -1;
    draw();
  }
  input.addEventListener('input', () => {
    clearTimeout(timer);
    const q = input.value.trim();
    seq++;                       // whatever is in flight is now stale
    if (q.length < 2) return hide();
    timer = setTimeout(() => run(q), DEBOUNCE);
  });
  input.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (!input.value && box.hidden) return;
      e.preventDefault();
      clearTimeout(timer); seq++;
      input.value = '';
      hide();
      input.dispatchEvent(new Event('input'));   // the activity filter clears too
      return;
    }
    if (box.hidden || !results.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const n = results.length;
      active = e.key === 'ArrowDown' ? (active + 1) % n : (active <= 0 ? n - 1 : active - 1);
      draw();
      ul.querySelector('.on')?.scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter') {
      e.preventDefault();
      choose(results[active >= 0 ? active : 0]);
    }
  });
  ul.addEventListener('click', e => {
    const b = e.target.closest('.place');
    if (b) choose(results[+b.dataset.i]);
  });
  // a real mouse only, and no redraw: iOS fires a synthetic mousemove before the click, and rebuilding the list then replaced the
  // row under the finger, so the first tap was lost (Davis had to tap results twice, 31 Dec)
  ul.addEventListener('pointermove', e => {
    if (e.pointerType !== 'mouse') return;
    const b = e.target.closest('.place');
    if (!b || +b.dataset.i === active) return;
    active = +b.dataset.i;
    for (const x of ul.querySelectorAll('.place')) { const on = +x.dataset.i === active; x.classList.toggle('on', on); x.setAttribute('aria-selected', on); }
  });

  // ------------------------------------------------------------ going there
  // Room the panel takes up now, so the spot lands in the visible part of the map.
  function padding() {
    if (PHONE.matches) return { top: 70, left: 30, right: 30, bottom: Math.round(PEEK * innerHeight) + 24 };
    return { top: 70, right: 70, bottom: 50, left: $('panel').getBoundingClientRect().right + 40 };
  }
  function drop(p) {
    pin?.marker.remove();
    const el = document.createElement('div');
    el.className = 'place-wrap';   // MapLibre positions this element with a transform, so the drop animation goes on the inside
    el.innerHTML = `<div class="place-stack"><div class="place-pin"><span class="pin-name">${esc(p.name)}</span><button class="pin-x" type="button" aria-label="Remove ${esc(p.name)} marker">×</button></div><span class="place-dot" aria-hidden="true"></span></div>`;
    // iOS: the map's touch handling inside a marker can swallow the click, so the × acts on the touch itself (pointerup) too
    const x = el.querySelector('.pin-x'), close = e => { e.preventDefault(); e.stopPropagation(); pin?.marker.remove(); pin = null; };
    x.addEventListener('pointerup', close); x.addEventListener('click', close);
    for (const ev of ['pointerdown', 'touchstart', 'mousedown', 'dblclick']) el.addEventListener(ev, e => e.stopPropagation(), { passive: true });
    const marker = new ctx.maplibregl.Marker({ element: el, anchor: 'bottom' }).setLngLat([p.lon, p.lat]).addTo(map);
    pin = { marker };
  }
  function fly(p) {
    if (p.bbox) return ctx.fitTo(p.bbox);
    map.flyTo({ center: [p.lon, p.lat], zoom: p.kind === 'town' ? 12.5 : 14, padding: padding(), duration: 1400, essential: true });
  }
  function choose(p) {
    if (!p) return;
    hide();
    ctx.endSearch?.({ restore: false, clear: false });   // phone: search closes, the field keeps the name
    input.blur();
    if (p.resort) {   // one of our resorts: its page in the Resorts tab (it flies there itself)
      pin?.marker.remove(); pin = null;
      window.dispatchEvent(new CustomEvent('trackmap:resort', { detail: p.resort }));
      return;
    }
    if (p.line) {   // a finder's line: the Ski tab opens it, as from a share link
      const h = `#/line/${encodeURIComponent(p.line)}`;
      if (location.hash === h) dispatchEvent(new HashChangeEvent('hashchange')); else location.hash = h;
      return;
    }
    if (PHONE.matches) ctx.setSheet('peek');
    // on phones the sheet is still moving to peek: let it settle before the map looks at the panel
    setTimeout(() => {
      fly(p);
      drop(p);   // no spot card: spot info is press-and-hold only (Davis, 29 Dec); it covered the pin's × and ate the next tap
    }, PHONE.matches ? 280 : 0);
  }
}
