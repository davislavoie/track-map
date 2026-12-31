// Words and numbers for snow. Pure functions (no page, no map), so node can test them.
export const imp = u => u === 'imperial';
const n = (x, d = 0) => x.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: d });

/** Snow in cm. Under 10 units one decimal; a real zero is 0, missing is –. */
export function snow(cm, u, unit = true) {
  if (cm == null) return '–';
  const v = imp(u) ? cm / 2.54 : cm;
  const s = v > 0 && v < 0.1 ? '<0.1' : n(v, v < 10 ? 1 : 0);
  return unit ? `${s} ${imp(u) ? 'in' : 'cm'}` : s;
}
export const water = (mm, u) => (mm == null ? '–' : imp(u) ? `${n(mm / 25.4, 2)} in` : `${n(mm, 1)} mm`);
export const temp = (c, u) => (c == null ? '–' : `${Math.round(imp(u) ? c * 1.8 + 32 : c)}°${imp(u) ? 'F' : 'C'}`);
export const wind = (ms, u, unit = true) => (ms == null ? '–' : `${Math.round(ms * (imp(u) ? 2.23694 : 3.6))}${unit ? (imp(u) ? ' mph' : ' km/h') : ''}`);
export const height = (m, u) => (m == null ? '–' : `${n(imp(u) ? Math.round(m * 3.28084 / 10) * 10 : m)} ${imp(u) ? 'ft' : 'm'}`);
export const compass = d => ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][Math.round(d / 45) % 8];

export const when = t => new Date(typeof t === 'number' ? t * 1000 : t.length === 10 ? `${t}T12:00` : t);
export const hour = t => when(t).toLocaleString(undefined, { weekday: 'short', hour: 'numeric' });
export const dayHour = t => when(t).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric' });
export const day = t => when(t).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
export function ago(t, now = Date.now()) {
  const h = (now - when(t)) / 3.6e6;
  return h < 1 ? `${Math.max(0, Math.round(h * 60))} min ago` : h < 48 ? `${Math.round(h)} h ago` : `${Math.round(h / 24)} days ago`;
}

/** Lowest and highest of several forecasts: "5–9 in", or one number when they agree. Missing ones don't count. */
export function range(values, u) {
  const v = values.filter(x => x != null);
  if (!v.length) return '–';
  const f = x => { const y = imp(u) ? x / 2.54 : x; return y >= 1 ? n(y) : snow(x, u, false); };   // whole numbers: forecasts are no better
  const lo = f(Math.min(...v)), hi = f(Math.max(...v));
  return `${lo === hi ? hi : `${lo}–${hi}`} ${imp(u) ? 'in' : 'cm'}`;
}

/** The analysis as a few sentences. */
export function describe(a, u) {
  const s = a.summary, out = [], th = a.last_thaw, crust = a.crusts.find(c => c.latest);
  const depth = snow(a.depth_cm, u);
  out.push({
    unknown: 'Snow depth here is unknown.',
    none: `Little or no snow on the ground (${depth}).`,
    thin: `Thin cover: about ${depth}. Expect rocks, brush and open water.`,
    shallow: `About ${depth} on the ground: enough for smooth ground, not for most tree skiing.`,
    fair: `About ${depth} on the ground.`,
    deep: `A deep base: about ${depth}.`,
  }[s.base]);
  if (a.since_depth_cm >= 1) out.push(`That is as of ${hour(a.depth_time)}; the model has ${snow(a.since_depth_cm, u)} falling since.`);
  if (th) {
    const what = { rain: `rain (${water(th.rain_mm, u)}), up to ${temp(th.max_temp, u)}`, thaw: `a thaw, up to ${temp(th.max_temp, u)}`, 'freezing rain': `freezing rain (${water(th.rain_mm, u)})` }[th.kind];
    if (th.ongoing) out.push(`Getting wet right now: ${what}.`);
    else {
      out.push(`Last soaking: ${what}, ended ${hour(th.end)}.`);
      out.push(crust ? `It froze into a ${crust.kind} around ${hour(crust.formed)}.` : 'It has not frozen hard since, so the old snow is probably still wet.');
    }
  } else out.push('No thaw or rain in the past 10 days.');
  const since = th ? 'since then' : 'in the past 10 days';
  if (a.new_snow_cm >= 0.5) out.push(`${snow(a.new_snow_cm, u)} of new snow ${since}${a.density ? `, ${a.density.hint}` : ''}${crust ? ', on top of the crust' : ''}.`);
  else if (!th?.ongoing) out.push(`No new snow to speak of ${since}.`);
  const w = a.wind;
  if (w && w.steadiness < 0.5) out.push('Wind moved snow from changing directions: drifts can be anywhere.');
  else if (w?.strength === 'light') out.push(`Light drifting from the ${w.from}: small drifts on ${w.loaded} slopes.`);
  else if (w) out.push(`${w.strength[0].toUpperCase()}${w.strength.slice(1)} drifting from the ${w.from}: look for deeper, stiffer snow on ${w.loaded} slopes and thin or scoured ${w.scoured} slopes. Loaded slopes are also where slabs form.`);
  else if (a.new_snow_cm >= 2) out.push('Not enough wind to move the new snow much.');
  return out;
}

// ------------------------------------------------------------ today's write-up: a few plain sentences from the Ski tab's numbers
const median = xs => { const v = xs.filter(x => x != null).sort((a, b) => a - b); return v.length ? (v.length % 2 ? v[(v.length - 1) / 2] : (v[v.length / 2 - 1] + v[v.length / 2]) / 2) : null; };
const dayName = (date, now) => {
  const d = Math.round((new Date(`${date}T12:00`) - new Date(new Date(now).toDateString() + ' 12:00')) / 864e5);
  return d === 0 ? 'today' : d === 1 ? 'tomorrow' : new Date(`${date}T12:00`).toLocaleDateString(undefined, { weekday: 'long' });
};
const span = (lo, hi, u) => (snow(lo, u) === snow(hi, u) ? `about ${snow(hi, u)}` : lo >= 1 ? `${snow(lo, u)} to ${snow(hi, u)}` : `up to ${snow(hi, u)}`);
/** {head, lines} for the top of the Ski tab, from /api/snow/ski. Plain words; every number is from the data shown below it. */
export function writeUp(d, u, now = Date.now()) {
  const ms = (d.mountains || []).filter(m => m.obs);
  if (!ms.length) return null;
  const lines = [], days = m => (m.summit?.days || []).filter(x => x.forecast && !x.partial).slice(0, 3);
  // what fell
  const top = ms.reduce((a, b) => ((b.obs['72'] ?? 0) > (a.obs['72'] ?? 0) ? b : a));
  const t72 = top.obs['72'] ?? 0, t24 = top.obs['24'] ?? 0;
  const low = Math.min(...ms.map(m => m.obs['72'] ?? 0));
  lines.push(t72 >= 2.5 ? `Last 3 days: ${span(low, t72, u)} on the summits, most on ${top.name}${t24 >= 1 ? ` (${snow(t24, u)} in the last day)` : ''}.`
    : `Little new snow in the last 3 days (${t72 >= .25 ? `at most ${snow(t72, u)}` : 'none to speak of'}).`);
  // what is coming: the middle of the forecasts for each summit
  const ahead = ms.map(m => ({ m, cm: median(Object.values(m.forecast || {}).map(f => f?.['72'] ?? f?.['48'])) })).filter(x => x.cm != null);
  const best = ahead.reduce((a, b) => (b.cm > (a?.cm ?? -1) ? b : a), null);
  if (best && best.cm >= 2.5) {
    const lo = Math.min(...ahead.map(x => x.cm));
    const big = days(best.m).reduce((a, b) => (b.snow_cm > (a?.snow_cm ?? 0) ? b : a), null);
    lines.push(`Next 3 days: ${span(lo, best.cm, u)}, most on ${best.m.name}${big && big.snow_cm >= 1 ? `, mainly ${dayName(big.date, now)}` : ''}.`);
  } else if (best) lines.push('Little or no new snow expected in the next 3 days.');
  // rain, thaw, wind on the summits
  const all = ms.flatMap(m => days(m).map(x => ({ ...x, m })));
  const rain = all.filter(x => x.rain_mm >= 2).sort((a, b) => b.rain_mm - a.rain_mm)[0];
  const warm = all.filter(x => x.tmax > 1).sort((a, b) => b.tmax - a.tmax)[0];
  const gust = all.filter(x => x.gust_max >= 18 && !/Washington/.test(x.m.name)).sort((a, b) => b.gust_max - a.gust_max)[0];   // Mount Washington is always windy: it would always win
  if (rain) lines.push(`Rain up to the summits ${dayName(rain.date, now)} (${water(rain.rain_mm, u)} on ${rain.m.name}).`);
  else if (warm) lines.push(`Above freezing on the summits ${dayName(warm.date, now)} (up to ${temp(warm.tmax, u)} on ${warm.m.name}): expect crust or wet snow after.`);
  else if (all.length) lines.push(`Staying below freezing up high: ${temp(Math.min(...all.map(x => x.tmin)), u)} to ${temp(Math.max(...all.map(x => x.tmax)), u)} on the summits.`);
  if (gust) lines.push(`Strong wind ${dayName(gust.date, now)}: gusts to ${wind(gust.gust_max, u)} on ${gust.m.name}, so open slopes get wind-packed and drifts build in the lee.`);
  // the layer under it all
  const cr = top.summit?.analysis?.crusts?.filter(c => c.latest)[0];
  if (cr && cr.buried_cm >= 2) lines.push(`Underneath: a ${cr.kind} from ${new Date(cr.formed * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}, now under about ${snow(cr.buried_cm, u)} on ${top.name}.`);
  const head = best && best.cm >= 15 ? 'More snow on the way' : t72 >= 15 ? 'Fresh snow up high' : rain ? 'Rain on the way' : gust ? 'Windy days ahead' : 'Quiet weather';
  return { head, lines };
}
