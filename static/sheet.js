// The phone's floating card sheet (Find My style): detents, velocity-projected release, springs that carry the release velocity,
// rubber band past the ends, list-to-sheet handoff. Numbers from build/private/mobile-redesign/research.md. Moves with transform only.

export const K = 0.2, MIN_FLING = 300, MAX_SKIP_V = 2000, SLOP = 8;
export const FLING = [0.38, 0.85], TAP = [0.4, 1];   // spring response (s), damping ratio

export const nearestIdx = (ds, h) => ds.reduce((b, d, i) => (Math.abs(d - h) < Math.abs(ds[b] - h) ? i : b), 0);

/** h: visible height at release, v: px/s (+ up), ds: detents ascending, startIdx: detent the gesture began at. */
export function pickDetent(h, v, ds, startIdx) {
  const clamp = i => Math.max(0, Math.min(ds.length - 1, i));
  if (Math.abs(v) < MIN_FLING) return nearestIdx(ds, h);
  const dir = Math.sign(v), from = nearestIdx(ds, h);
  let i = nearestIdx(ds, h + v * K);
  // a fling always moves at least one detent its way (from where it was let go: one already past the release point counts)
  if ((i - from) * dir <= 0) i = (ds[from] - h) * dir > 0 ? from : from + dir;
  if (Math.abs(v) < MAX_SKIP_V) i = dir > 0 ? Math.min(i, startIdx + 1) : Math.max(i, startIdx - 1);
  return clamp(i);
}

/** UIScrollView-like rubber band: how far the sheet shows for x px of pull past an edge. */
export const rubber = (x, dim) => (1 - 1 / ((x * 0.55) / dim + 1)) * dim;

/** One spring step (mass 1). s = {x, v}. Returns true when settled (and snaps onto the target). */
export function springStep(s, target, dt, [response, zeta]) {
  const k = (2 * Math.PI / response) ** 2, c = (4 * Math.PI * zeta) / response;
  for (let left = Math.min(dt, 0.064); left > 1e-6; left -= 1 / 120) {
    const h = Math.min(left, 1 / 120);
    s.v += (-k * (s.x - target) - c * s.v) * h;
    s.x += s.v * h;
  }
  if (Math.abs(s.x - target) < 0.5 && Math.abs(s.v) < 5) { s.x = target; s.v = 0; return true; }
  return false;
}

/** Velocity (px/s, + up) from samples {t, y} of the last 100 ms; 0 if the finger rested > 60 ms before lifting. */
export function velocity(samples, now) {
  const last = samples.at(-1);
  if (!last || now - last.t > 60) return 0;
  const old = samples.find(s => last.t - s.t <= 100) || last;
  return last.t > old.t ? ((old.y - last.y) / (last.t - old.t)) * 1000 : 0;
}

/**
 * el: the card (sized to the top detent by the caller, bottom:0). grabs: elements whose drags always move the sheet.
 * scroller(): the list that scrolls at the top detent. detents(): ascending visible heights. onSettle(i): a detent was reached.
 */
export function createSheet({ el, grabs, scroller, detents, onSettle, onMove, onDragStart, enabled = () => true, viewport = () => innerHeight }) {
  let ds = detents(), idx = 0, h = ds[0], anim = 0, spring = null, g = null, last = 0, dragEnd = 0;
  const top = () => ds.at(-1);
  // one transform write per frame: drags queue it (paint), the spring writes in its own frame (write). No layout reads here.
  let raf = 0, atTop = null;
  function write() {
    cancelAnimationFrame(raf); raf = 0;
    el.style.transform = `translate3d(0,${(top() - h).toFixed(1)}px,0)`;
    const t = idx === ds.length - 1 && !g && !anim;
    if (t !== atTop) { atTop = t; el.classList.toggle('at-top', t); }   // the list scrolls only at the top detent
    onMove?.(h);
  }
  const paint = () => { if (!raf) raf = requestAnimationFrame(write); };
  function stop() { cancelAnimationFrame(anim); anim = 0; spring = null; }
  function go(i, { v = 0, params = TAP, instant = false } = {}) {
    ds = detents();
    idx = Math.max(0, Math.min(ds.length - 1, i));
    const target = ds[idx], carry = spring?.v || 0;   // a new target mid-spring keeps the motion it has
    stop();
    if (instant || matchMedia('(prefers-reduced-motion: reduce)').matches) { h = target; write(); onSettle?.(idx); return; }
    spring = { x: h, v: v || carry };
    let t0 = null;   // the first frame steps one display frame, however late it comes (a stalled frame must not jump)
    const frame = now => {
      const dt = t0 == null ? 1 / 60 : Math.min(1 / 30, Math.max(0, (now - t0) / 1000)); t0 = now;   // a stalled frame runs the spring slow, never jumps
      const done = springStep(spring, target, dt, params);
      h = spring.x;
      if (done) { anim = 0; spring = null; write(); onSettle?.(idx); } else { anim = requestAnimationFrame(frame); write(); }
    };
    anim = requestAnimationFrame(frame);
  }
  // the finger's height → what shows: rubber band past both ends
  const shown = raw => {
    const lo = ds[0], hi = top(), V = viewport();
    return raw > hi ? hi + rubber(raw - hi, V) : raw < lo ? lo - rubber(lo - raw, V) : raw;
  };

  // ---------------------------------------------------- gestures (touch for fingers: preventDefault decides; pointer for a mouse)
  function begin(x, y, t, from) {
    const list = scroller();
    g = { x0: x, y0: y, h0: spring ? spring.x : h, start: spring ? nearestIdx(ds, spring.x) : idx, axis: null, sheet: false,
      list: from === 'list' ? list : null, samples: [{ t, y }], grab: from === 'grab' };
    if (spring && from !== 'list') { stop(); g.axis = 'y'; g.sheet = true; onDragStart?.(); }   // a touch mid-spring grabs it
    ds = detents();
  }
  function move(x, y, t, ev) {
    if (!g) return;
    const dx = x - g.x0, dy = y - g.y0;
    if (!g.axis) {
      if (Math.hypot(dx, dy) < SLOP) return;
      g.axis = Math.abs(dy) >= Math.abs(dx) ? 'y' : 'x';
      if (g.axis === 'x') return;
      const atTop = idx === ds.length - 1 && !anim;
      // at the top detent the list scrolls; only a pull down with the list at its top moves the sheet
      g.sheet = g.grab || !g.list || !atTop || (dy > 0 && g.list.scrollTop <= 0 && performance.now() - last > 100);
      if (g.sheet) { stop(); g.y0 = y; g.h0 = h; onDragStart?.(); }
    }
    if (g.axis !== 'y') return;
    g.samples.push({ t, y }); while (g.samples.length > 2 && t - g.samples[0].t > 120) g.samples.shift();
    if (!g.sheet && g.list && g.list.scrollTop <= 0 && dy > 0 && ev?.cancelable) { g.sheet = true; g.y0 = y; g.h0 = h; onDragStart?.(); }   // handoff
    if (!g.sheet) return;
    if (ev?.cancelable) ev.preventDefault();
    h = shown(g.h0 + (g.y0 - y)); paint();
  }
  function end(t) {
    if (!g) return;
    const d = g; g = null;
    if (!d.sheet) { if (d.list) last = performance.now(); return; }
    dragEnd = performance.now();
    const v = velocity(d.samples, t);
    go(pickDetent(h, v, ds, d.start), { v, params: Math.abs(v) >= MIN_FLING ? FLING : TAP });
  }
  const fromOf = e => (grabs.some(x => x.contains(e.target)) ? 'grab' : scroller()?.contains(e.target) ? 'list' : 'card');
  const bind = (node, kind) => {
    node.addEventListener('touchstart', e => {
      if (e.touches.length !== 1) { g = null; return; }
      if (!enabled()) return;
      if (e.target.closest('input:not([data-sheet-grab]), textarea, select, .no-sheet-drag')) return;   // a swipe on the search field still drags
      const p = e.touches[0]; begin(p.clientX, p.clientY, e.timeStamp || performance.now(), kind || fromOf(e));
    }, { passive: true });
    node.addEventListener('touchmove', e => { const p = e.touches[0]; if (p) move(p.clientX, p.clientY, e.timeStamp || performance.now(), e); }, { passive: false });
    node.addEventListener('touchend', e => end(e.timeStamp || performance.now()));
    node.addEventListener('touchcancel', e => end(e.timeStamp || performance.now()));
    node.addEventListener('pointerdown', e => {   // a mouse on a narrow window: the grab areas only
      if (e.pointerType !== 'mouse' || !enabled() || e.button || !(kind === 'grab' || fromOf(e) === 'grab') || e.target.closest('button, a, input, select')) return;
      begin(e.clientX, e.clientY, e.timeStamp, 'grab');
      const mm = ev => move(ev.clientX, ev.clientY, ev.timeStamp), up = ev => { removeEventListener('pointermove', mm); removeEventListener('pointerup', up); end(ev.timeStamp); };
      addEventListener('pointermove', mm); addEventListener('pointerup', up);
    });
  };
  return {
    bind, go, paint: write,
    /** Put the card at a visible height without animating (the frame changed under it: keep it where it is on screen). */
    place(px) { stop(); ds = detents(); h = px; write(); },
    /** Detents changed (resize, a dock, another tab): keep the index, glide to its new height. */
    // The frame's top stays where it is, so a change of the top detent (the keyboard moving the frame's bottom) shifts the card's height
    // by the same amount: the card stays put on screen and glides on from there.
    refresh(instant = false) {
      const was = ds; ds = detents();
      if (instant || !was.length) { h = ds[idx]; write(); return; }
      const d = ds.at(-1) - was.at(-1);
      if (d) { h += d; if (spring) spring.x += d; if (g) g.h0 += d; write(); }
      if (!g && (ds[idx] !== h || spring)) go(idx);
    },
    get index() { return idx; }, get height() { return h; }, get dragging() { return !!g?.sheet; }, get moving() { return !!anim; },
    /** True right after a drag: a click that ends it is not a tap. */
    wasDrag: () => performance.now() - dragEnd < 400,
  };
}
