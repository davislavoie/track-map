// The frame around the map: round buttons beside the panel, pills along the top, the Map settings card, and the panel's three
// sizes. It knows nothing about single features; they come in through layers, pills, toolbar and dock (see ctx in app.js).
import { PHOTOS } from './basemaps.js';

const I = (d, o = '') => `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" ${o}>${d}</svg>`;
export const ICONS = {
  plus: I('<path d="M12 5v14M5 12h14"/>'), minus: I('<path d="M5 12h14"/>'),
  locate: I('<circle cx="12" cy="12" r="6.5"/><circle cx="12" cy="12" r="2" fill="currentColor"/><path d="M12 2.5v3M12 18.500v3M2.500 12h3M18.500 12h3"/>'),
  compass: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M12 3l4 8H8z" fill="var(--sun)"/><path d="M12 21l-4-8h8z" fill="currentColor" opacity=".45"/></svg>',
  layers: I('<path d="M12 4l8.500 4.500L12 13 3.500 8.500z"/><path d="M3.500 13L12 17.500 20.500 13"/>'),
  close: I('<path d="M6 6l12 12M18 6L6 18"/>'), down: I('<path d="M6 9l6 6 6-6"/>'), left: I('<path d="M15 5l-7 7 7 7"/>'), right: I('<path d="M9 5l7 7-7 7"/>'),
  wide: I('<path d="M14 5h5v5M19 5l-6 6M10 19H5v-5M5 19l6-6"/>'), narrow: I('<path d="M19 10h-5V5M14 10l6-6M5 14h5v5M10 14l-6 6"/>'),
  search: I('<circle cx="11" cy="11" r="6.500"/><path d="M16 16l4.500 4.500"/>'),
  sports: I('<circle cx="9" cy="9" r="5"/><circle cx="15" cy="15" r="5"/>'), photo: I('<rect x="3.500" y="5" width="17" height="14" rx="2.500"/><circle cx="9" cy="10" r="1.600"/><path d="M5 17l5-4 3 2.500 3-3 3.500 3.500"/>'),
};

// Order and grouping of the settings card. Layers that aren't listed land in "More".
const SECTIONS = [
  ['Your activities', ['my-tracks', 'heatmap', 'photos', 'planned-routes']],
  ['Find your line', ['powder', 'tree-gaps', 'land-open', 'osm-traces', 'tree-types', 'zones', 'land-ski']],
  ['Snow and weather', ['snow-depth', 'snow-fall', 'snow-wind', 'snow-temp', 'snow-radar', 'snow-stations', 'cams']],
  ['Terrain', ['terrain-slope', 'terrain-aspect', 'terrain-shade', 'terrain-hours']],
  ['On the ground', ['pois', 'land-access', 'land-trails', 'land-forest', 'land-notices', 'land-cliffs']],
];
const HIDDEN = ['resorts', 'land-parking'];   // inside Places now; the parking layer is still switched on by the spot finder
const SHORT = { 'my-tracks': 'My tracks', heatmap: 'Heatmap', photos: 'Photos', 'planned-routes': 'My routes', 'tree-gaps': 'Tree gaps', 'osm-traces': 'GPS traces', 'land-open': 'Open trees', 'tree-types': 'Tree types', 'land-ski': 'Ski lines', resorts: 'Resorts', zones: 'Ski zones', powder: 'Powder',
  'snow-depth': 'Depth', 'snow-fall': 'Snowfall', 'snow-wind': 'Wind', 'snow-temp': 'Temp', 'snow-radar': 'Radar', 'snow-stations': 'Stations', cams: 'Webcams', 'terrain-slope': 'Slope', 'terrain-aspect': 'Aspect', 'terrain-shade': 'Shadows', 'terrain-hours': 'Sun hours',
  'land-access': 'Public land', 'land-parking': 'Parking', 'land-trails': 'Trails', 'land-forest': 'Forest', 'land-notices': 'Rules', 'land-cliffs': 'Cliffs', pois: 'Places' };
const DETAILS = ['map-names', 'map-roads', 'map-contours'];
const BASE_NAMES = [['winter', 'Winter'], ['satellite', 'Satellite'], ['mono', 'Mono'], ['topo', 'Topo']];

export function createUi({ map, state, esc, $, PHONE, layers, setLayer, setBase, toggle3D, locate, onPanel, onGo }) {
  const root = document.documentElement, body = document.body;

  // ------------------------------------------------ round buttons
  const round = (id, label, icon, cls = '') => `<button id="${id}" class="round ${cls}" type="button" title="${label}" aria-label="${label}">${icon}</button>`;
  // One column down the right edge: zoom (desktop only), layers, 3D, locate, compass; then My routes (addPill side 'float').
  // Create route sits alone at the bottom right (side 'corner', #map-bottom).
  $('map-top').innerHTML = `<div class="round-pair">${round('zoom-in', 'Zoom in', ICONS.plus)}${round('zoom-out', 'Zoom out', ICONS.minus)}</div>${round('layers-btn', 'Map settings', ICONS.layers + '<span class="lbl">Map</span>')}${round('terrain', '3D view', '3D', 'word')}${round('locate', 'Where am I', ICONS.locate)}${round('compass', 'North up', ICONS.compass)}`;
  $('zoom-in').onclick = () => map.zoomIn(); $('zoom-out').onclick = () => map.zoomOut();
  $('locate').onclick = locate;
  $('compass').onclick = () => map.easeTo({ bearing: 0, ...(state.terrain ? {} : { pitch: 0 }), duration: 500 });
  map.on('rotate', () => { $('compass').firstElementChild.style.transform = `rotate(${-map.getBearing()}deg)`; });
  $('terrain').onclick = toggle3D;
  const show3D = () => { $('terrain').textContent = state.terrain ? '2D' : '3D'; $('terrain').title = state.terrain ? 'Back to a flat map' : '3D view: right-drag or two fingers to tilt and turn'; $('terrain').setAttribute('aria-pressed', state.terrain); };

  // ------------------------------------------------ the panel: normal, wide or hidden (only the small search button; a computer starts this way)
  let size = 'normal';
  function setPanel(next) {
    if (next === size) return;
    size = next;
    body.classList.toggle('panel-hidden', size === 'hidden');
    body.classList.toggle('panel-wide', size === 'wide');
    $('panel').inert = size === 'hidden' && !PHONE.matches;
    drawHandle();
    for (const t of [280, 700]) setTimeout(() => { dispatchEvent(new Event('resize')); map.resize(); onPanel?.(size); }, t);   // charts fit the new width once it is there
  }
  function drawHandle() {
    const b = (act, label, icon) => `<button type="button" data-size="${act}" title="${label}" aria-label="${label}">${icon}</button>`;
    $('panel-handle').innerHTML = size === 'hidden' ? b('normal', 'Show the panel', ICONS.right)
      : size === 'wide' ? b('normal', 'Back to the small panel', ICONS.narrow) : b('hidden', 'Hide the panel (F)', ICONS.left) + b('wide', 'Make the panel wide (W)', ICONS.wide);
  }
  $('panel-handle').addEventListener('click', e => { const b = e.target.closest('button'); if (b) setPanel(b.dataset.size); });
  $('mini-search').innerHTML = `${ICONS.search}<span>Search</span>`;
  $('mini-search').onclick = () => { setPanel('normal'); setTimeout(() => $('search').focus(), 280); };
  document.addEventListener('keydown', e => {
    if (e.ctrlKey || e.metaKey || e.altKey || PHONE.matches || e.target.closest?.('input, textarea, select, [contenteditable], dialog')) return;
    if (e.key === 'f') setPanel(size === 'hidden' ? 'normal' : 'hidden');
    if (e.key === 'w') setPanel(size === 'wide' ? 'normal' : 'wide');
  });
  drawHandle();

  // ------------------------------------------------ where the buttons go
  // Phone: one round column on the right, Create route alone at the bottom right. Computer: Create route at the bottom right too,
  // with its word (Davis, 30 Dec), My routes at the top right, Map and 3D at the bottom left, zoom / locate / compass small on the right.
  const actions = Object.assign(document.createElement('div'), { id: 'map-actions' }), style = Object.assign(document.createElement('div'), { id: 'map-style' });
  body.append(actions, style);
  // Phone (FINAL-SPEC "Map buttons"): one glass capsule top right, Layers · Locate · 3D, the compass under it. Fixed: the sheet
  // never moves them (Davis, 31 Dec); Create route, My routes, Sun & Moon, About and the sport filter live in the sheet instead.
  const cluster = Object.assign(document.createElement('div'), { id: 'map-cluster', className: 'glass-stack' });
  function place() {
    const el = id => document.getElementById(id);
    if (PHONE.matches) {
      $('map-top').prepend(cluster);
      cluster.append(...['layers-btn', 'locate', 'terrain'].map(el).filter(Boolean));
    } else {
      cluster.remove();
      if (el('locate')) $('map-top').insertBefore(el('locate'), el('compass'));
      style.append(...['layers-btn', 'terrain'].map(el).filter(Boolean));
      actions.append(...['pill-my-routes'].map(el).filter(Boolean));
    }
    if (el('pill-create-route')) $('map-bottom').append(el('pill-create-route'));
    if (el('pill-my-routes') && PHONE.matches) $('map-top').append(el('pill-my-routes'));   // hidden there (style.css): the Routes tab has them
  }
  PHONE.addEventListener('change', () => { place(); if (PHONE.matches && size === 'hidden') setPanel('normal'); });
  place();
  // ------------------------------------------------ pills
  let menu = null;   // the open drop-down: {pill, el}
  function closeMenu() { if (!menu) return; menu.el.hidden = true; menu.pill.setAttribute('aria-expanded', 'false'); menu = null; }
  // side: 'float' is a round icon button in the right column, 'corner' a round one at the bottom right, anything else a pill in the top bar.
  function addPill({ id, label, icon = '', primary = false, side = 'left', onClick, menu: el }) {
    const round = side === 'float' || side === 'corner';
    const b = document.createElement('button');
    b.type = 'button'; b.id = `pill-${id}`; b.className = `${round ? 'round' : 'pill-btn'} ${primary ? 'primary' : ''}`;
    b.set = (text, on = false, clear = null) => {
      b.innerHTML = round ? `${icon}<span class="lbl">${esc(text)}</span>` : `${icon}<span>${esc(text)}</span>${clear ? `<i class="x" role="button" aria-label="Clear">${ICONS.close}</i>` : el ? ICONS.down : ''}`;
      b.classList.toggle('on', on); b.clear = clear;
      b.title = text; b.setAttribute('aria-label', text);   // the phone shows only the icon
    };
    b.set(label);
    if (el) { el.classList.add('pill-menu'); el.hidden = true; body.append(el); b.setAttribute('aria-expanded', 'false'); }
    b.addEventListener('click', e => {
      if (b.clear && e.target.closest('.x')) { b.clear(); return; }
      if (!el) return onClick?.(e);
      const was = menu?.pill === b;
      closeMenu();
      if (was) return;
      const r = b.getBoundingClientRect();
      el.hidden = false; el.style.top = `${r.bottom + 8}px`;
      el.style.left = `${Math.max(10, Math.min(r.left, innerWidth - el.offsetWidth - 10))}px`;
      b.setAttribute('aria-expanded', 'true'); menu = { pill: b, el };
    });
    $(side === 'float' ? 'map-top' : side === 'corner' ? 'map-bottom' : 'pills').append(b);
    place();
    return b;
  }
  document.addEventListener('pointerdown', e => {
    if (menu && !menu.el.contains(e.target) && !menu.pill.contains(e.target)) closeMenu();
    if (PHONE.matches && !$('settings').hidden && e.target.closest('#map') ) openSettings(false);   // the pop-up: tap the map to close
  });

  /** A floating bar in place of the pills (route building), and a bar along the bottom of the map. null puts things back. */
  function setToolbar(el) { $('toolbar').replaceChildren(...(el ? [el] : [])); $('toolbar').hidden = !el; $('pills').hidden = !!el; }
  const dockSize = new ResizeObserver(() => root.style.setProperty('--dock', `${$('dock').hidden || PHONE.matches ? 0 : $('dock').offsetHeight + 10}px`));
  // On a phone, a bar marked data-full (weather, webcam viewer) takes the whole bottom of the screen: the panel with the search bar
  // slides away while it is up and comes back when it closes.
  const fullDock = () => body.classList.toggle('dock-full', PHONE.matches && [...docks.values()].some(d => d.hasAttribute('data-full')));
  PHONE.addEventListener('change', () => { const all = [...docks]; docks.clear(); all.forEach(([k, d]) => setDock(d, k)); });
  // Several bars can be up at once (weather layer, Sun & Moon, route stats, fly-through): each has a key, the newest is at the bottom.
  const docks = new Map();
  // Phone: bars go in the sheet under its header (#sheet-dock); style.css shows each on its own page (weather on Weather, Sun & Moon on
  // its page, route stats on Routes, the rest everywhere). data-full ones (webcam viewer) cover the whole screen until closed.
  function setDock(el, key = 'main') {
    if (el && docks.get(key) === el && el.isConnected) return;   // the same bar again (it re-renders itself): keep its place
    docks.delete(key);
    if (el) { docks.set(key, el); el.dataset.dockKey = key; }
    const phone = PHONE.matches, all = [...docks.values()], strip = phone ? all.filter(d => !d.hasAttribute('data-full')) : [], main = all.filter(d => !strip.includes(d));
    const fill = (box, list) => { box.replaceChildren(...list.flatMap((d, i) => (i ? [Object.assign(document.createElement('hr'), { className: 'dock-gap' }), d] : [d]))); box.hidden = !list.length; };
    fill($('dock'), main); fill($('sheet-dock'), strip);
    fullDock();
    root.style.setProperty('--dock', main.length && !phone ? `${$('dock').offsetHeight + 10}px` : '0px');
    if (el) $('dock').scrollTop = $('dock').scrollHeight;   // the bar just opened is the one to see
  }
  dockSize.observe($('dock'));

  // ------------------------------------------------ map settings
  const tile = (id, name, on, kind) => `<button type="button" class="tile ${on ? 'on' : ''}" data-${kind}="${id}" aria-pressed="${on}"><img src="tiles/${id}.jpg" alt="" width="64" height="64" loading="lazy"><span>${esc(name)}</span></button>`;
  function renderSettings() {
    const known = new Set([...SECTIONS.flatMap(s => s[1]), ...DETAILS, ...HIDDEN]), by = new Map(layers.map(l => [l.id, l]));
    const rest = layers.filter(l => !known.has(l.id)).map(l => l.id), box = $('layers');
    const block = ([title, ids]) => {
      const have = ids.map(i => by.get(i)).filter(Boolean);
      if (!have.length) return '';
      const on = have.filter(l => l.on && (l.controls || l.legend));
      return `<section><h3>${title}</h3><div class="tiles">${have.map(l => tile(l.id, SHORT[l.id] || l.label, l.on, 'layer')).join('')}</div>
        ${on.map(l => `<div class="layer-more"><b>${esc(l.label)}</b>${l.desc ? `<p>${esc(l.desc)}</p>` : ''}<div data-controls="${l.id}"></div>${l.legend ? `<div class="layer-legend">${typeof l.legend === 'function' ? l.legend() : l.legend}</div>` : ''}</div>`).join('')}</section>`;
    };
    const at = box.scrollTop;
    const photo = !['winter', 'mono'].includes(state.base) ? '' : `<label class="photo-year">Winter photos <select data-photo>${[['', 'Snow model only'], ...Object.entries(PHOTOS).map(([y, [cm]]) => [y, `Leaf-off ${y}, ${state.units === 'imperial' ? (cm >= 30 ? '1 ft' : '6 in') : `${cm} cm`}`])]
      .map(([v, t]) => `<option value="${v}" ${String(state.photo || '') === v ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></label>`;
    box.innerHTML = `<section><h3>Map type</h3><div class="tiles">${BASE_NAMES.map(([k, n]) => tile(k, n, state.base === k, 'base')).join('')}</div>${photo}</section>
      ${SECTIONS.map(block).join('')}${block(['More', rest])}
      <section><h3>Details</h3>${DETAILS.map(i => by.get(i)).filter(Boolean).map(l => `<label class="switch"><span>${esc(l.label)}</span><input type="checkbox" role="switch" data-detail="${l.id}" ${l.on ? 'checked' : ''}></label>`).join('')}</section>
      <section class="settings-foot">${document.getElementById('tab-weather') ? '<button type="button" class="row-link" data-go="weather">Weather forecast <span aria-hidden="true">›</span></button>' : ''}${document.getElementById('pill-about') ? '<button type="button" class="row-link" data-go="about">About this map <span aria-hidden="true">›</span></button>' : ''}</section>`;
    for (const l of layers) if (l.on && l.controls) box.querySelector(`[data-controls="${l.id}"]`)?.append(l.controls);
    box.scrollTop = at;
    const shown = layers.filter(l => l.on && l.legend);
    $('legend').hidden = !shown.length || !$('settings').hidden;
    const lg = $('legend'), open = lg.classList.contains('open');
    lg.innerHTML = `<button type="button" class="legend-chip" aria-expanded="${open}">Legend</button>` + shown.map(l => `<div><b>${esc(l.label)}</b>${typeof l.legend === 'function' ? l.legend() : l.legend}</div>`).join('');
    $('layers-btn').classList.toggle('on', !$('settings').hidden);
  }
  $('legend').addEventListener('click', e => {   // phones: the legend folds to a chip
    const c = e.target.closest('.legend-chip');
    if (c) c.setAttribute('aria-expanded', $('legend').classList.toggle('open'));
  });
  function openSettings(open) { $('settings').hidden = !open; renderSettings(); }
  $('settings-close').innerHTML = ICONS.close;
  $('settings-close').onclick = () => openSettings(false);
  $('layers-btn').onclick = () => openSettings($('settings').hidden);
  $('layers').addEventListener('click', e => {
    const go = e.target.closest('[data-go]')?.dataset.go;
    if (go) { openSettings(false); if (go === 'about') document.getElementById('pill-about')?.click(); else onGo?.(go); return; }
    const b = e.target.closest('.tile');
    if (!b) return;
    if (b.dataset.base) { setBase(b.dataset.base); renderSettings(); }
    else setLayer(b.dataset.layer, !layers.find(l => l.id === b.dataset.layer).on);
  });
  $('layers').addEventListener('change', e => {
    if (e.target.dataset.detail) setLayer(e.target.dataset.detail, e.target.checked);
    if ('photo' in e.target.dataset) { state.photo = e.target.value; localStorage.setItem('winter-photo', state.photo); setBase(state.base); }
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') { if (menu) closeMenu(); else if (!$('settings').hidden) openSettings(false); } });

  let toastTimer;
  function toast(text) {
    $('toast').textContent = text; $('toast').hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4500);
  }
  show3D();
  if (!PHONE.matches) setPanel('hidden');
  return { addPill, closeMenu, setToolbar, setDock, setPanel, panelSize: () => size, renderSettings, show3D, toast, openSettings };
}
