// Personal heatmap: where the activities shown by the current filters went, brighter for more different outings.
// The server draws the tiles (app/features/heatmap.py); the filters travel in the tile URL as a bitmask.

/** Base64url bitmask of the ids that are in `on`, least significant bit first (heatmap.py reads it). */
export function encodeBits(ids, on) {
  const raw = new Uint8Array(Math.ceil(ids.length / 8) || 1);
  ids.forEach((id, i) => { if (on.has(id)) raw[i >> 3] |= 1 << (i & 7); });
  return btoa(String.fromCharCode(...raw)).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
}

const RAMP = { // same stops as RAMPS in heatmap.py
  light: 'rgb(247,148,72), rgb(226,74,60) 35%, rgb(160,20,90) 70%, rgb(74,0,82)',
  dark: 'rgb(196,62,20), rgb(245,120,20) 35%, rgb(255,205,60) 70%, rgb(255,255,235)',
};

export function init(ctx) {
  const { map, state } = ctx;
  if (!document.querySelector('link[href="features/stats.css"]')) { // one stylesheet for heatmap, segments and stats
    document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: 'features/stats.css' }));
  }

  let on = false, order = null, scale = null, key = '', error = '', timer, run = 0;
  let dim = localStorage.getItem('heat-dim') !== '0';
  let opacity = +(localStorage.getItem('heat-opacity') || 0.9);
  const theme = () => (ctx.darkBase() || ctx.onPhoto() ? 'dark' : 'light');
  const base = () => new URL('api/heatmap', document.baseURI).href;

  function dimTracks() { // applyFilter() in app.js resets these every time, so this runs after it
    if (!map.getLayer('tracks')) return;
    const normal = state.selected ? 0.3 : 1;
    for (const id of ['tracks', 'tracks-casing']) map.setPaintProperty(id, 'line-opacity', on && dim ? 0 : normal);
  }

  function draw() {
    dimTracks();
    const shown = on && key;
    // with "My tracks" off the heatmap is the only sign of them: a tap on it still opens the activity under it (app.js does the rest)
    if (!state.showTracks && map.getLayer('tracks-hit')) map.setFilter('tracks-hit', ['in', ['get', 'id'], ['literal', shown ? state.visible.map(a => a.id) : []]]);
    if (!shown) {
      if (map.getLayer('heat')) map.setLayoutProperty('heat', 'visibility', 'none');
      return;
    }
    const tiles = [`${base()}/${key}/${theme()}/{z}/{x}/{y}.png`];
    const src = map.getSource('heat');
    if (!src) map.addSource('heat', { type: 'raster', tiles, tileSize: 256, maxzoom: 17 });
    else if (src.tiles?.[0] !== tiles[0]) src.setTiles(tiles);
    if (!map.getLayer('heat')) {
      map.addLayer({ id: 'heat', type: 'raster', source: 'heat', paint: { 'raster-fade-duration': 150 } },
        map.getLayer('tracks-hit') ? 'tracks-hit' : undefined); // over the tracks, under the selected one
    }
    map.setPaintProperty('heat', 'raster-opacity', opacity * (state.selected ? 0.6 : 1));
    map.setLayoutProperty('heat', 'visibility', 'visible');
  }

  async function update() {
    if (!on) return draw();
    const mine = ++run;
    try {
      const ids = new Set(state.visible.map(a => a.id));
      if (!order || [...ids].some(id => !order.known.has(id))) {
        const r = await ctx.json('api/heatmap');
        order = { ...r, known: new Set(r.ids) };
      }
      const k = `${order.rev}/${encodeBits(order.ids, ids)}`;
      if (k !== key || error) {
        let s;
        try { s = await ctx.json(`api/heatmap/${k}`); } catch (e) { order = null; throw e; }
        if (mine !== run) return; // the filters changed again meanwhile
        key = k; scale = s;
      }
      error = '';
    } catch (e) {
      if (mine !== run) return;
      error = 'Heatmap unavailable right now';
      clearTimeout(timer);
      timer = setTimeout(update, 5000);
    }
    draw();
    ctx.refreshLegend();
  }

  const controls = document.createElement('div');
  controls.className = 'heat-controls';
  controls.innerHTML = `
    <label class="heat-check"><input type="checkbox" ${dim ? 'checked' : ''}> Hide the ordinary tracks</label>
    <label>Strength <input type="range" min="0.3" max="1" step="0.05" value="${opacity}"></label>`;
  controls.querySelector('[type=checkbox]').addEventListener('change', e => {
    dim = e.target.checked;
    localStorage.setItem('heat-dim', dim ? '1' : '0');
    dimTracks();
  });
  controls.querySelector('[type=range]').addEventListener('input', e => {
    opacity = +e.target.value;
    localStorage.setItem('heat-opacity', opacity);
    draw();
  });

  ctx.onStyle(() => { draw(); if (on) ctx.refreshLegend(); }); // the colours depend on the base map
  ctx.DARK.addEventListener('change', () => on && draw());
  // app.js has no "filters changed" event, but it rewrites the list every time.
  new MutationObserver(() => {
    if (!on) return;
    dimTracks();
    clearTimeout(timer);
    timer = setTimeout(update, 120);
  }).observe(ctx.$('list'), { childList: true });

  ctx.addLayerToggle({
    id: 'heatmap', group: 'Your activities', label: 'Personal heatmap',
    desc: 'How many different outings passed each spot. Follows the type, year and search filters.',
    controls,
    legend: () => {
      if (error) return ctx.esc(error);
      if (!scale) return 'Loading…';
      if (!scale.max) return 'No activities match the filters';
      const one = scale.max < 2;
      return `<span class="heat-ramp" style="background:linear-gradient(90deg, ${RAMP[theme()]})"></span>
        <span class="heat-ends"><span>1 outing</span><span>${one ? '' : `${scale.max}+ outings`}</span></span>`;
    },
    show() { on = true; update(); },
    hide() { on = false; run++; clearTimeout(timer); draw(); },
  });
}
