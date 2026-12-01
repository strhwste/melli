// Melli service worker. Rules: the page is always network-first (no stale UI after a deploy), /api and /ws are NEVER cached,
// only icons are cached so the app shell has its icon offline.
const ICONS = 'melli-assets-v2';   // bump when icons or fonts change (v2: new logo)
self.addEventListener('install', e => { self.skipWaiting(); });
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== ICONS).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin) return;
  if (u.pathname.startsWith('/api') || u.pathname.startsWith('/ws') || u.pathname.startsWith('/internal')) return;   // never cache live data
  if (u.pathname.startsWith('/static/icons/') || u.pathname.startsWith('/static/fonts/')) {
    e.respondWith(caches.open(ICONS).then(c => c.match(e.request).then(h => h || fetch(e.request).then(r => { c.put(e.request, r.clone()); return r; }))));
    return;
  }
  if (e.request.mode === 'navigate') {   // page: network first, offline fallback is a tiny notice
    e.respondWith(fetch(e.request).catch(() => new Response('<meta charset="utf-8"><body style="background:#0B0B0C;color:#EDEDEF;font-family:system-ui;padding:2rem">Melli ist gerade nicht erreichbar.</body>', {headers: {'content-type': 'text/html'}})));
  }
});
