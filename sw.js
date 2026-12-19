// Service Worker (OFFLINE_V1): Seite und Skripte auch ohne Netz laden.
const CACHE = 'lifeos-v3';
const SHELL = ['./', './index.html', './manifest.webmanifest', './icon-192.png', './icon-512.png'];
// Fremd-Skripte der App. Sie kommen ohne CORS und sind "opaque": nur so werden sie auch gespeichert.
const CDN = [
  'https://cdn.tailwindcss.com/3.4.17',
  'https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js',
  'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2'
];
const NO_CACHE_HOSTS = ['supabase.co', 'api.groq.com'];
const TIMEOUT_MS = 4000;

self.addEventListener('install', e => {
  e.waitUntil(
    caches.open(CACHE).then(c => Promise.allSettled([
      ...SHELL.map(u => c.add(u)),
      ...CDN.map(u => fetch(u, { mode: 'no-cors' }).then(r => c.put(u, r)))
    ]))
  );
  self.skipWaiting();
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
  );
  self.clients.claim();
});

function networkFirst(req) {
  const nav = req.mode === 'navigate';
  const timeout = new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), TIMEOUT_MS));
  return Promise.race([fetch(req), timeout])
    .then(res => {
      if (res && (res.ok || res.type === 'opaque')) {
        const copy = res.clone();
        caches.open(CACHE).then(c => c.put(req, copy));
      }
      return res;
    })
    .catch(async () => {
      const hit = await caches.match(req, { ignoreSearch: nav });
      if (hit) return hit;
      if (nav) {
        const idx = (await caches.match('./index.html')) || (await caches.match('./'));
        if (idx) return idx;
      }
      return Response.error();
    });
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const host = new URL(req.url).hostname;
  if (NO_CACHE_HOSTS.some(h => host.endsWith(h))) return; // API nie cachen
  e.respondWith(networkFirst(req));
});
