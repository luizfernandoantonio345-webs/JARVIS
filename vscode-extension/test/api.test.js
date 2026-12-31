// node --test vscode-extension/test
// Sobe um servidor falso que imita o /health e o /chat/stream da Sexta-Feira.
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const http = require('node:http');
const api = require('../jarvis-api');

function servidor(handler) {
  return new Promise((ok) => {
    const s = http.createServer(handler);
    s.listen(0, '127.0.0.1', () => ok({ s, url: `http://127.0.0.1:${s.address().port}/` }));
  });
}

test('saude: no ar, com modelo', async () => {
  const { s, url } = await servidor((req, res) => {
    res.setHeader('content-type', 'application/json');
    res.end(JSON.stringify({ status: 'ok', models: { active: 'qwen2.5:7b' }, degraded: [] }));
  });
  try {
    assert.deepStrictEqual(await api.saude(url), { ok: true, modelo: 'qwen2.5:7b', degradado: false });
  } finally { s.close(); }
});

test('saude: fora do ar', async () => {
  const r = await api.saude('http://127.0.0.1:1', '', 1000);
  assert.strictEqual(r.ok, false);
});

test('conversar: junta eventos quebrados no meio e manda token e sessao', async () => {
  let recebido;
  const { s, url } = await servidor((req, res) => {
    let corpo = '';
    req.on('data', (c) => { corpo += c; });
    req.on('end', () => {
      recebido = { corpo: JSON.parse(corpo), auth: req.headers.authorization, path: req.url };
      res.setHeader('content-type', 'text/event-stream');
      const sse = 'data: {"type":"token","content":"Olá, "}\n\n' +
                  'data: {"type":"token","content":"senhor."}\n\n' +
                  'data: {"type":"done","action":"chat"}\n\n';
      // manda em pedaços que cortam um evento ao meio
      res.write(sse.slice(0, 20));
      setTimeout(() => { res.write(sse.slice(20, 50)); }, 10);
      setTimeout(() => { res.end(sse.slice(50)); }, 20);
    });
  });
  try {
    const eventos = [];
    await api.conversar({ url, token: 'abc', mensagem: 'oi', sessao: 'vscode-1', aoEvento: (e) => eventos.push(e) });
    assert.deepStrictEqual(recebido, { corpo: { message: 'oi', session_id: 'vscode-1' }, auth: 'Bearer abc', path: '/chat/stream' });
    assert.deepStrictEqual(eventos.map((e) => e.type), ['token', 'token', 'done']);
    assert.strictEqual(eventos.filter((e) => e.type === 'token').map((e) => e.content).join(''), 'Olá, senhor.');
  } finally { s.close(); }
});

test('conversar: 401 vira mensagem clara', async () => {
  const { s, url } = await servidor((req, res) => { res.statusCode = 401; res.end(); });
  try {
    await assert.rejects(api.conversar({ url, mensagem: 'oi', sessao: 'x', aoEvento() {} }), /link de acesso/);
  } finally { s.close(); }
});

test('perguntaSobreTrecho: corta trecho grande e troca a cerca se o codigo tem ```', () => {
  const p = api.perguntaSobreTrecho({
    pergunta: 'Explique', arquivo: 'a.md', linguagem: 'markdown', linhaIni: 1, linhaFim: 3,
    codigo: '```js\nx\n```' + 'y'.repeat(100), max: 30,
  });
  assert.match(p, /^Explique\n\nArquivo: a.md, linhas 1-3 \(markdown\)\n~~~markdown\n/);
  assert.match(p, /trecho cortado em 30 caracteres/);
});

test('lerLinkDeAcesso: link completo, token puro e vazio', () => {
  const tok = 'a'.repeat(64);
  assert.deepStrictEqual(api.lerLinkDeAcesso(` https://pc.tail1.ts.net/?auth=${tok}\n`),
    { url: 'https://pc.tail1.ts.net', token: tok });
  assert.deepStrictEqual(api.lerLinkDeAcesso(`http://localhost:8000/x?foo=1&auth=${tok}`),
    { url: 'http://localhost:8000', token: tok });
  assert.deepStrictEqual(api.lerLinkDeAcesso(tok), { url: '', token: tok });
  assert.deepStrictEqual(api.lerLinkDeAcesso(''), { url: '', token: '' });
});
