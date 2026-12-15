// Playlink service worker: network-only. Never cache /join/, /api/, or /ws.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  event.respondWith(fetch(event.request));
});

// A tapped "the PS5 is free" notification lands on the page it came from: focus
// the tab that is already open rather than stacking a second one on a phone.
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  event.waitUntil((async () => {
    const target = new URL(data.url || '/', self.location.origin).href;
    const same = (await self.clients.matchAll({ type: 'window', includeUncontrolled: true }))
      .filter((client) => {
        try { return new URL(client.url).origin === self.location.origin; } catch (_) { return false; }
      });
    if (same.length) {
      try {
        await same[0].focus();
        return;
      } catch (_) { /* the tab is gone; fall through and open one */ }
    }
    if (self.clients.openWindow) await self.clients.openWindow(target);
  })());
});
