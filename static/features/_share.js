// Links to a place or a ski line, and the clipboard. #/at/44.5439,-72.8142,14 opens the map there with its card; #/line/<id> opens a ski line.
export const placeHash = (lat, lon, zoom) => `#/at/${lat.toFixed(5)},${lon.toFixed(5)},${Math.round(zoom * 10) / 10}`;
export const lineHash = id => `#/line/${encodeURIComponent(id)}`;

/** {at: [lat, lon, zoom]} or {line: id}, or null for anything else or a place off the globe. */
export function readHash(hash) {
  const p = hash.match(/^#\/at\/(-?\d{1,2}(?:\.\d+)?),(-?\d{1,3}(?:\.\d+)?)(?:,(\d{1,2}(?:\.\d+)?))?$/);
  if (p) { const [lat, lon, z] = [+p[1], +p[2], +(p[3] ?? 14)]; return Math.abs(lat) <= 85 && Math.abs(lon) <= 180 ? { at: [lat, lon, Math.min(18, Math.max(5, z))] } : null; }
  const l = hash.match(/^#\/line\/([\w.%-]{1,60})$/);
  try { return l ? { line: decodeURIComponent(l[1]) } : null; } catch { return null; }
}

// Clipboard API is missing on plain http pages, so fall back to a hidden textarea.
export async function copy(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; }
  } catch { /* fall through */ }
  const t = document.createElement('textarea');
  t.value = text; t.setAttribute('readonly', ''); t.style.position = 'fixed'; t.style.opacity = '0';
  document.body.append(t); t.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  t.remove();
  return ok;
}

/** The phone's share sheet where there is one, else the clipboard. */
export async function share(ctx, hash, title) {
  const url = new URL(document.baseURI).href.split('#')[0] + hash;
  if (navigator.share && ctx.PHONE.matches) {
    try { await navigator.share({ title, url }); return; } catch (e) { if (e.name === 'AbortError') return; }
  }
  ctx.toast(await copy(url) ? 'Link copied' : `Copy this link: ${url}`);
}
