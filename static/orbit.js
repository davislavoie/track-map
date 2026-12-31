// CAD-style orbit: right-drag (or ctrl-drag) turns and tilts the camera around the ground point under the mouse.
// That point stays put on screen the whole drag. MapLibre's own right-drag turns around the middle of the screen instead,
// so the ground slides away from the mouse; this replaces it on mouse devices (touch keeps MapLibre's two-finger gestures).
//
// How: the camera, the map centre and the pivot move as one rigid body. Each frame the centre point (with its height) is
// turned about the pivot by the same angles that turn the view, and the zoom (camera distance) stays the same. All the maths is
// in Mercator units, where a small patch of ground is square and height uses the same scale.
//
//   createOrbit({ map, MercatorCoordinate, before3D, busy })   before3D(): called once when a drag starts on a flat map
//   -> { destroy() }
const DEG = Math.PI / 180;

/** v (east, north, up from the pivot) turned by dBearing about the vertical, then tilted by dPitch about the axis right of `bearing`. */
export function turn(v, dBearing, bearing, dPitch) {
  // 1. about the vertical through the pivot, clockwise by dBearing (the view turns the same way)
  const c = Math.cos(dBearing * DEG), s = Math.sin(dBearing * DEG);
  let [e, n, u] = [v[0] * c + v[1] * s, -v[0] * s + v[1] * c, v[2]];
  // 2. about the horizontal axis to the right of the NEW heading, so the view tilts by dPitch
  const b = bearing * DEG, h = [Math.sin(b), Math.cos(b)];          // heading (east, north)
  const a = e * h[0] + n * h[1];                                   // along the heading
  const r = [e - a * h[0], n - a * h[1]];                          // across it: untouched
  const cp = Math.cos(dPitch * DEG), sp = Math.sin(dPitch * DEG);
  const a2 = a * cp - u * sp, u2 = u * cp + a * sp;
  return [r[0] + a2 * h[0], r[1] + a2 * h[1], u2];
}

export function createOrbit({ map, MercatorCoordinate, before3D = () => {}, busy = () => false, is3D = () => !!map.getTerrain(), speed = { turn: .32, tilt: .28 } }) {
  const box = map.getCanvasContainer();
  let drag = null;          // { pivot: MercatorCoordinate, x, y, moved, button }
  let vel = [0, 0];         // pixels per ms, for the glide after release
  let want = [0, 0];        // pixels of drag not yet shown (dx, dy)
  let lastT = 0, lastF = 0, frame = 0, glide = 0, released = false;
  const CHASE = 18;         // ms: each frame shows this share of the drag not yet shown. Spreads uneven mouse events evenly over frames.
  let suppressMenu = false, pendingMenu = null, settling = false;
  const SETTLE = 4000;      // ms after switching 3D on during which the ground may still be rising

  map.dragRotate.disable();         // ours instead (mouse); MapLibre's touch rotate/pitch are separate handlers

  // ------------------------------------------------ geometry
  function pivotAt(x, y) {
    const p = map.unproject([x, y]);
    const sky = map.transform?.isPointOnMapSurface ? !map.transform.isPointOnMapSurface({ x, y }) : false;
    if (!p || sky || !Number.isFinite(p.lat)) return centrePoint();
    const h = map.getTerrain() ? map.queryTerrainElevation(p) ?? 0 : 0;
    return Object.assign(MercatorCoordinate.fromLngLat(p, h), { ll: p, h });
  }
  function centrePoint() {
    return MercatorCoordinate.fromLngLat(map.getCenter(), map.getCenterElevation?.() ?? 0);
  }
  // 3D just switched on: the ground under the pivot rises as its tiles arrive. Lift the camera with it, so the ground
  // under the mouse stays where it is instead of sliding up the screen.
  function lift() {
    const pv = drag?.pivot;
    if (!pv?.ll || !map.getTerrain()) return false;
    const h = map.queryTerrainElevation(pv.ll);
    if (h == null || Math.abs(h - pv.h) < .2) return false;
    const dz = h - pv.h;
    drag.pivot = Object.assign(MercatorCoordinate.fromLngLat(pv.ll, h), { ll: pv.ll, h });
    map.jumpTo({ elevation: (map.getCenterElevation?.() ?? 0) + dz });
    return true;
  }
  // Mercator: x east, y SOUTH, z up. Work in (east, north, up) and turn back.
  const enu = (q, o) => [q.x - o.x, o.y - q.y, q.z - o.z];
  // camera height above the pivot, as a share of the camera-pivot distance, for a given centre/pitch (all Mercator units)
  function cameraAbove(centre, pitch, pivot) {
    const fov = (map.getVerticalFieldOfView?.() ?? 36.87) * DEG;
    const d = (map.getContainer().clientHeight / 2 / Math.tan(fov / 2)) / (512 * 2 ** map.getZoom());
    const b = map.getBearing() * DEG, p = pitch * DEG;
    const cam = [centre[0] - Math.sin(p) * Math.sin(b) * d, centre[1] - Math.sin(p) * Math.cos(b) * d, centre[2] + Math.cos(p) * d];
    const len = Math.hypot(...cam);
    return len ? cam[2] / len : 1;
  }

  // Before MapLibre takes the centre back (it pins the centre to the ground and keeps the zoom), move the centre along the line
  // of sight to where that line meets the ground and change the zoom to match. The camera stays exactly where it is.
  function reground() {
    const fov = (map.getVerticalFieldOfView?.() ?? 36.87) * DEG;
    const d = (map.getContainer().clientHeight / 2 / Math.tan(fov / 2)) / (512 * 2 ** map.getZoom());
    const b = map.getBearing() * DEG, p = map.getPitch() * DEG;
    const f = [Math.sin(p) * Math.sin(b), Math.sin(p) * Math.cos(b), -Math.cos(p)];       // looking direction (east, north, up)
    const c = centrePoint();
    const at = s => new MercatorCoordinate(c.x + f[0] * s, c.y - f[1] * s, c.z + f[2] * s);   // s: along the sight line from the centre
    const above = s => { const q = at(s), ll = q.toLngLat(), h = map.queryTerrainElevation(ll) ?? 0; return q.z - MercatorCoordinate.fromLngLat(ll, h).z; };
    // walk from just in front of the camera to well past the centre, then halve down onto the ground
    let lo = -d * .98, hi = null;
    if (above(lo) <= 0) return false;                 // camera inside a hill: leave it to MapLibre
    for (let s = lo + d / 40; s <= 6 * d; s += d / 40) { if (above(s) <= 0) { hi = s; break; } lo = s; }
    if (hi == null) return false;                     // looking over the horizon: no ground on the centre line
    for (let i = 0; i < 30; i++) { const m = (lo + hi) / 2; above(m) > 0 ? (lo = m) : (hi = m); }
    const g = at(hi), ll = g.toLngLat();
    map.jumpTo({ center: ll, elevation: map.queryTerrainElevation(ll) ?? 0, zoom: map.getZoom() + Math.log2(d / (d + hi)) });
    return true;
  }

  function step(dx, dy) {
    if (!drag) return;
    if (drag.fresh) lift();
    const bearing = map.getBearing(), pitch = map.getPitch();
    const dB = dx * speed.turn;        // grab-the-model, like Onshape/SolidWorks: drag right, the near ground follows the mouse right
    let dP = -dy * speed.tilt;
    const maxP = map.getMaxPitch(), minP = map.getMinPitch?.() ?? 0;
    dP = Math.max(minP - pitch, Math.min(maxP - pitch, dP));
    const pivot = drag.pivot, v = enu(centrePoint(), pivot);
    let out = turn(v, dB, bearing + dB, dP);
    // keep the camera above the pivot (looking down at it, at least 1.5 degrees): stop tilting there, keep turning
    if (dP > 0 && cameraAbove(out, pitch + dP, pivot) < Math.sin(1.5 * DEG)) { dP = 0; out = turn(v, dB, bearing + dB, 0); }
    if (!dB && !dP) return;
    const q = new MercatorCoordinate(pivot.x + out[0], pivot.y - out[1], pivot.z + out[2]);
    map.jumpTo({ center: q.toLngLat(), elevation: q.toAltitude(), bearing: bearing + dB, pitch: pitch + dP });
  }

  // One loop at the screen's rate while a drag is moving. Each frame: move the camera, then make MapLibre draw at once (redraw)
  // rather than in the following frame, so the picture is never a frame behind and every frame gets exactly one step.
  function tick(t) {
    frame = 0;
    const dt = Math.min(50, Math.max(1, t - lastF)); lastF = t;
    if (settling) {
      if (lift()) map.redraw();
      if (performance.now() - drag.t3d > SETTLE) return done();
      frame = requestAnimationFrame(tick);
      return;
    }
    if (!drag) return;
    let dx = 0, dy = 0;
    if (want[0] || want[1]) {
      const k = Math.hypot(...want) < .3 ? 1 : 1 - Math.exp(-dt / CHASE);
      dx = want[0] * k; dy = want[1] * k;
      want = k === 1 ? [0, 0] : [want[0] - dx, want[1] - dy];
    }
    if (glide) {
      const g = Math.exp(-dt / 140);               // ~140 ms time constant: a short, soft stop
      vel = [vel[0] * g, vel[1] * g];
      dx += vel[0] * dt; dy += vel[1] * dt;
      if (Math.hypot(...vel) < .01) glide = 0;
    }
    if (dx || dy) { step(dx, dy); map.redraw(); }
    if (released && !glide && !want[0] && !want[1]) return finish();
    if (glide || want[0] || want[1]) frame = requestAnimationFrame(tick);
  }
  const kick = () => { if (!frame) { lastF = performance.now() - 16; frame = requestAnimationFrame(tick); } };

  // ------------------------------------------------ mouse
  function down(e) {
    const rightish = e.button === 2 || (e.button === 0 && (e.ctrlKey || e.metaKey));
    if (!rightish || busy()) return;
    if (drag && !settling) finish();               // still gliding or catching up from the last drag
    if (settling) done();
    e.preventDefault();
    const r = box.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    if (e.button === 0) e.stopPropagation();       // ctrl-drag: not a pan as well
    drag = { x: e.clientX, y: e.clientY, cx: e.clientX, cy: e.clientY, sx: x, sy: y, moved: false, button: e.button, pivot: null };
    vel = [0, 0]; want = [0, 0]; released = false; lastT = performance.now();
    window.addEventListener('mousemove', move, true);
    window.addEventListener('mouseup', up, true);
  }
  function begin() {
    // first real movement: go 3D if needed, fix the pivot, freeze the centre's height so MapLibre doesn't re-level it mid-drag
    const fresh = !is3D();   // the flat map has terrain too now (seen from above), so ask which view it is
    if (fresh) before3D();
    map.stop();
    drag.clamped = map.getCenterClampedToGround?.();
    if (drag.clamped) map.setCenterClampedToGround(false);
    drag.pivot = pivotAt(drag.sx, drag.sy);
    drag.moved = true;
    drag.fresh = fresh; drag.t3d = performance.now();
    box.classList.add('orbiting');
    quiet(true);
  }
  function move(e) {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved) {
      if (Math.hypot(e.clientX - drag.cx, e.clientY - drag.cy) < 3) return;
      begin();
    }
    e.preventDefault();
    const now = performance.now(), dt = Math.max(1, now - lastT);
    vel = [.7 * vel[0] + .3 * dx / dt, .7 * vel[1] + .3 * dy / dt];
    lastT = now;
    drag.x = e.clientX; drag.y = e.clientY;
    want = [want[0] + dx, want[1] + dy];
    kick();
  }
  function up(e) {
    if (!drag || (e.button !== drag.button)) return;
    window.removeEventListener('mousemove', move, true);
    window.removeEventListener('mouseup', up, true);
    if (!drag.moved) {                              // a plain right click: let the page's right-click card open
      drag = null;
      if (pendingMenu) { const m = pendingMenu; pendingMenu = null; replayMenu(m); }
      return;
    }
    suppressMenu = true; setTimeout(() => (suppressMenu = false), 300);
    pendingMenu = null;
    const still = performance.now() - lastT > 60;   // held still before letting go: stop dead, CAD-style
    released = true;
    if (!still && Math.hypot(...vel) > .05) glide = 1;
    if (glide || want[0] || want[1]) kick(); else finish();
  }
  function finish() {
    glide = 0; released = false;
    if (frame) { cancelAnimationFrame(frame); frame = 0; }
    if (want[0] || want[1]) { step(want[0], want[1]); want = [0, 0]; }
    if (!drag) return;
    if (drag.fresh && performance.now() - drag.t3d < SETTLE) { settling = true; frame = requestAnimationFrame(tick); return; }
    done();
  }
  function done() {
    settling = false;
    if (frame) { cancelAnimationFrame(frame); frame = 0; }
    if (!drag) return;
    const clamped = drag.clamped;
    drag = null;
    box.classList.remove('orbiting');
    if (clamped && map.getTerrain()) reground();
    if (clamped) map.setCenterClampedToGround(true);
    quiet(false);
  }

  // One gesture, one start and one end: jumpTo() fires movestart/moveend every frame, and the page does real work on moveend
  // (photo markers, spot lists). While dragging, only 'move'/'rotate'/'pitch' go through; the start and end go out once.
  const ENDS = /^(move|rotate|pitch|zoom)(start|end)$/;
  function quiet(on) {
    if (on) {
      const real = Object.getPrototypeOf(map).fire;
      map.fire('movestart', { originalEvent: null });
      map.fire = function (ev, data) { return ENDS.test(typeof ev === 'string' ? ev : ev?.type) ? this : real.call(this, ev, data); };
    } else if (Object.hasOwn(map, 'fire')) {
      delete map.fire;
      map.fire('moveend', { originalEvent: null });
    }
  }

  // Browser menu: Linux and macOS send it on mouse-down, before we know whether this is a drag. Hold it until mouse-up.
  function menu(e) {
    if (e.isTrusted === false && e.__orbitReplay) return;              // our own replay: let it through
    if (suppressMenu) { e.preventDefault(); e.stopImmediatePropagation(); return; }
    if (drag && !drag.moved) { e.preventDefault(); e.stopImmediatePropagation(); pendingMenu = { x: e.clientX, y: e.clientY, target: e.target }; return; }
    if (drag) { e.preventDefault(); e.stopImmediatePropagation(); }
  }
  function replayMenu(m) {
    const ev = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: m.x, clientY: m.y, button: 2 });
    ev.__orbitReplay = true;
    (m.target?.isConnected ? m.target : map.getCanvas()).dispatchEvent(ev);
  }

  box.addEventListener('mousedown', down, true);
  box.addEventListener('contextmenu', menu, true);
  return {
    destroy() {
      finish();
      box.removeEventListener('mousedown', down, true);
      box.removeEventListener('contextmenu', menu, true);
      map.dragRotate.enable();
    },
    get active() { return !!drag; },
  };
}
