/*
 * Service worker do JARVIS.
 *
 * Existe para o app ser instalavel como PWA (app.js registra /sw.js).
 * De proposito NAO guarda cache: tudo vai para a rede. Um SW com cache
 * serviria app.js antigo depois de uma atualizacao, e o JARVIS so funciona
 * com o backend no ar, entao modo offline nao traria nada.
 */
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));
