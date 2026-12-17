// Where the sun and moon are, seen from a point on the ground. Short formulas from standard astronomy. Checked against ephem:
// sun within 0.1° and rise/set within a minute; moon within about 1° and rise/set within about 5 minutes.
// shortcut: the moon uses the 13 largest terms of its orbit series; add more (Meeus ch. 47) if moon lines must line up to the minute.
// Angles in degrees, azimuth clockwise from north, times as JS Dates.
const RAD = Math.PI / 180, DAY = 86400000, J2000 = Date.UTC(2000, 0, 1, 12);
const sin = d => Math.sin(d * RAD), cos = d => Math.cos(d * RAD);
const deg = r => r / RAD, wrap = d => ((d % 360) + 360) % 360;
const OBLIQUITY = 23.4397;

const days = t => (t - J2000) / DAY;
function equatorial(lon, lat) {   // ecliptic -> right ascension, declination
  const ra = deg(Math.atan2(sin(lon) * cos(OBLIQUITY) - Math.tan(lat * RAD) * sin(OBLIQUITY), cos(lon)));
  const dec = deg(Math.asin(sin(lat) * cos(OBLIQUITY) + cos(lat) * sin(OBLIQUITY) * sin(lon)));
  return { ra, dec };
}
function horizontal(d, ra, dec, lat, lon) {
  const H = 280.16 + 360.9856235 * d + lon - ra;       // hour angle: sidereal time minus right ascension
  const alt = deg(Math.asin(sin(lat) * sin(dec) + cos(lat) * cos(dec) * cos(H)));
  const az = wrap(deg(Math.atan2(sin(H), cos(H) * sin(lat) - Math.tan(dec * RAD) * cos(lat))) + 180);
  return { alt, az };
}
function sunEcliptic(d) {
  const M = 357.5291 + 0.98560028 * d;
  const C = 1.9148 * sin(M) + 0.02 * sin(2 * M) + 0.0003 * sin(3 * M);
  return wrap(M + C + 102.9372 + 180);
}
function moonEcliptic(d) {
  // mean longitude, mean anomaly, argument of latitude, mean elongation from the sun, sun's mean anomaly; then the largest
  // periodic terms (the main orbit, evection, variation, the yearly term and smaller ones)
  const L = 218.316 + 13.176396 * d, M = 134.963 + 13.064993 * d, F = 93.272 + 13.22935 * d;
  const D = 297.850 + 12.190749 * d, S = 357.529 + 0.98560028 * d;
  const lon = L + 6.289 * sin(M) - 1.274 * sin(M - 2 * D) + 0.658 * sin(2 * D) - 0.186 * sin(S) - 0.059 * sin(2 * M - 2 * D)
    - 0.057 * sin(M - 2 * D + S) + 0.053 * sin(M + 2 * D) + 0.046 * sin(2 * D - S) + 0.041 * sin(M - S) - 0.035 * sin(D)
    - 0.031 * sin(M + S) - 0.015 * sin(2 * F - 2 * D) + 0.011 * sin(M - 4 * D);
  const lat = 5.128 * sin(F) - 0.173 * sin(F - 2 * D) - 0.055 * sin(M - F - 2 * D) - 0.046 * sin(M + F - 2 * D) + 0.033 * sin(F + 2 * D) + 0.017 * sin(2 * M + F);
  const km = 385001 - 20905 * cos(M) - 3699 * cos(2 * D - M) - 2956 * cos(2 * D);
  return { lon: wrap(lon), lat, km };
}
/** Bending of light near the horizon, so heights match what you see (Bennett's formula). */
const refraction = alt => (alt < -1 ? 0 : 1.02 / Math.tan((alt + 10.3 / (alt + 5.11)) * RAD) / 60);

/** {alt, az} of the sun's centre as seen; geo: true leaves out refraction (for rise and set). */
export function sun(t, lat, lon, geo = false) {
  const d = days(+t), { ra, dec } = equatorial(sunEcliptic(d), 0), p = horizontal(d, ra, dec, lat, lon);
  return geo ? p : { ...p, alt: p.alt + refraction(p.alt) };
}
/** {alt, az, km} of the moon's centre from the ground (parallax included: the moon is close enough for it to matter). */
export function moon(t, lat, lon, geo = false) {
  const d = days(+t), m = moonEcliptic(d), { ra, dec } = equatorial(m.lon, m.lat), p = horizontal(d, ra, dec, lat, lon);
  const alt = p.alt - deg(Math.asin(6371 / m.km)) * cos(p.alt);
  return { az: p.az, km: m.km, alt: geo ? alt : alt + refraction(alt) };
}
/** {lit: 0-1, waxing, name} */
export function phase(t) {
  const d = days(+t), m = moonEcliptic(d), age = wrap(m.lon - sunEcliptic(d));
  const lit = (1 - cos(age) * cos(m.lat)) / 2, waxing = age < 180;
  const name = lit < .03 ? 'New moon' : lit > .97 ? 'Full moon' : Math.abs(lit - .5) < .06 ? (waxing ? 'First quarter' : 'Last quarter')
    : `${waxing ? 'Waxing' : 'Waning'} ${lit < .5 ? 'crescent' : 'gibbous'}`;
  return { lit, waxing, name };
}

// Heights that name the times of day. Rise and set: the top edge on a flat horizon, refraction included.
export const RISE = -0.833;
export const SUN_EVENTS = [
  [-18, 'Astronomical dawn', 'Astronomical dusk'], [-12, 'Nautical dawn', 'Nautical dusk'], [-6, 'Civil dawn', 'Civil dusk'],
  [-4, 'Blue hour ends', 'Blue hour begins'], [RISE, 'Sunrise', 'Sunset'], [6, 'Golden hour ends', 'Golden hour begins'],
];

/** Times between from and to when f(t) crosses height h: [{t, up}]. Sampled every 10 minutes, then halved down to a second. */
export function crossings(f, h, from, to, step = 600000) {
  const out = [];
  let a = +from, fa = f(a) - h;
  for (let b = a + step; b <= +to; a = b, b += step) {
    const fb = f(b) - h;
    if ((fa < 0) !== (fb < 0)) {
      let lo = a, hi = b;
      while (hi - lo > 1000) { const m = (lo + hi) / 2; ((f(m) - h < 0) === (fa < 0)) ? (lo = m) : (hi = m); }
      out.push({ t: new Date((lo + hi) / 2), up: fa < 0 });
    }
    fa = fb;
  }
  return out;
}

/** Everything about one day at a place, from..to (local midnight to midnight). */
export function dayAt(lat, lon, from, to) {
  const s = t => sun(t, lat, lon, true).alt, m = t => moon(t, lat, lon, true).alt;
  const events = [];
  for (const [h, dawn, dusk] of SUN_EVENTS) for (const c of crossings(s, h, from, to)) events.push({ t: c.t, name: c.up ? dawn : dusk, body: 'sun', h, up: c.up });
  for (const c of crossings(m, RISE, from, to)) events.push({ t: c.t, name: c.up ? 'Moonrise' : 'Moonset', body: 'moon', h: RISE, up: c.up });
  return events.sort((a, b) => a.t - b.t);
}

/** Lon/lat of the point `metres` away at compass `bearing` (great circle). */
export function destination(lon, lat, bearing, metres) {
  const r = metres / 6371008.8, b = bearing * RAD, p1 = lat * RAD, l1 = lon * RAD;
  const p2 = Math.asin(Math.sin(p1) * Math.cos(r) + Math.cos(p1) * Math.sin(r) * Math.cos(b));
  const l2 = l1 + Math.atan2(Math.sin(b) * Math.sin(r) * Math.cos(p1), Math.cos(r) - Math.sin(p1) * Math.sin(p2));
  return [deg(l2), deg(p2)];
}
