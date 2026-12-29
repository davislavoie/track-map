// Webcams on the map, like a ski weather app: small live stills pinned where the cams are, and a viewer along the bottom.
// Resort and summit cams come with the own map only (showing them publicly takes each owner's permission); the DOTs' road
// cameras (New England 511) are on both. Data: GET api/cams, stills: api/cams/<id>.jpg (app/features/cams.py).
// Zoomed out, the stills that would overlap give way to small camera dots (resorts before roads); a tap on either opens the viewer.

const ICON = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7h12v10H3z"/><path d="M15 10l6-3v10l-6-3"/></svg>';
const THUMBS_FROM = 7.5;           // zoom: below this, dots only
const REFRESH = 5 * 6e4;           // ms: new stills while the layer is on

export function init(ctx) {
  const { map, maplibregl, esc, PHONE } = ctx;
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/cams.css' }));
  let on = false, cams = null, groups = [], markers = new Map(), open = null, tick = 0, timer = null, loading = null;

  const bucket = () => Math.floor(Date.now() / REFRESH);
  const stillUrl = (c, size = 'small') => `api/cams/${encodeURIComponent(c.id)}.jpg?${size === 'large' ? 'size=large&' : ''}t=${size === 'large' ? Math.floor(Date.now() / 6e4) : bucket()}`;
  const ago = t => { if (!t) return ''; const m = Math.round((Date.now() / 1e3 - t) / 60); return m < 2 ? 'just now' : m < 90 ? `${m} min ago` : `${Math.round(m / 60)} h ago`; };

  async function load() {
    if (cams) return;
    loading ||= ctx.json('api/cams').then(d => {
      cams = d.cams;
      const by = new Map();
      for (const c of cams) { if (!by.has(c.group)) by.set(c.group, []); by.get(c.group).push(c); }
      // the still on the map: a snow stake or summit if there is one, else the first with a picture
      groups = [...by.values()].map(list => {
        const withStill = list.filter(c => c.still), best = withStill.find(c => /stake|summit|peak|top/i.test(c.label)) || withStill[0];
        return { id: list[0].group, cams: list, face: best || null, lat: list[0].lat, lon: list[0].lon, place: list[0].place, kind: list[0].kind,
                 rank: list[0].kind === 'road' ? 2 : 1 };
      });
    }).finally(() => { loading = null; });
    return loading;
  }

  // ---------------------------------------------------------- pins
  function pinEl(g) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = `cam-pin cam-${g.kind}`;
    b.setAttribute('aria-label', `${g.place}: ${g.cams.length > 1 ? `${g.cams.length} webcams` : g.cams[0].label}`);
    b.innerHTML = `<span class="cam-frame"><img alt="" decoding="async"><i class="cam-wait">${ICON}</i>${g.cams.length > 1 ? `<b class="cam-n">${g.cams.length}</b>` : ''}</span><span class="cam-dot">${ICON}</span>`;
    const img = b.querySelector('img');
    img.onload = () => b.classList.add('loaded');
    img.onerror = () => {   // a road still not read yet (503) or a cam that is down: try again a little later
      b.classList.remove('loaded');
      if (!on) return;
      const n = +(img.dataset.tries || 0) + 1;
      img.dataset.tries = n;
      if (n < 6) setTimeout(() => { if (on && img.isConnected && g.face) img.src = `${stillUrl(g.face)}&r=${n}`; }, 8000 * n);
      else { g.face = g.cams.find(c => c.still && c !== g.face) || null; if (!g.face) b.classList.add('dead'); place(); }   // this cam is down: another of the place's, or a dot
    };
    b.addEventListener('click', e => { e.stopPropagation(); view(g); });
    return b;
  }

  function place() {   // which pins show a still and which a dot: greedy, best first, no two stills overlapping
    if (!on || !groups.length) return;
    const z = map.getZoom(), b = map.getBounds(), w = PHONE.matches ? 104 : 132, h = PHONE.matches ? 70 : 86, pad = 6;
    const box = map.getContainer().getBoundingClientRect(), taken = [];
    const visible = groups.filter(g => b.contains([g.lon, g.lat]));
    visible.sort((x, y) => x.rank - y.rank || (open?.id === y.id) - (open?.id === x.id));
    const keep = new Set();
    for (const g of visible) {
      keep.add(g.id);
      let m = markers.get(g.id);
      if (!m) {
        m = new maplibregl.Marker({ element: pinEl(g), anchor: 'bottom' }).setLngLat([g.lon, g.lat]).addTo(map);
        markers.set(g.id, m);
      }
      const p = map.project([g.lon, g.lat]), r = [p.x - w / 2 - pad, p.y - h - pad, p.x + w / 2 + pad, p.y + pad];
      const room = z >= THUMBS_FROM && g.face && r[2] > 0 && r[0] < box.width && !taken.some(t => r[0] < t[2] && r[2] > t[0] && r[1] < t[3] && r[3] > t[1]);
      const el = m.getElement();
      el.classList.toggle('thumb', !!room);
      el.classList.toggle('on', open?.id === g.id);
      el.style.zIndex = room ? 1 : 0;   // under the dock (z 2) and the panel; resorts come first in the DOM order anyway
      if (room) {
        taken.push(r);
        const img = el.querySelector('img'), want = stillUrl(g.face);
        if (!img.src.includes(want)) { img.dataset.tries = 0; img.src = want; }
      }
    }
    for (const [id, m] of markers) if (!keep.has(id)) { m.remove(); markers.delete(id); }
  }
  map.on('moveend', () => { if (on) place(); });

  // ---------------------------------------------------------- the viewer (bottom bar)
  const dock = document.createElement('div');
  dock.className = 'cam-view';
  dock.setAttribute('data-full', '');   // a phone gives it the whole bottom of the screen (ui.js setDock)
  dock.setAttribute('role', 'region');
  dock.setAttribute('aria-label', 'Webcam');
  let ticket = 0;
  function view(g, cam) {
    open = g;
    const c = cam || g.face || g.cams[0], mine = ++ticket;
    dock.innerHTML = `<div class="cam-head"><div><b>${esc(c.label)}</b><span>${esc(g.place)}${c.kind === 'road' && c.taken ? ` · ${ago(c.taken)}` : ''}</span></div>
        ${c.page ? `<a class="wx-icon" href="${esc(c.page)}" target="_blank" rel="noopener" aria-label="Open the camera's page" title="Open the camera's page">↗</a>` : ''}
        <button type="button" class="wx-icon" data-close aria-label="Close the webcam" title="Close">×</button></div>
      ${g.cams.length > 1 ? `<div class="cam-tabs">${g.cams.map((x, i) => `<button type="button" data-i="${i}" aria-pressed="${x === c}">${esc(x.label)}</button>`).join('')}</div>` : ''}
      <div class="cam-stage"></div><small class="cam-by"></small>`;
    const stage = dock.querySelector('.cam-stage'), by = dock.querySelector('.cam-by');
    by.textContent = c.kind === 'road' ? `A still, at most 20 minutes old. ${c.by}.` : `From ${c.by}. If it stays black, the cam is offline or its owner blocks embedding: open its page.`;
    if (c.player) {
      const f = document.createElement('iframe');
      Object.assign(f, { title: `${c.label}, live`, allow: 'autoplay; encrypted-media; fullscreen; picture-in-picture', referrerPolicy: 'strict-origin-when-cross-origin', loading: 'eager' });
      f.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-presentation allow-popups');
      f.src = c.player.includes('youtube') ? `${c.player}${c.player.includes('?') ? '&' : '?'}autoplay=1&mute=1&playsinline=1` : c.player;
      stage.append(f);
      if (c.still) { stage.style.backgroundImage = `url("${stillUrl(c)}")`; }   // shows until the player starts
    } else if (c.still) {
      const img = new Image();
      img.alt = c.label;
      let tries = 0;
      img.onload = () => { if (mine === ticket) stage.replaceChildren(img); };
      img.onerror = () => {   // a road still not read yet answers 503 for a few seconds: wait and ask again, as the map does
        if (mine !== ticket) return;
        if (++tries < 6) { stage.innerHTML = `<p class="cam-none">${c.kind === 'road' ? 'Getting the newest pictures from the DOTs…' : 'Loading…'}</p>`; setTimeout(() => { if (mine === ticket) img.src = `${stillUrl(c, 'large')}&r=${tries}`; }, 4000 * tries); }
        else stage.innerHTML = '<p class="cam-none">No picture from this camera right now.</p>';
      };
      stage.innerHTML = '<p class="cam-none">Loading…</p>';
      img.src = stillUrl(c, 'large');
    } else stage.innerHTML = `<p class="cam-none">This cam can't be shown here. ${c.page ? `<a href="${esc(c.page)}" target="_blank" rel="noopener">Open its page</a>` : ''}</p>`;
    ctx.setDock?.(dock, 'cam');
    for (const [id, m] of markers) m.getElement().classList.toggle('on', id === g.id);
  }
  function closeView() {
    ticket++; open = null;
    dock.replaceChildren();
    ctx.setDock?.(null, 'cam');
    for (const m of markers.values()) m.getElement().classList.remove('on');
  }
  dock.addEventListener('click', e => {
    if (e.target.closest('[data-close]')) return closeView();
    const t = e.target.closest('[data-i]');
    if (t && open) view(open, open.cams[+t.dataset.i]);
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && open && !document.querySelector('.maplibregl-popup')) closeView(); });

  // ---------------------------------------------------------- the switch
  async function show() {
    on = true;
    const me = ++tick;
    try { await load(); } catch (e) { ctx.toast?.(`Webcams: ${e.message}`); return; }
    if (me !== tick || !on) return;
    place();
    clearInterval(timer);
    timer = setInterval(() => { if (document.visibilityState === 'visible') place(); }, REFRESH);   // place() asks for the new still
  }
  function hide() {
    on = false; tick++;
    clearInterval(timer);
    for (const m of markers.values()) m.remove();
    markers.clear();
    closeView();
  }
  ctx.addLayerToggle({ id: 'cams', group: 'Snow and weather', label: 'Webcams', desc: ctx.MINE ? 'Resort, summit and road cams, live' : 'Road cameras (Vermont and New Hampshire DOTs)', show, hide });
}
