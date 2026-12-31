/*
 * Painel de detalhes: o que a Sexta-Feira diz que "esta na tela" aparece aqui.
 *
 * Usa o painel grande que ja existe (#richPanel) com:
 *   - os passos ao vivo (pesquisando, lendo cada site, escrevendo);
 *   - a resposta inteira em markdown, com as citacoes [n] virando links;
 *   - os cards das fontes (imagem, titulo, site, trecho).
 * Abre sozinho quando ha passos/fontes, quando a fala foi cortada ("Os
 * detalhes estao na tela"), quando ha codigo ou a resposta e longa. Fica
 * aberto ate o ✕, o Esc, um clique fora ou o proximo comando.
 *
 * Depende de app.js (openRichPanel, closeRichPanel, renderMd, escHtml).
 */
(function () {
  'use strict';
  const LONGA = 320;              // caracteres: acima disso a resposta vai para o painel
  const ICONE = { ativo: '◌', ok: '✓', erro: '✕' };

  let st = null;                  // estado do comando atual
  let pendente = 0;               // requestAnimationFrame do texto

  function _novo(pergunta) {
    return { pergunta: pergunta || '', passos: [], fontes: [], consulta: '', texto: '', aberto: false };
  }

  function _el(id) { return document.getElementById(id); }
  function _painel() { return _el('richPanel'); }
  function _aberto() { return !!(st && st.aberto && _painel() && _painel().classList.contains('dt')); }

  function _url(u) {
    try {
      const x = new URL(String(u || ''));
      return (x.protocol === 'https:' || x.protocol === 'http:') ? x.href : '';
    } catch (_) { return ''; }
  }

  function _renderPassos() {
    const box = _el('dtPassos');
    if (!box) return;
    box.innerHTML = st.passos.map(p =>
      `<div class="dt-passo dt-${escHtml(p.estado)}"><span class="dt-ico">${ICONE[p.estado] || '•'}</span>` +
      `<span>${escHtml(p.texto)}</span></div>`).join('');
    box.style.display = st.passos.length ? '' : 'none';
  }

  function _citacoes(html) {
    // [1] -> link para a fonte 1 (so numeros que existem)
    return html.replace(/\[(\d{1,2})\]/g, (m, n) => {
      const f = st.fontes[Number(n) - 1];
      const u = f && _url(f.url);
      return u ? `<a class="dt-cit" href="${escHtml(u)}" target="_blank" rel="noopener noreferrer" ` +
        `title="${escHtml(f.titulo || f.site || '')}">[${n}]</a>` : m;
    });
  }

  function _renderTexto() {
    pendente = 0;
    const box = _el('dtTexto');
    if (!box) return;
    box.innerHTML = st.texto ? _citacoes(renderMd(st.texto)) : '<div class="rp-loading"><div class="rp-spin"></div><span>PENSANDO...</span></div>';
  }

  function _renderFontes() {
    const box = _el('dtFontes');
    if (!box) return;
    const itens = st.fontes.map((f, i) => {
      const u = _url(f.url);
      if (!u) return '';
      const img = f.imagem && _url(f.imagem).startsWith('https://')
        ? `<img src="${escHtml(_url(f.imagem))}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">`
        : `<div class="dt-fonte-sem">${escHtml((f.site || '?').slice(0, 1).toUpperCase())}</div>`;
      const meta = [f.site, f.data].filter(Boolean).map(escHtml).join(' · ');
      return `<a class="dt-fonte" href="${escHtml(u)}" target="_blank" rel="noopener noreferrer">${img}` +
        `<div class="dt-fonte-txt"><b>[${i + 1}] ${escHtml(f.titulo || f.site || u)}</b>` +
        `<span>${meta}</span><p>${escHtml((f.trecho || '').slice(0, 180))}</p></div></a>`;
    }).join('');
    box.innerHTML = itens ? `<div class="rp-section-title">FONTES${st.consulta ? ' — ' + escHtml(st.consulta) : ''}</div>` +
      `<div class="dt-fontes">${itens}</div>` : '';
  }

  function abrir() {
    if (!st) st = _novo('');
    if (_aberto()) return;
    const tit = st.pergunta ? st.pergunta.slice(0, 70) + (st.pergunta.length > 70 ? '…' : '') : 'DETALHES';
    const comFontes = st.fontes.length || st.passos.some(p => p.id === 'web');
    openRichPanel(tit, comFontes ? 'INTERNET' : 'DETALHES', comFontes ? 'rp-badge-web' : 'rp-badge-code');
    _painel().classList.add('dt');
    _el('richPanelBackdrop')?.classList.add('dt');
    document.body.classList.add('dt-on');
    _el('rpBody').innerHTML = '<div id="dtPassos" class="dt-passos"></div><div id="dtTexto" class="dt-texto"></div><div id="dtFontesBox"><div id="dtFontes"></div></div>';
    st.aberto = true;
    _renderPassos(); _renderTexto(); _renderFontes();
  }

  // modo so rosto (modo-rosto.js): nada abre sozinho; "mostra detalhes" abre
  function _auto() {
    if (!(window.JarvisModoRosto && window.JarvisModoRosto.ativo())) abrir();
  }

  function fechar() {
    if (!_painel() || !_painel().classList.contains('dt')) return;
    closeRichPanel();
  }

  // closeRichPanel (✕, Esc, clique fora) tambem limpa o modo detalhes
  function _aoFechar() {
    _painel()?.classList.remove('dt');
    _el('richPanelBackdrop')?.classList.remove('dt');
    document.body.classList.remove('dt-on');
    if (st) st.aberto = false;
  }

  const api = {
    /** Novo comando: fecha o painel anterior e zera o estado. */
    novo(pergunta) { fechar(); st = _novo(pergunta); },
    passo(ev) {
      if (!st) st = _novo('');
      const i = st.passos.findIndex(p => p.id === ev.id);
      const p = { id: String(ev.id || ''), estado: String(ev.estado || 'ativo'), texto: String(ev.texto || '') };
      if (i >= 0) st.passos[i] = p; else st.passos.push(p);
      _auto(); _renderPassos();
    },
    fontes(ev) {
      if (!st) st = _novo('');
      st.fontes = Array.isArray(ev.items) ? ev.items.slice(0, 8) : [];
      st.consulta = String(ev.consulta || '');
      _auto();
      const b = _el('rpBadge'); if (b) { b.textContent = 'INTERNET'; b.className = 'rp-badge rp-badge-web'; }
      _renderFontes(); _renderTexto();
    },
    /** Texto completo ate agora (cada token). So desenha se estiver aberto. */
    texto(t) {
      if (!st) st = _novo('');
      st.texto = String(t || '');
      if (_aberto() && !pendente) pendente = requestAnimationFrame(_renderTexto);
      if (!_aberto() && /```/.test(st.texto)) _auto();
    },
    /** O modelo vai responder de novo (pesquisou depois de recusar). */
    reset() { if (st) { st.texto = ''; if (_aberto()) _renderTexto(); } },
    /** Fim da resposta: abre se ficou longa ou se a fala foi cortada. */
    fim(t, { cortou = false, forcar = false } = {}) {
      if (!st) st = _novo('');
      if (t != null) st.texto = String(t);
      if (forcar) abrir();
      else if (cortou || st.texto.length > LONGA || /```/.test(st.texto)) _auto();
      if (_aberto()) _renderTexto();
    },
    abrir, fechar,
    aberto: _aberto,
    _aoFechar,
  };
  window.JarvisDetalhes = api;

  // openRichPanel/closeRichPanel sao globais do app.js: embrulha para saber
  // quando fechou e para outro uso do painel (OSINT, codigo) sair do modo detalhes
  const _fecharOrig = window.closeRichPanel;
  if (typeof _fecharOrig === 'function') {
    window.closeRichPanel = function () { _fecharOrig.apply(this, arguments); _aoFechar(); };
  }
  const _abrirOrig = window.openRichPanel;
  if (typeof _abrirOrig === 'function') {
    window.openRichPanel = function () { _aoFechar(); return _abrirOrig.apply(this, arguments); };
  }
})();
