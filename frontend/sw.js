/**
 * JARVIS Service Worker — PWA (instalável) com fallback offline.
 *
 * - Estáticos: network-first. Atualizações do app.js/style.css aparecem na
 *   hora; o cache só é usado quando o servidor está fora do ar.
 * - API: nunca cacheada (respostas como /memory e /chat não ficam guardadas
 *   no navegador). Offline, devolve 503 com JSON explicando.
 * - WebSocket: ignorado pelo SW.
 */

const CACHE_NAME = 'jarvis-v13';
const OFFLINE_URL = '/';

const PRECACHE_ASSETS = ['/', '/manifest.json'];

const API_PREFIXES = [
  '/health', '/status', '/chat', '/voice', '/agents', '/tts-iron',
  '/investigate', '/analyze', '/architect', '/generate',
  '/tasks', '/memory', '/metrics', '/network', '/security', '/ws', '/push',
  '/intro',  // a musica de abertura nao vai para o cache do navegador
  '/api',  // v6 (tarefas, PC, globo, conexoes...): dado vivo, nunca do cache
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

// Aviso do JARVIS (lembrete, site pronto) com o app fechado. No iOS so chega
// com o JARVIS na Tela de Inicio e a permissao dada pelo botao "Ativar avisos".
self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = { body: event.data && event.data.text() }; }
  event.waitUntil(
    self.registration.showNotification(data.title || 'JARVIS', {
      body: data.body || 'Aviso do JARVIS',
      tag: data.tag || 'jarvis',
      data: { url: data.url || '/' },
    })
  );
});

// Tocar no aviso abre (ou traz para frente) o JARVIS
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const alvo = new URL((event.notification.data && event.notification.data.url) || '/', self.location.origin).href;
  event.waitUntil((async () => {
    const janelas = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const j of janelas) {
      if (j.url.startsWith(self.location.origin)) { await j.focus(); return; }
    }
    await self.clients.openWindow(alvo);
  })());
});
