/* Emergency replacement for sw.js: removes the offline worker from every browser that visits.
   Use only if a worker bug ever locks visitors out. See DEPLOY.md, "If the service worker breaks the site".
   It deletes every cache, unregisters itself and reloads open tabs. It never intercepts a request. */
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys()
      .then(function (names) { return Promise.all(names.map(function (n) { return caches.delete(n); })); })
      .then(function () { return self.registration.unregister(); })
      .then(function () { return self.clients.matchAll({ type: 'window' }); })
      .then(function (clients) { clients.forEach(function (c) { c.navigate(c.url); }); })
  );
});
