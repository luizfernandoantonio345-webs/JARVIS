/*
 * Histórico do que a Sexta-Feira fez, com "Desfazer" (backend/extras/historico_acoes.py).
 * Abre por "abre o histórico", pelo botão da barra de cima (telas largas) e
 * pelas configurações (celular e visual clássico). Tudo que vem do servidor
 * entra com textContent.
 */
(function () {
  'use strict';
  const FILTROS = [['hoje', 'Hoje'], ['ontem', 'Ontem'], ['semana', '7 dias']];
  let painel = null, lista = null, aviso = null, dia = 'hoje', voltarPara = null, pedido = 0;

  function el(tag, cls, texto) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texto != null) e.textContent = texto;
    if (tag === 'button') e.type = 'button';
    return e;
  }

  async function api(caminho, opcoes) {
    const r = await fetch('/x/historico_acoes' + caminho, { signal: AbortSignal.timeout(15000), ...opcoes });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }

  function hora(ts) {
    const d = new Date(ts * 1000);
    const hm = d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
    return dia === 'semana' ? d.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' }) + ' ' + hm : hm;
  }

  function linha(x) {
    const li = el('li', 'ha-item' + (x.ok ? '' : ' ha-ruim') + (x.desfeita ? ' ha-desfeita' : ''));
    const t = el('time', 'ha-hora', hora(x.ts));
    t.dateTime = new Date(x.ts * 1000).toISOString();
    const corpo = el('div', 'ha-corpo');
    corpo.append(el('b', '', x.titulo), el('p', '', x.texto || ''),
      el('span', 'ha-estado', x.desfeita ? 'Desfeito' : x.ok ? 'Deu certo' : 'Não deu certo'));
    li.append(t, corpo);
    if (x.pode_desfazer) {
      const b = el('button', 'ha-btn', 'Desfazer');
      b.setAttribute('aria-label', 'Desfazer: ' + x.titulo + ' ' + (x.texto || ''));
      b.addEventListener('click', () => desfazer(x.id, b));
      li.append(b);
    }
    return li;
  }

  async function carregar() {
    const meu = ++pedido;                        // troca rápida de filtro: vale o último
    painel.querySelectorAll('.ha-filtro').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.dia === dia)));
    lista.setAttribute('aria-busy', 'true');
    try {
      const d = await api('?dia=' + dia);
      if (meu !== pedido) return;
      lista.replaceChildren(...d.itens.map(linha));
      if (!d.itens.length) lista.append(el('li', 'ha-vazio', 'Nenhuma ação registrada neste período.'));
    } catch (_) {
      if (meu === pedido) lista.replaceChildren(el('li', 'ha-vazio', 'Não consegui carregar o histórico. Confira se a Sexta-Feira está ligada.'));
    } finally {
      if (meu === pedido) lista.removeAttribute('aria-busy');
    }
  }

  async function desfazer(id, botao) {
    botao.disabled = true;
    try {
      const r = await api('/desfazer/' + id, { method: 'POST' });
      aviso.textContent = r.texto;
      aviso.classList.toggle('ha-ruim', !r.ok);
    } catch (_) {
      aviso.textContent = 'Não consegui desfazer agora.';
      aviso.classList.add('ha-ruim');
    }
    await carregar();
    if (painel && !painel.hidden) painel.focus(); // o botão clicado saiu da tela
  }

  function criar() {
    const fundo = el('div', 'ha-fundo');
    fundo.hidden = true;
    fundo.addEventListener('click', (e) => { if (e.target === fundo) fechar(); });
    painel = el('section', 'ha-painel');
    painel.tabIndex = -1;
    painel.setAttribute('role', 'dialog');
    painel.setAttribute('aria-modal', 'true');
    painel.setAttribute('aria-labelledby', 'haTitulo');
    const topo = el('header', 'ha-topo');
    const titulo = el('h2', '', 'Histórico de ações');
    titulo.id = 'haTitulo';
    const x = el('button', 'ha-fechar', '✕');
    x.setAttribute('aria-label', 'Fechar o histórico');
    x.addEventListener('click', fechar);
    topo.append(titulo, x);
    const filtros = el('div', 'ha-filtros');
    FILTROS.forEach(([id, nome]) => {
      const b = el('button', 'ha-filtro', nome);
      b.dataset.dia = id;
      b.addEventListener('click', () => { dia = id; aviso.textContent = ''; carregar(); });
      filtros.append(b);
    });
    aviso = el('p', 'ha-aviso');
    aviso.setAttribute('role', 'status');
    lista = el('ol', 'ha-lista');
    painel.append(topo, filtros, aviso, lista);
    fundo.append(painel);
    document.body.append(fundo);
  }

  // Na janela e na captura: o modo rosto e o app.js também capturam (Espaço = falar,
  // letra = abrir o campo de texto, Esc = esconder tudo) e roubavam o Espaço do botão
  function teclas(e) {
    if (!painel || painel.parentNode.hidden || !(painel.contains(e.target) || e.target === document.body)) return;
    e.stopPropagation();
    if (e.key === 'Escape') { e.preventDefault(); fechar(); return; }
    if (e.key !== 'Tab') return;
    const f = [...painel.querySelectorAll('button:not(:disabled)')];
    const primeiro = f[0], ultimo = f[f.length - 1], aqui = document.activeElement;
    if (e.shiftKey && (aqui === primeiro || aqui === painel)) { e.preventDefault(); ultimo.focus(); }
    else if (!e.shiftKey && aqui === ultimo) { e.preventDefault(); primeiro.focus(); }
  }

  function abrir() {
    if (!painel) criar();
    const fundo = painel.parentNode;
    if (fundo.hidden) voltarPara = document.activeElement;
    fundo.hidden = false;
    dia = 'hoje';
    aviso.textContent = '';
    painel.focus();
    carregar();
  }

  function fechar() {
    if (!painel || painel.parentNode.hidden) return;
    painel.parentNode.hidden = true;
    if (voltarPara && voltarPara.isConnected) voltarPara.focus();
  }

  function botoes() {
    const topo = document.getElementById('nv-acoes');
    if (topo) {
      const b = el('button', 'ha-abrir', 'HISTÓRICO');
      b.title = 'O que a Sexta-Feira fez';
      b.addEventListener('click', abrir);
      topo.append(b);
    }
    const conf = document.getElementById('settingsPanel');
    if (conf) {
      const b = el('button', 'sbtn', '↺ HISTÓRICO DE AÇÕES');
      b.addEventListener('click', () => { conf.classList.remove('show'); abrir(); });
      conf.append(b);
    }
  }

  window.addEventListener('keydown', teclas, true);
  window.JarvisHistorico = { abrir, fechar };
  // espera mesmo em 'interactive': a barra de cima (ui-nova.js) nasce neste evento
  if (document.readyState === 'complete') botoes();
  else document.addEventListener('DOMContentLoaded', botoes);
  // "abre o histórico": o mesmo canal das páginas da v6 (start() repetido não abre outro)
  import('/static/v6/events.js')
    .then((m) => { m.on('ui', (msg) => { if (msg.type === 'historico_acoes.abrir') abrir(); }); m.start(); })
    .catch(() => { /* sem a v6 na tela: ficam os botões */ });
})();
