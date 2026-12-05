const CACHE_NAME = 'hris-offline-attendance-v1';
const APP_SHELL = [
  '/static/attendance-offline.html',
  '/static/attendance-offline.js',
  '/static/attendance-offline-page.js'
];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.addAll(APP_SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(names => Promise.all(
    names.filter(name => name.startsWith('hris-offline-attendance-') && name !== CACHE_NAME)
      .map(name => caches.delete(name))
  )).then(() => self.clients.claim()));
});

self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  if (APP_SHELL.includes(url.pathname)) {
    event.respondWith(caches.match(url.pathname).then(cached => cached || fetch(event.request)));
  } else if (event.request.mode === 'navigate' &&
      ['/', '/login', '/dashboard_staff', '/attendance/correction'].includes(url.pathname)) {
    event.respondWith(fetch(event.request).catch(() => caches.match('/static/attendance-offline.html')));
  }
});
