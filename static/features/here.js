// What's here: press and hold the map for half a second (mouse or finger), or right-click, and a small card
// says what this spot is like: elevation and slope, trees, snow, land, trail, parking, any mapped ski line, and on a river
// or stream how high it is running (the nearest USGS gauge, from /api/swims/water).
// Data comes from /api/here (app/features/here.py). Other features can open it with:
//   window.dispatchEvent(new CustomEvent('trackmap:here', { detail: { lat, lon, name } }))

import { copy, placeHash, readHash, share } from './_share.js';
import { snow as snowText, height, hour } from './_snow_text.js';
import { opennessText } from './land.js';
import { waterHtml } from './_water_text.js';
import { inArea } from '../area.js';

const HOLD_MS = 500, WATER_PX = 14, MOVE_PX = 10, SUPPRESS_MS = 600;

export async function init(ctx) {
  const { map, maplibregl, esc, fmt, $ } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/here.css' }));

  const root = document.createElement('div');
  root.className = 'here';
  let popup = null, req = 0, cur = null;     // cur: { data, lat, lon, name } of the open card
  let press = null;                          // a pending one-finger hold: { x, y, ll, timer }
  let heldAt = 0;                            // when the last hold fired
  let suppressUntil = 0;                     // the click a hold leaves behind must not select a track
  const busy = () => ctx.currentTab() === 'plan';

  // ------------------------------------------------ the card
  function open(lat, lon, name) {
    const mine = ++req;
    cur = null;
    if (ctx.PHONE.matches) ctx.setSheet('peek');   // the card needs the map above the sheet
    const old = popup;
    popup = null;
    old?.remove();
    root.innerHTML = '<p class="here-wait">Looking…</p>';
    // Open toward the roomier side of the map (above the point, unless the phone sheet is in the way) and size the card to fit.
    // On a phone the point is centred first, so the card has the room above the sheet.
    const phone = ctx.PHONE.matches;
    const box = map.getContainer().getBoundingClientRect(), pin = name ? 44 : 6;    // a named spot has a pin on it
    const bottom = phone ? innerHeight * .66 : box.bottom;          // the top of the sheet once it has gone down to "peek"
    const y = phone ? bottom - 56 : map.project([lon, lat]).y;      // phone: move the spot just above the sheet
    if (phone) map.easeTo({ center: [lon, lat], padding: { top: 0, right: 0, bottom: 0, left: 0 }, offset: [0, y - box.height / 2], duration: 250 });
    const top = box.top + y;
    const above = top - box.top - 96 - pin, below = bottom - top - 26;
    const anchor = above >= below ? 'bottom' : 'top';
    const p = new maplibregl.Popup({ className: 'here-pop', maxWidth: '300px', closeOnClick: false, focusAfterOpen: false, anchor, offset: anchor === 'bottom' ? pin : 10 })
      .setLngLat([lon, lat]).setDOMContent(root).addTo(map);
    p.getElement().style.setProperty('--here-max', `${Math.max(160, Math.round(anchor === 'bottom' ? above : below))}px`);
    popup = p;
    p.on('close', () => { if (popup === p) { popup = null; cur = null; req++; } });   // closed with its x
    // The water under the finger: a finger's width on the ground, and brooks only where the map draws them (zoom 12 up).
    const z = map.getZoom(), mpp = 40075016 * Math.cos(lat * Math.PI / 180) / (512 * 2 ** z);
    const reach = Math.min(300, Math.max(15, (phone ? 2 : 1) * WATER_PX * mpp));
    ctx.json(`api/here?lat=${lat.toFixed(6)}&lon=${lon.toFixed(6)}&reach=${reach.toFixed(0)}&streams=${z >= 12}`).then(data => {
      if (mine !== req) return;
      cur = { data, lat, lon, name };
      render();
      if (data.water) flowOf(data.water, mine);
    }).catch(e => {
      if (mine !== req) return;
      root.innerHTML = `<p class="here-wait">Couldn't look up this spot: ${esc(e.message)}.</p>`;
    });
  }

  // How high the river is: asked for after the card is up, since it goes out to USGS.
  async function flowOf(w, mine) {
    const q = new URLSearchParams({ lat: w.lat, lon: w.lon, river: w.name || '' });
    const f = await ctx.json(`api/swims/water?${q}`).catch(() => null);
    if (mine !== req || !cur) return;
    cur.flow = f || false;
    render();
  }
  const link = (url, text) => `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>`;

  // Under 160 m "0.0 mi" says nothing: give feet or metres instead.
  const dist = m => (m >= 160 ? fmt.dist(m) : ctx.state.units === 'imperial' ? `${Math.round(m * 3.28084 / 10) * 10} ft` : `${Math.round(m / 10) * 10} m`);

  function rows(d) {
    const u = ctx.state.units, out = [];
    const row = (label, html) => { if (html) out.push(`<div class="here-row"><dt>${esc(label)}</dt><dd>${html}</dd></div>`); };

    const w = d.water;
    if (w) {
      const what = w.name || (w.kind === 'river' ? 'Unnamed river' : 'Unnamed stream');
      const flow = cur.flow === undefined ? '<small>Checking the river…</small>'
        : cur.flow ? `<small>${waterHtml(cur.flow, u, link, { own: w.kind === 'river' ? 'river' : 'stream' })}</small>` : '<small>No river level to show here right now.</small>';
      row('Water', `${esc(what)}${flow}`);
    }

    const f = d.forest;
    if (f) row('Trees', [
      f.type,
      opennessText(f.openness, f.type, f.openness_from !== 'lidar'),
      f.type !== 'Open ground' && f.canopy_pct != null && `${f.canopy_pct}% canopy`,
      f.type !== 'Open ground' && f.height_m > 2 && `${height(f.height_m, u)} tall`,
    ].filter(Boolean).map(esc).join(' · '));

    const s = d.snow;
    if (s) {
      const bits = [];
      if (s.depth_cm != null) bits.push(`${snowText(s.depth_cm, u)} on the ground${s.as_of ? ` ${hour(s.as_of)}` : ''}`);
      if (s.since_cm >= 1) bits.push(`${snowText(s.since_cm, u)} more since then, by the weather model`);
      else if (s.snow72_cm != null) bits.push(`${snowText(s.snow72_cm, u)} new in the 72 h before`);
      if (s.fc48_cm != null) bits.push(`${snowText(s.fc48_cm, u)} forecast, next 48 h`);
      row('Snow', bits.map(esc).join('<br>'));
    }

    const l = d.land;
    if (l) row('Land', esc([l.access_label, l.name].filter(Boolean).join(' · ')));

    for (const n of d.notices || []) row('Notice', `${esc(n.name)}<small>${esc(n.note)}</small>`);

    if (d.trail) row('Trail', esc(`${d.trail.name || 'Unnamed trail'} · ${dist(d.trail.distance_m)} away`));

    if (d.parking) row('Parking', `${esc(`${d.parking.name || 'Parking'} · ${dist(d.parking.distance_m)} away`)}<small>Nobody has confirmed it is plowed</small>`);

    return out.join('');
  }

  function render() {
    if (!cur) return;
    const { data: d, lat, lon, name } = cur;
    const t = d.terrain;
    const u = ctx.state.units;
    const parts = [];
    if (t?.elev_m != null) parts.push(fmt.elev(t.elev_m));
    if (t?.slope_deg != null) parts.push(`${Math.round(t.slope_deg)}°${t.aspect ? ` facing ${t.aspect}` : ''}`);
    const summary = parts.join(' · ');
    const title = name || summary || 'This spot';
    const sub = name && summary ? `<p class="here-sub">${esc(summary)}</p>` : '';
    const steep = t?.slope_deg != null && t.slope_deg >= 30 && t.slope_deg <= 45
      ? '<p class="here-steep">Steep enough to avalanche</p>' : '';
    const ski = d.ski_line
      ? `<p class="here-ski">${d.ski_line.distance_m <= 60 ? 'On a ski line the finder picked' : `${dist(d.ski_line.distance_m)} from a ski line the finder picked`}: ${esc(d.ski_line.name || 'unnamed')}</p>` : '';
    const drive = d.parking ? [d.parking.lat, d.parking.lon] : [lat, lon];
    const snowOk = typeof ctx.snowReport === 'function';
    const r = rows(d), body = r || summary || ski ? `<dl class="here-rows">${r}</dl>` : '';

    root.innerHTML = `
      <div class="here-card">
        <h2 class="here-title">${esc(title)}</h2>${sub}${steep}
        ${ski}
        ${body || (inArea(lon, lat) ? '<p class="here-sub">Nothing is known about this spot.</p>'
          : '<p class="here-sub">Outside the area this map covers (Vermont, most of New Hampshire, New York\'s lake shore): no terrain, trees, land or snow here.</p>')}
        <div class="here-acts">
          <button type="button" data-act="snow" ${snowOk ? '' : 'disabled'}>Snow report</button>
          <button type="button" data-act="plan">Plan from here</button>
          <button type="button" data-act="copy">Copy</button>
          <button type="button" data-act="share">Share</button>
          <a class="here-btn" href="https://www.google.com/maps/dir/?api=1&destination=${drive[0]},${drive[1]}" target="_blank" rel="noopener">Drive</a>
        </div>
      </div>`;
  }

  // Tapping a button: the buttons live in the card, so one listener on the root does for all renders.
  root.addEventListener('click', async e => {
    const b = e.target.closest('button[data-act]');
    if (!b || !cur) return;
    const { lat, lon, name, data } = cur;
    if (b.dataset.act === 'snow') {
      ctx.snowReport(lat, lon, data.terrain?.elev_m ?? undefined, name || undefined);
    } else if (b.dataset.act === 'plan') {
      window.dispatchEvent(new CustomEvent('trackmap:plan', {
        detail: { name: name || 'From the map', profile: 'ski', points: [{ lat, lon, straight: false }] },
      }));
    } else if (b.dataset.act === 'share') {
      share(ctx, placeHash(lat, lon, map.getZoom()), name || 'A spot on the map');
    } else if (b.dataset.act === 'copy') {
      const ok = await copy(`${lat.toFixed(5)}, ${lon.toFixed(5)}`);
      b.textContent = ok ? 'Copied' : 'Copy failed';
      setTimeout(() => { b.textContent = 'Copy'; }, 1500);
    }
  });

  // Units switch: re-draw the open card in the new units (the page changes state.units on the same click).
  $('units').addEventListener('click', () => setTimeout(() => { if (popup && cur) render(); }, 0));

  // a shared link to a place: go there and open its card
  const arrive = () => {
    const at = readHash(location.hash)?.at;
    if (!at) return;
    const [lat, lon, zoom] = at;
    map.jumpTo({ center: [lon, lat], zoom });
    open(lat, lon);
  };
  addEventListener('hashchange', arrive);
  map.loaded() ? arrive() : map.once('load', arrive);

  // ------------------------------------------------ triggers
  const visible = () => !busy();

  // a layer describing spots (land, terrain, tree types) answers the hold if it is on; else this card
  const hold = (point, ll) => { if (!ctx.mapHold({ point, lngLat: ll, originalEvent: null })) open(ll.lat, ll.lng); };
  map.on('contextmenu', e => {
    e.originalEvent?.preventDefault();      // no browser menu over the map
    if (!visible() || performance.now() - heldAt < 1000) return;   // Android sends this after a long press too
    hold(e.point, e.lngLat);
  });
  // mouse: hold the button still for half a second
  map.on('mousedown', e => {
    cancel();
    if (!visible() || e.originalEvent.button !== 0 || e.originalEvent.target.closest?.('.maplibregl-marker, .maplibregl-popup')) return;
    const p = { x: e.point.x, y: e.point.y, ll: e.lngLat };
    p.timer = setTimeout(() => { press = null; heldAt = performance.now(); suppressUntil = performance.now() + SUPPRESS_MS + 2000; hold(p, p.ll); }, HOLD_MS);
    press = p;
  });
  map.on('mousemove', e => { if (press && moved(e.point, press) >= MOVE_PX) cancel(); });
  map.on('mouseup', () => { cancel(); if (performance.now() - heldAt < 3000) suppressUntil = performance.now() + SUPPRESS_MS; });

  const cancel = () => { if (press) { clearTimeout(press.timer); press = null; } };
  const moved = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);

  map.on('touchstart', e => {
    cancel();
    if (!visible() || !e.points || e.points.length !== 1) return;   // a second finger cancels, as does any pinch
    const p = { x: e.point.x, y: e.point.y, ll: e.lngLat };
    p.timer = setTimeout(() => {
      press = null;
      heldAt = performance.now();
      suppressUntil = Infinity;            // until the finger lifts
      navigator.vibrate?.(15);
      hold(p, p.ll);
    }, HOLD_MS);
    press = p;
  });
  map.on('touchmove', e => {
    if (!press) return;
    if (!e.points || e.points.length !== 1 || moved(e.point, press) >= MOVE_PX) cancel();
  });
  map.on('touchend', () => {
    cancel();
    if (suppressUntil === Infinity) suppressUntil = performance.now() + SUPPRESS_MS;
  });
  map.on('touchcancel', () => { cancel(); suppressUntil = 0; });
  map.on('movestart', cancel);            // drag, zoom, rotate

  ctx.onMapClick(() => performance.now() < suppressUntil);   // true = used: no track is picked

  window.addEventListener('trackmap:here', e => {
    const { lat, lon, name } = e.detail || {};
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
    // whoever sent this may be flying there: the card is sized for where the spot ends up
    // a spot off the screen: go there first
    if (!map.isMoving() && !map.getBounds().contains([lon, lat])) map.easeTo({ center: [lon, lat], zoom: Math.max(map.getZoom(), 13), duration: 700 });
    setTimeout(() => (map.isMoving() ? map.once('moveend', () => setTimeout(open, 30, lat, lon, name || null)) : open(lat, lon, name || null)), 60);
  });
}
