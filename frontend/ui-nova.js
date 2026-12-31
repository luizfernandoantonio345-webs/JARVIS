/*
 * Visual novo da Sexta-Feira (padrao). Nao muda a logica do app.js: so reposiciona
 * os elementos que ja existem (mesmos ids) em colunas, barra superior e dock.
 *
 *   ?ui=classica / ?ui=nova  escolhe e lembra (localStorage jarvis_ui)
 *   Ctrl+Shift+U             alterna e recarrega
 *
 * Carregado no <head> (sincrono) para aplicar a classe antes da pintura.
 */
(function () {
  'use strict';
  const CHAVE = 'jarvis_ui';
  try {
    const q = new URLSearchParams(location.search).get('ui');
    if (q === 'nova' || q === 'classica') localStorage.setItem(CHAVE, q);
  } catch (_) { /* sem localStorage: fica o padrao */ }
  let modo = 'nova';
  try { modo = localStorage.getItem(CHAVE) || 'nova'; } catch (_) { /* padrao */ }

  function alternar() {
    try { localStorage.setItem(CHAVE, modo === 'nova' ? 'classica' : 'nova'); } catch (_) { return; }
    location.reload();
  }
  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey && e.shiftKey && (e.key === 'U' || e.key === 'u')) { e.preventDefault(); alternar(); }
  });
  window.JarvisUI = { modo: () => modo, alternar };

  if (modo !== 'nova') return;
  document.documentElement.classList.add('ui-nova');

  const $ = (id) => document.getElementById(id);
  function div(id, cls) {
    const d = document.createElement('div');
    d.id = id;
    if (cls) d.className = cls;
    return d;
  }
  function mover(destino, ids) {
    ids.forEach((id) => { const el = $(id); if (el) destino.appendChild(el); });
  }

  const DIAS = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'];
  const MESES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
  function relogio(el) {
    const n = new Date();
    const hm = `${String(n.getHours()).padStart(2, '0')}:${String(n.getMinutes()).padStart(2, '0')}`;
    el.innerHTML = `<b>${hm}</b><span>${DIAS[n.getDay()]}, ${n.getDate()} de ${MESES[n.getMonth()]}</span>`;
  }

  function montar() {
    const cena = $('scene') || document.body;

    // atmosfera: aurora e piso em perspectiva, atras de tudo
    const aurora = div('nv-aurora');
    aurora.innerHTML = '<i></i><i></i><i></i>';
    cena.prepend(div('nv-chao'));
    cena.prepend(aurora);

    // barra superior: marca | relogio | sessao, foco, escuta
    const topo = div('nv-top');
    const marca = div('nv-marca');
    marca.innerHTML = '<i></i><b>SEXTA-FEIRA</b><span>assistente pessoal</span>';
    const hora = div('nv-hora');
    relogio(hora);
    setInterval(() => relogio(hora), 15000);
    const acoes = div('nv-acoes');
    mover(acoes, ['wakeWordLed', 'sessionDropdown', 'focusBtn']);
    topo.append(marca, hora, acoes);
    cena.appendChild(topo);

    // colunas: sistema/clima/agentes a esquerda, conversa/eventos a direita
    const esq = div('nv-col-esq', 'nv-col');
    const dir = div('nv-col-dir', 'nv-col');
    // nomes curtos: cabem inteiros mesmo em 1366px
    const TITULOS = { w0: 'Conversa', w1: 'Eventos', w2: 'Sistema', w3: 'Agentes' };
    Object.entries(TITULOS).forEach(([id, t]) => {
      const el = document.querySelector(`#${id} .wt`);
      if (el) el.textContent = t;
    });
    mover(esq, ['w2', 'w3']);
    mover(dir, ['w0', 'w1']);
    // contêiner transparente no desktop; no celular vira a folha rolável
    // dos painéis (ui-nova.css, modo-rosto.js)
    const colunas = div('nv-colunas');
    colunas.append(esq, dir);
    cena.appendChild(colunas);

    // o widget de clima da v6 entra depois (import dinamico): vai para a
    // esquerda, entre Sistema e Agentes, quando aparecer
    const encaixarClima = () => {
      const w = $('v6-weather');
      if (w && w.parentNode !== esq) { esq.insertBefore(w, $('w3')); sincronizar(); return true; }
      return !!w;
    };
    // o clima acompanha a visibilidade dos cards do app.js (somem em repouso)
    const w2 = $('w2');
    const sincronizar = () => {
      const w = $('v6-weather');
      if (w && w2) w.classList.toggle('nv-vis', w2.classList.contains('show'));
    };
    if (w2) new MutationObserver(sincronizar).observe(w2, { attributes: true, attributeFilter: ['class'] });
    if (!encaixarClima()) {
      const obs = new MutationObserver(() => { if (encaixarClima()) obs.disconnect(); });
      obs.observe(document.body, { childList: true, subtree: true });
      setTimeout(() => obs.disconnect(), 60000);
    }

    // dock: configuracoes | campo de texto | microfone | headset
    const dock = div('nv-dock');
    mover(dock, ['settingsBtn', 'cmdinput', 'pttBtn', 'headsetBtn', 'muteBtn']);
    cena.appendChild(dock);

    // feed so com o que importa: sem conquistas e avisos internos do navegador
    const RUIDO = /CONQUISTA|Wake Lock|MediaSession|Service Worker|PWA:|Mermaid|^Mobile:|^Celular:|^Rede: http|^NEW:/i;
    const addOrig = window.addEvent;
    if (typeof addOrig === 'function') {
      window.addEvent = function (tipo, msg) {
        if (RUIDO.test(String(msg || ''))) return;
        return addOrig.apply(this, arguments);
      };
    }
    // as mensagens da carga do app.js chegaram antes do filtro
    try {
      /* global sysEvents, renderEventsPanel */
      for (let i = sysEvents.length - 1; i >= 0; i--) if (RUIDO.test(sysEvents[i].msg)) sysEvents.splice(i, 1);
      renderEventsPanel();
    } catch (_) { /* app.js sem o feed */ }

    // opcao no painel de configuracoes
    const painel = $('settingsPanel');
    if (painel) {
      const b = document.createElement('button');
      b.className = 'sbtn';
      b.type = 'button';
      b.textContent = '◐ VISUAL CLÁSSICO (Ctrl+Shift+U)';
      b.addEventListener('click', alternar);
      painel.appendChild(b);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', montar);
  else montar();
})();
