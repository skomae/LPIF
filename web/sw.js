// Service worker: shell precached so the app opens offline; story files cached
// the first time they are played, since the interpreter runs locally anyway.
// Bump CACHE when shipping a change — an old worker otherwise serves old code
// for a load, which looks exactly like "the deploy did nothing".

const CACHE = 'lpif-v30';
// Story files are large and never change, so they live in their own cache: a deploy replaces the
// shell and must not throw away every game the player has already downloaded for offline use.
const GAMES = 'lpif-games';

const SHELL = [
  './',
  'index.html',
  'styles.css',
  'manifest.webmanifest',
  'js/app.js',
  'js/agent.js',
  'js/layout.js',
  'js/splitter.js',
  'js/loops.js',
  'js/notebook.js',
  'js/inventory.js',
  'js/digest.js',
  'js/providers.js',
  'js/games.js',
  'js/zm.js',
  'js/wasm.js',
  'js/asr.js',
  'js/workers/llm.worker.js',
  'js/workers/asr.worker.js',
  'vendor/zmachine/zmachine.esm.min.js',
  'vendor/transformers/transformers.min.js',
  'icons/icon-192.png',
  'icons/icon-512.png',
  'icons/icon-maskable-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    // addAll fails the whole install if one entry 404s; add individually.
    await Promise.all(SHELL.map((url) => cache.add(new Request(url, { cache: 'reload' })).catch(() => {})));
    self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    await Promise.all(names.filter((n) => n !== CACHE && n !== GAMES).map((n) => caches.delete(n)));
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;   // never touch provider calls

  // Navigations: network-first, fall back to the cached shell when offline.
  if (req.mode === 'navigate') {
    event.respondWith((async () => {
      try {
        const fresh = await fetch(req);
        const cache = await caches.open(CACHE);
        cache.put('index.html', fresh.clone());
        return fresh;
      } catch {
        return (await caches.match('index.html')) || Response.error();
      }
    })());
    return;
  }

  // Story files never change: cache-first, then keep them.
  if (url.pathname.includes('/games/')) {
    event.respondWith((async () => {
      const cache = await caches.open(GAMES);
      const hit = await cache.match(req);
      if (hit) return hit;
      const res = await fetch(req);
      if (res.ok) cache.put(req, res.clone());
      return res;
    })());
    return;
  }

  // Everything else: serve cached immediately, refresh in the background.
  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const hit = await cache.match(req);
    const network = fetch(req).then((res) => {
      if (res.ok) cache.put(req, res.clone());
      return res;
    }).catch(() => null);
    return hit || (await network) || Response.error();
  })());
});
