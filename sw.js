// App instalado: abre mesmo com internet ruim e recebe as notificações.
const CACHE = 'agenda-v4';
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));

// Sempre tenta a internet primeiro (versão nova no ar na hora); a cópia só entra se estiver offline.
self.addEventListener('fetch', e => {
  if (e.request.mode !== 'navigate') return;
  e.respondWith(
    fetch(e.request, { cache: 'no-cache' }).then(r => {
      if (r.ok) { const c = r.clone(); e.waitUntil(caches.open(CACHE).then(x => x.put(new URL(e.request.url).pathname, c))); }
      return r;
    }).catch(async () => (await caches.match(new URL(e.request.url).pathname)) || Response.error())
  );
});

self.addEventListener('push', e => {
  let d = {};
  try { d = e.data.json().data || {}; } catch (_) {}
  e.waitUntil(self.registration.showNotification(d.titulo || 'Lembrete de horário', {
    body: d.corpo || '', icon: 'icon-192.png', badge: 'icon-192.png', data: { salao: d.salao || '' }
  }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const s = e.notification.data && e.notification.data.salao;
  e.waitUntil(self.clients.openWindow(self.registration.scope + (s ? '?s=' + encodeURIComponent(s) : '')));
});
