/**
 * JARVIS Service Worker — PWA (instalável) com fallback offline.
 *
 * - Estáticos: network-first. Atualizações do app.js/style.css aparecem na
 *   hora; o cache só é usado quando o servidor está fora do ar.
 * - API: nunca cacheada (respostas como /memory e /chat não ficam guardadas
 *   no navegador). Offline, devolve 503 com JSON explicando.
 * - WebSocket: ignorado pelo SW.
 */

const CACHE_NAME = 'jarvis-v10';
const OFFLINE_URL = '/';

const PRECACHE_ASSETS = ['/', '/manifest.json'];

const API_PREFIXES = [
  '/health', '/status', '/chat', '/voice', '/agents', '/tts-iron',
  '/investigate', '/analyze', '/architect', '/generate',
  '/tasks', '/memory', '/metrics', '/network', '/security', '/ws',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE_ASSETS).catch(() => {}))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(
        names.filter((n) => n !== CACHE_NAME).map((n) => caches.delete(n))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (url.protocol === 'ws:' || url.protocol === 'wss:') return;
  if (url.origin !== self.location.origin) return;
  const isApi = API_PREFIXES.some((p) => url.pathname.startsWith(p));
  event.respondWith(isApi ? networkOnly(request) : networkFirst(request));
});

async function networkFirst(request) {
  try {
    const response = await fetch(request);
    if (response.ok && request.method === 'GET') {
      const cache = await caches.open(CACHE_NAME);
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    const cached = (await caches.match(request)) || (await caches.match(OFFLINE_URL));
    return cached || new Response(
      '<html><body style="background:#000;color:#00e5ff;font-family:monospace;text-align:center;padding:40px"><h1>J.A.R.V.I.S.</h1><p>Offline. Conecte ao servidor para continuar.</p></body></html>',
      { headers: { 'Content-Type': 'text/html' } }
    );
  }
}

async function networkOnly(request) {
  try {
    return await fetch(request);
  } catch {
    return new Response(
      JSON.stringify({ error: 'offline', message: 'JARVIS offline.' }),
      { status: 503, headers: { 'Content-Type': 'application/json' } }
    );
  }
}

self.addEventListener('push', (event) => {
  const data = event.data ? event.data.json() : {};
  event.waitUntil(
    self.registration.showNotification(data.title || 'JARVIS', {
      body: data.body || 'Notificacao do JARVIS',
      tag: 'jarvis-notification',
    })
  );
});
