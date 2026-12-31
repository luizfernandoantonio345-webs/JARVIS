/*
 * Modo "so o rosto" (visual novo): a tela mostra so o rosto da Sexta-Feira, a
 * legenda do que ele fala e o microfone. Cards, barra superior, menu e
 * rodape so aparecem quando o usuario pede, por voz ou texto:
 *
 *   "configuracoes", "mostra os paineis", "mostrar tudo"  -> tudo aparece
 *   "esconde os paineis", "fechar", "so o rosto"           -> volta ao rosto
 *   "mostra detalhes" / "fecha os detalhes"                -> cartao completo
 *
 * Nao muda a logica do app.js: filtra showAll/showW (chamados sozinhos ao
 * mandar mensagem, ao apertar o microfone, ao responder...) e intercepta as
 * frases acima antes do runCmd. Digitar em qualquer lugar abre o campo.
 *
 * localStorage nv_paineis = 'sempre' -> painéis como antes (sem este modo)
 * window.JarvisModoRosto.ativo() / .mostrar() / .esconder()
 */
(function () {
  'use strict';
  const html = document.documentElement;
  if (!html.classList.contains('ui-nova')) return;
  let pref = '';
  try { pref = localStorage.getItem('nv_paineis') || ''; } catch (_) { /* padrao */ }
  if (pref === 'sempre') return;

  /* global showAll, showW, hideAll, runCmd, addConvEntry, addEvent, _fullResponseText, _ttsMudo, _hasInteracted:writable */
  const showAllOrig = window.showAll;
  const showWOrig = window.showW;
  const runCmdOrig = window.runCmd;
  if (typeof showAllOrig !== 'function' || typeof runCmdOrig !== 'function') return;

  let pedido = false;                 // o usuario pediu os paineis
  const ativo = () => !pedido;
  function aplicar() { html.classList.toggle('nv-so-rosto', !pedido); }

  // ninguem abre os cards sozinho enquanto o rosto estiver sozinho
  window.showAll = function () { return pedido ? showAllOrig.apply(this, arguments) : undefined; };
  window.showW = function () { return pedido ? showWOrig.apply(this, arguments) : undefined; };

  function falar(t) {
    try {
      if (typeof _ttsMudo === 'function' && _ttsMudo()) return;
      if (window.JarvisTTS) window.JarvisTTS.falar(t);
    } catch (_) { /* sem voz */ }
  }

  function mostrar() {
    pedido = true;
    aplicar();
    showAllOrig();
  }
  function esconder() {
    pedido = false;
    try { hideAll(); } catch (_) { /* app.js sem cards */ }
    window.JarvisDetalhes?.fechar();
    aplicar();
  }
  function detalhes() {
    let texto = '';
    try { texto = _fullResponseText || ''; } catch (_) { /* sem resposta */ }
    if (!texto && !(window.JarvisDetalhes && window.JarvisDetalhes.aberto())) {
      falar('Ainda não há detalhes, senhor.');
      return;
    }
    window.JarvisDetalhes?.fim(texto || null, { forcar: true });
  }

  // frases ancoradas (a frase inteira), na mesma normalizacao do runCmd
  const ART = '(?:(?:todas?|todos?)\\s+)?(?:as|os|a|o)?\\s*';
  const ALVO = '(?:configuracoes|configuracao|paineis|painel|informacoes|cards|tudo|dashboard)';
  const FRASES = [
    { re: new RegExp(`^(?:(?:me\\s+)?(?:mostra|mostrar|mostre|abre|abrir|abra|exibe|exibir|ver)\\s+)?${ART}${ALVO}$`),
      faz: () => { mostrar(); falar('Painéis abertos, senhor.'); } },
    { re: new RegExp(`^(?:(?:fecha|fechar|feche|esconde|esconder|esconda|oculta|ocultar|tira|tirar)(?:\\s+${ART}${ALVO})?|(?:so|somente|apenas)\\s+o\\s+rosto|modo\\s+rosto|hide)$`),
      faz: () => { esconder(); } },
    { re: /^(?:(?:me\s+)?(?:mostra|mostrar|mostre|abre|abrir|abra|ver)\s+(?:os\s+|o\s+)?detalhes?|detalhes)$/,
      faz: detalhes },
    { re: /^(?:fecha|fechar|feche|esconde|esconder)\s+(?:os\s+|o\s+)?detalhes?$/,
      faz: () => window.JarvisDetalhes?.fechar() },
  ];
  function normalizar(raw) {
    return window._nomeDela(raw).toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
      .replace(/^((?:friday|jarvis)[\s,]+)/, '').replace(/[.!?,;:]+/g, ' ').replace(/\s+/g, ' ').trim();
  }
  window.runCmd = function (raw) {
    const chave = normalizar(raw);
    const f = chave && FRASES.find((x) => x.re.test(chave));
    if (!f) return runCmdOrig.apply(this, arguments);
    // o app.js esconde tudo 8 s depois de abrir se ninguem interagiu
    try { _hasInteracted = true; } catch (_) { /* app.js sem a variavel */ }
    try { addConvEntry('user', raw); addEvent('info', 'TELA: ' + chave); } catch (_) { /* sem feed */ }
    f.faz();
    return undefined;
  };

  // digitar em qualquer lugar abre o campo de texto (o dock fica so com o microfone)
  const campo = document.getElementById('cmdtext');
  document.addEventListener('keydown', (e) => {
    if (pedido || !campo || e.ctrlKey || e.metaKey || e.altKey || e.key.length !== 1) return;
    const alvo = e.target;
    if (alvo && (alvo.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(alvo.tagName))) return;
    html.classList.add('nv-digitando');
    campo.focus();
  }, true);
  if (campo) {
    campo.addEventListener('blur', () => { if (!campo.value) html.classList.remove('nv-digitando'); });
    campo.addEventListener('keydown', (e) => { if (e.key === 'Escape') { campo.value = ''; campo.blur(); } });
  }

  window.JarvisModoRosto = { ativo, mostrar, esconder };
  aplicar();
  try { hideAll(); } catch (_) { /* nada aberto */ }
})();
