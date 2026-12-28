/* HMRadio service worker: the cached shell, nothing else.
 *
 * - /api/* is never touched (design/webapp.md section 5): the player state and the settings
 *   are per-moment answers, and a cached state is a radio that claims to play what it stopped.
 *   The connection light probes /api/health, so it must reach the network too.
 * - Network-first with a deadline: a link that drops packets never rejects, so without the
 *   timer a half-dead wifi shows a blank page and the cache is never consulted.
 * - Every path resolves to a Response, never a rethrow.
 * - Install one URL at a time, not addAll: one missing icon must not cost the whole install.
 * - The cache name is the app version. The daemon replaces __VERSION__ on the way out; if it
 *   does not, the name is the placeholder and the network-first rule still keeps the shell fresh.
 */
const CACHE = 'hmradio-__VERSION__';
const DEADLINE = 4000;
const SHELL = [
  '/', '/app.js', '/api.js', '/dom.js', '/glyphs.js', '/player.js',
  '/alarm.js', '/history.js', '/similar.js', '/view-attention.js', '/view-now.js', '/view-radio.js', '/view-library.js', '/view-podcasts.js', '/view-status.js', '/view-settings.js',
  '/style.css', '/tokens.css', '/primitives.css', '/netdot.css', '/netdot.js', '/icons.js',
  '/manifest.webmanifest',
  '/icons/icon.49440574.svg', '/icons/icon-180.65d5262a.png',
  '/icons/icon-192.0d2812e0.png', '/icons/icon-512.51f69882.png',
];

self.addEventListener('install', (e) => {
  e.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    for (const url of SHELL) {
      try { await cache.add(new Request(url, { cache: 'reload' })); } catch (_) { /* one miss is not fatal */ }
    }
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (e) => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (k !== CACHE) await caches.delete(k);
    await self.clients.claim();
  })());
});

function fetchWithin(req, ms) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  return fetch(req, { signal: ctl.signal }).finally(() => clearTimeout(timer));
}

const GONE = () => new Response(
  '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
  + '<title>HMRadio</title><body style="font:16px system-ui;margin:2rem">'
  + '<p>HMRadio cannot be reached. Check that the radio is on and on the same network.</p>'
  + '<p><a href="/">Try again</a></p>',
  { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });

self.addEventListener('fetch', (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api/')) return;
  e.respondWith((async () => {
    try {
      const res = await fetchWithin(req, DEADLINE);
      if (res.ok && res.type === 'basic') {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
      }
      return res;
    } catch (_) {
      const hit = await caches.match(req, { ignoreSearch: true });
      if (hit) return hit;
      if (req.mode === 'navigate') {
        const shell = await caches.match('/');
        if (shell) return shell;
      }
      return GONE();
    }
  })());
});
