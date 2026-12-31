/**
 * Sexta-Feira Service Worker — PWA (instalável) com fallback offline.
 *
 * - Estáticos: network-first. Atualizações do app.js/style.css aparecem na
 *   hora; o cache só é usado quando o servidor está fora do ar.
 * - API: nunca cacheada (respostas como /memory e /chat não ficam guardadas
 *   no navegador). Offline, devolve 503 com JSON explicando.
 * - WebSocket: ignorado pelo SW.
 */

const CACHE_NAME = 'sexta-feira-v23';

const PRECACHE_ASSETS = ['/', '/manifest.json'];

const API_PREFIXES = [
  '/health', '/status', '/chat', '/voice', '/agents', '/tts-iron',
  '/investigate', '/analyze', '/architect', '/generate',
  '/tasks', '/memory', '/metrics', '/network', '/security', '/ws', '/push',
  '/intro',  // a musica de abertura nao vai para o cache do navegador
  '/x/',  // extras (backend/extras)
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

// Sem conexao com o PC: a pagina diz o que fazer. Antes abria a copia velha
// do app guardada no cache, que parecia "antiga e quebrada" (no iPhone, quase
// sempre e o Tailscale desligado).
const PAGINA_OFFLINE = `<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>Sexta-Feira</title></head>
<body style="margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#01070d;color:#cfefff;font:16px/1.5 system-ui,sans-serif;text-align:center">
<div style="padding:32px;max-width:420px"><div style="font-size:13px;letter-spacing:.3em;color:#00e5ff">SEXTA-FEIRA</div>
<h1 style="font-size:22px;font-weight:600;margin:14px 0">Sem conexão com o PC</h1>
<p>A Sexta-Feira roda no seu computador. Confira se o PC está ligado e, no celular, abra o app <b>Tailscale</b> e ligue a conexão.</p>
<button onclick="location.reload()" style="margin-top:18px;padding:12px 26px;border-radius:24px;border:1px solid #00e5ff;background:transparent;color:#00e5ff;font-size:16px">Tentar de novo</button>
</div></body></html>`;

async function networkFirst(request) {
  try {
    // no-cache: sempre confere a versao no servidor (304 quando nao mudou);
    // o cache HTTP do Safari servia o app.js antigo depois de atualizar
    const response = await fetch(request, { cache: 'no-cache' });
    if (response.ok && request.method === 'GET') {
      const cache = await caches.open(CACHE_NAME);
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    if (request.mode === 'navigate') {
      return new Response(PAGINA_OFFLINE, { headers: { 'Content-Type': 'text/html; charset=utf-8' } });
    }
    return (await caches.match(request)) || new Response('', { status: 503 });
  }
}

async function networkOnly(request) {
  try {
    return await fetch(request);
  } catch {
    return new Response(
      JSON.stringify({ error: 'offline', message: 'Sexta-Feira offline.' }),
      { status: 503, headers: { 'Content-Type': 'application/json' } }
    );
  }
}

// Aviso da Sexta-Feira (lembrete, site pronto) com o app fechado. No iOS so chega
// com a Sexta-Feira na Tela de Inicio e a permissao dada pelo botao "Ativar avisos".
self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = { body: event.data && event.data.text() }; }
  event.waitUntil(
    self.registration.showNotification(data.title || 'Sexta-Feira', {
      body: data.body || 'Aviso da Sexta-Feira',
      tag: data.tag || 'jarvis',
      data: { url: data.url || '/' },
    })
  );
});

// Tocar no aviso abre (ou traz para frente) a Sexta-Feira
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
