// moooney instalable: el navegador exige un service worker. No guarda nada en caché (los datos siempre
// del servidor); solo deja pasar las peticiones.
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function () {});
