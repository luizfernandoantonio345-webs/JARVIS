/*
 * A mesma conversa no PC e no iPhone (backend/extras/mesma_conversa.py).
 * O socket só avisa que há novidade; a busca é por número de sequência, então
 * reconectar recupera o que faltou, em ordem e sem repetir. O que veio de outro
 * aparelho aparece aqui e nunca é falado: só fala quem pediu.
 */
(function () {
  'use strict';
  const est = { conversa: '', seq: 0, fora: false };
  let enviados = [], pular = 0, ocupado = false, deNovo = false;
  let fundo = null, lista = null, todas = [];
  const NO_PC = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);

  function el(tag, cls, texto) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texto != null) e.textContent = texto;
    if (tag === 'button') e.type = 'button';
    return e;
  }

  async function api(caminho, corpo) {
    const r = await fetch('/x/mesma_conversa/' + caminho, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sessao: _sessionId, ...corpo }), signal: AbortSignal.timeout(15000) });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }

  // O turno que esta janela pediu já está no log dela. Duas janelas do mesmo
  // navegador têm a mesma sessão: por isso conta o envio, não a sessão.
  function jaMostrei(m) {
    if (!m.minha) return false;
    if (m.papel !== 'user') { if (pular) { pular--; return true; } return false; }
    enviados = enviados.filter((x) => Date.now() - x.em < 900000);
    if (!enviados.length) return false;
    const i = enviados.findIndex((x) => x.txt === m.texto.trim());
    // sem texto igual: o pedido foi reescrito no PC ("faz igual ontem")
    enviados = i < 0 ? [] : enviados.slice(i + 1);
    pular = 1;
    return true;
  }

  const hora = (ts) => new Date(ts * 1000).toLocaleTimeString('pt-BR', { hour12: false });

  function aplicar(r) {
    const primeira = !est.conversa;
    if (r.trocou) {
      est.seq = 0; enviados = []; pular = 0; todas = [];
      if (!primeira) convHistory.length = 0;
    }
    est.conversa = r.conversa;
    let deFora = null;
    const novas = r.mensagens.filter((m) => m.seq > est.seq);
    for (const m of novas) {
      est.seq = m.seq;
      todas.push(m);
      if (!r.trocou && jaMostrei(m)) continue;
      convHistory.push({ id: 'mc_' + m.seq, role: m.papel === 'user' ? 'user' : 'jarvis', text: m.texto, ts: hora(m.ts) });
      if (!r.trocou && !m.minha) deFora = m;
    }
    while (convHistory.length > 40) convHistory.shift();
    todas = todas.slice(-200);
    if (novas.length || r.trocou) {
      renderConvPanel();
      document.getElementById('convCount').textContent = convHistory.length + ' msgs';
      desenhar();
    }
    if (deFora && !aberto()) {
      addEvent('info', 'CONVERSA: ' + (deFora.de || 'outro aparelho'));
      if (!NO_PC) showToast((deFora.de || 'Outro aparelho') + ': ' + deFora.texto.slice(0, 90), 'info');
    }
  }

  async function sincronizar() {
    if (est.fora) return;
    if (ocupado) { deNovo = true; return; }
    ocupado = true;
    try {
      do {
        deNovo = false;
        // resposta chegando nesta janela: as mensagens de fora entram depois dela
        while (currentStream) await new Promise((ok) => setTimeout(ok, 300));
        const r = await api('sincronizar', { conversa: est.conversa, desde: est.seq });
        if (r.fora) { est.fora = true; return; }
        if (currentStream) { deNovo = true; continue; }
        aplicar(r);
        if (r.mais) deNovo = true;
      } while (deNovo);
    } catch (_) { /* sem conexão: o socket ou a volta à tela tenta de novo */ } finally { ocupado = false; }
  }

  // ── Painel (no celular o log da tela fica escondido) ──────────────────────
  const aberto = () => !!fundo && !fundo.hidden;

  function linha(m) {
    const li = el('li', m.papel === 'user' ? 'mc-eu' : 'mc-ela');
    li.append(el('span', 'mc-quem', (m.papel === 'user' ? 'Você' : 'Sexta-Feira') + (m.de && !m.minha ? ' · ' + m.de : '') + ' · ' + hora(m.ts).slice(0, 5)),
      el('p', '', m.texto));
    return li;
  }

  function desenhar() {
    if (!aberto()) return;
    lista.replaceChildren(...(todas.length ? todas.map(linha) : [el('li', 'mc-vazio', 'Nenhuma mensagem nesta conversa ainda.')]));
    lista.scrollTop = lista.scrollHeight;
  }

  function criar() {
    fundo = el('div', 'mc-fundo');
    fundo.hidden = true;
    fundo.addEventListener('click', (e) => { if (e.target === fundo) fechar(); });
    const p = el('section', 'mc-painel');
    p.tabIndex = -1;
    p.setAttribute('role', 'dialog');
    p.setAttribute('aria-label', 'Conversa');
    const topo = el('header', 'mc-topo'), nova = el('button', '', 'Nova conversa'), x = el('button', 'mc-x', '✕');
    x.setAttribute('aria-label', 'Fechar a conversa');
    x.addEventListener('click', fechar);
    nova.addEventListener('click', async () => {
      nova.disabled = true;
      try { await api('nova'); await sincronizar(); } catch (_) { showToast('Não consegui começar outra conversa.', 'error'); }
      nova.disabled = false;
    });
    topo.append(el('h2', '', 'Conversa'), nova, x);
    lista = el('ol', 'mc-lista');
    p.append(topo, lista);
    fundo.append(p);
    document.body.append(fundo);
  }

  function abrir() {
    if (!fundo) criar();
    fundo.hidden = false;
    desenhar();
    fundo.firstChild.focus();
  }
  function fechar() { if (fundo) fundo.hidden = true; }

  async function iniciar() {
    const conf = document.getElementById('settingsPanel');
    if (conf) {
      const b = el('button', 'sbtn', '☰ CONVERSA');
      b.addEventListener('click', () => { conf.classList.remove('show'); abrir(); });
      conf.append(b);
    }
    await sincronizar();
    const url = new URL(location.href), pedida = url.searchParams.has('conversa');   // veio do aviso no celular
    if (pedida) { url.searchParams.delete('conversa'); history.replaceState({}, '', url); }
    const ultima = todas[todas.length - 1];
    if (!est.fora && (pedida || (!NO_PC && innerWidth < 1000 && ultima && Date.now() / 1000 - ultima.ts < 43200))) abrir();
  }

  window.JarvisConversa = { abrir, fechar, sincronizar, enviei: (msg) => enviados.push({ txt: msg.trim(), em: Date.now() }) };
  // na captura: o app.js usa Esc para esconder tudo
  window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && aberto()) { e.stopPropagation(); fechar(); } }, true);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) sincronizar(); });
  window.addEventListener('online', () => sincronizar());
  if (document.readyState === 'complete') iniciar();
  else document.addEventListener('DOMContentLoaded', iniciar);
  import('/static/v6/events.js')
    .then((m) => { m.on('conversa', () => sincronizar()); m.start(); })
    .catch(() => setInterval(sincronizar, 15000));
})();
