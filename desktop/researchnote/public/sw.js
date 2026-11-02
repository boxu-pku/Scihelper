const CACHE_NAME = 'research-diary-cache-v4-workbench';
const APP_SHELL = [
  '/',
  '/index.html',
  '/manifest.webmanifest',
  '/brand/researchapp-mark.svg',
  '/icons/v2/favicon.svg',
  '/icons/v2/icon-192.png',
  '/icons/v2/icon-512.png',
  '/icons/v2/icon-maskable-192.png',
  '/icons/v2/icon-maskable-512.png'
];
const APP_SHELL_URLS = new Set(
  APP_SHELL.map((pathname) => new URL(pathname, self.location.origin).href)
);

function canCache(response) {
  const cacheControl = response.headers.get('cache-control') || '';
  return response.ok && response.type !== 'opaque' && !cacheControl.includes('no-store');
}

function respondNetworkFirst(event, fallbackRequest = event.request) {
  const networkResponse = fetch(event.request);

  // Runtime cache writes must keep the worker alive until the cloned body has
  // been consumed. Firefox can otherwise retain a partial ES-module response
  // and leave the next navigation waiting indefinitely.
  event.waitUntil(
    networkResponse
      .then((response) => {
        if (!canCache(response)) return undefined;
        const copy = response.clone();
        return caches.open(CACHE_NAME).then((cache) => cache.put(fallbackRequest, copy));
      })
      .catch(() => undefined)
  );

  event.respondWith(
    networkResponse.catch(async (networkError) => {
      const cached = await caches.match(fallbackRequest);
      if (cached) return cached;
      throw networkError;
    })
  );
}

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(APP_SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key.startsWith('research-diary-cache') && key !== CACHE_NAME).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;

  const url = new URL(event.request.url);
  const isAuthoritativeRuntimeRequest = url.origin === self.location.origin && (
    url.pathname.startsWith('/api/') || url.pathname.startsWith('/data/')
  );
  if (isAuthoritativeRuntimeRequest) {
    // API responses and SSE are the local backend's authoritative state. They
    // must never be satisfied from Cache Storage.
    event.respondWith(fetch(event.request));
    return;
  }
  const isDevelopmentModule = url.origin === self.location.origin && (
    url.pathname.startsWith('/src/') ||
    url.pathname.startsWith('/@vite/') ||
    url.pathname.startsWith('/@react-refresh') ||
    url.pathname.startsWith('/node_modules/.vite/')
  );

  if (isDevelopmentModule) {
    event.respondWith(fetch(event.request));
    return;
  }

  if (event.request.mode === 'navigate') {
    respondNetworkFirst(event, '/index.html');
    return;
  }

  if (APP_SHELL_URLS.has(event.request.url)) {
    event.respondWith(
      caches.match(event.request).then((cached) => cached || fetch(event.request))
    );
    return;
  }

  if (url.origin === self.location.origin) {
    respondNetworkFirst(event);
  }
});
