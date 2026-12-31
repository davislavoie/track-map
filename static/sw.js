// Home-screen app: keeps what you have looked at, so the map opens at once and still works with weak or no signal.
// Browsers only run this over HTTPS (or on localhost): on plain http it is simply never registered (app.js).
//   page          network first, the saved copy when offline
//   code, fonts   addresses carry a version (?v=...): saved and reused; a new version is a new address
//   map pieces    saved and reused (they change rarely; addresses carry a version where it matters), at most PIECES of them
//   answers       weather, ski lines, resorts...: network first, the last answer when offline
const CACHE = 'tm-1', PIECES = 6000, ANSWERS = 400;
const TILE = /\/(api\/(winter|land\/mvt|terrain|powder|trees|gaps|foliage|snow\/(layer|fine|radar\/[^/]+\.png))|tiles)\//;

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k !== CACHE && k.startsWith('tm-')) await caches.delete(k);
  await self.clients.claim();
})()));

self.addEventListener('fetch', e => {
  const r = e.request, url = new URL(r.url);
  if (r.method !== 'GET' || url.protocol !== 'https:' && url.hostname !== 'localhost' && url.hostname !== '127.0.0.1') return;
  if (r.mode === 'navigate') return e.respondWith(networkFirst(r, 'page'));
  if (url.origin !== location.origin) return url.pathname.match(/\.(pbf|mvt|png|jpg|jpeg|webp)$/) ? e.respondWith(cacheFirst(r, 'piece')) : undefined;   // other sites' map pieces
  if (url.searchParams.has('v') && !url.pathname.startsWith('/api/')) return e.respondWith(cacheFirst(r, 'code'));
  if (TILE.test(url.pathname)) return e.respondWith(cacheFirst(r, 'piece'));
  if (url.pathname.startsWith('/api/')) return e.respondWith(networkFirst(r, 'answer'));
});

async function cacheFirst(r, kind) {
  const c = await caches.open(CACHE), hit = await c.match(r);
  if (hit) return hit;
  const res = await fetch(r);
  if (res.ok || res.type === 'opaque') { c.put(r, res.clone()); trim(c, kind); }
  return res;
}
async function networkFirst(r, kind) {
  const c = await caches.open(CACHE);
  try {
    const res = await fetch(r);
    if (res.ok) { c.put(r, res.clone()); trim(c, kind); }
    return res;
  } catch (err) {
    const hit = await c.match(r, { ignoreSearch: kind === 'page' });
    if (hit) return hit;
    throw err;
  }
}
// keep the cache from growing without end: now and then drop the oldest entries of a kind
let puts = 0;
async function trim(c, kind) {
  if (++puts % 50) return;
  const keys = await c.keys(), mine = keys.filter(k => (kind === 'piece' ? isPiece(k.url) : kind === 'answer' ? isAnswer(k.url) : false));
  const max = kind === 'piece' ? PIECES : ANSWERS;
  for (const k of mine.slice(0, Math.max(0, mine.length - max))) await c.delete(k);   // keys() lists in insertion order: oldest first
}
const isPiece = u => { const p = new URL(u); return p.origin !== location.origin || TILE.test(p.pathname); };
const isAnswer = u => { const p = new URL(u); return p.origin === location.origin && p.pathname.startsWith('/api/') && !TILE.test(p.pathname); };
