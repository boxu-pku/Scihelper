const APP_CACHE_PREFIX = 'research-diary-cache';
const DEV_CACHE_RESET_KEY = 'research-diary-dev-cache-reset-v5-workbench';

async function clearDevelopmentCaches() {
  const hadController = Boolean(navigator.serviceWorker?.controller);
  const registrations = await navigator.serviceWorker.getRegistrations();
  await Promise.all(registrations.map((registration) => registration.unregister()));

  if ('caches' in window) {
    const cacheNames = await caches.keys();
    await Promise.all(
      cacheNames
        .filter((cacheName) => cacheName.startsWith(APP_CACHE_PREFIX))
        .map((cacheName) => caches.delete(cacheName))
    );
  }

  if (hadController && sessionStorage.getItem(DEV_CACHE_RESET_KEY) !== 'done') {
    sessionStorage.setItem(DEV_CACHE_RESET_KEY, 'done');
    window.location.reload();
    return true;
  }

  return false;
}

function registerProductionServiceWorker() {
  if (!('serviceWorker' in navigator)) return;

  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {
      // Offline support is best-effort; the app still works with browser storage.
    });
  });
}

async function startApplication() {
  if (import.meta.env.DEV && 'serviceWorker' in navigator) {
    const reloading = await clearDevelopmentCaches().catch(() => false);
    if (reloading) return;
  } else if (import.meta.env.PROD) {
    registerProductionServiceWorker();
  }

  await import('./main');
}

void startApplication();
