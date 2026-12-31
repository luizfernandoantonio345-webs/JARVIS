// Cliente da API da Sexta-Feira, sem dependência do VSCode (dá para testar com node).
'use strict';

function cabecalhos(token) {
  const h = { 'content-type': 'application/json' };
  if (token) h.authorization = `Bearer ${token}`;
  return h;
}

function base(url) {
  return String(url || 'http://localhost:8000').replace(/\/+$/, '');
}

/** GET /health. Devolve {ok, modelo} ou {ok:false, erro}. */
async function saude(url, token, timeoutMs = 4000) {
  try {
    const r = await fetch(`${base(url)}/health`, {
      headers: cabecalhos(token),
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!r.ok) return { ok: false, erro: `HTTP ${r.status}` };
    const j = await r.json();
    const degradado = Array.isArray(j.degraded) && j.degraded.length > 0;
    return { ok: j.status === 'ok', modelo: j.models && j.models.active, degradado };
  } catch (e) {
    return { ok: false, erro: e.name === 'TimeoutError' ? 'sem resposta' : 'fora do ar' };
  }
}

/**
 * POST /chat/stream e repassa cada evento SSE (já como objeto) para aoEvento.
 * Eventos do backend: token, turbo, reset, step, plan, sources, error, done.
 */
async function conversar({ url, token, mensagem, sessao, sinal, aoEvento }) {
  const r = await fetch(`${base(url)}/chat/stream`, {
    method: 'POST',
    headers: cabecalhos(token),
    body: JSON.stringify({ message: mensagem, session_id: sessao }),
    signal: sinal,
  });
  if (r.status === 401 || r.status === 403) {
    throw new Error('a Sexta-Feira recusou o acesso: rode o comando "Sexta-Feira: Conectar com o link de acesso" (Ctrl+Shift+P)');
  }
  if (!r.ok || !r.body) throw new Error(`a Sexta-Feira respondeu HTTP ${r.status}`);

  const leitor = r.body.getReader();
  const dec = new TextDecoder();
  let resto = '';
  for (;;) {
    const { value, done } = await leitor.read();
    if (done) break;
    resto += dec.decode(value, { stream: true });
    let fim;
    while ((fim = resto.indexOf('\n\n')) >= 0) {
      const bloco = resto.slice(0, fim);
      resto = resto.slice(fim + 2);
      for (const linha of bloco.split('\n')) {
        if (!linha.startsWith('data:')) continue;
        try {
          aoEvento(JSON.parse(linha.slice(5).trim()));
        } catch {
          // linha que não é JSON: ignora
        }
      }
    }
  }
}

/** Monta a pergunta sobre um trecho de código. */
function perguntaSobreTrecho({ pergunta, arquivo, linguagem, linhaIni, linhaFim, codigo, max }) {
  let trecho = codigo;
  let aviso = '';
  if (trecho.length > max) {
    trecho = trecho.slice(0, max);
    aviso = `\n(trecho cortado em ${max} caracteres)`;
  }
  const cerca = trecho.includes('```') ? '~~~' : '```';
  return (
    `${pergunta}\n\n` +
    `Arquivo: ${arquivo}, linhas ${linhaIni}-${linhaFim} (${linguagem})\n` +
    `${cerca}${linguagem}\n${trecho}\n${cerca}${aviso}`
  );
}

/**
 * Link de acesso do seguranca.py ("https://pc.tailnet.ts.net/?auth=TOKEN") ou só o token.
 * Devolve {url, token}; url vazio quando veio só o token.
 */
function lerLinkDeAcesso(texto) {
  const t = String(texto || '').trim();
  if (/^https?:\/\//i.test(t)) {
    try {
      const u = new URL(t);
      return { url: u.origin, token: (u.searchParams.get('auth') || '').trim() };
    } catch {
      // cai no caso de token puro
    }
  }
  return { url: '', token: t.replace(/^.*[?&]auth=/, '') };
}

module.exports = { saude, conversar, perguntaSobreTrecho, base, lerLinkDeAcesso };
