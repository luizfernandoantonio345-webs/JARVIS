/*
 * A janela conta ao backend como está (backend/extras/autodiagnostico.py): conexão,
 * versão dos arquivos da tela e quando falou. Vai por HTTP porque é justamente o
 * WebSocket que pode ter caído. Também se reconecta e, parada, recarrega a tela velha.
 */
(function () {
  'use strict';
  const BATIDA_MS = 30000, PARADA_MS = 180000, CHAVE = 'friday_recarregou';
  const id = 'j' + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
  let falas = [], falando = null, usada = Date.now();

  ['pointerdown', 'keydown'].forEach((e) => document.addEventListener(e, () => { usada = Date.now(); }, { capture: true, passive: true }));

  // uma resposta são várias frases coladas: contam como uma fala só
  window.addEventListener('jarvis-tts', (e) => {
    const estado = (e.detail || {}).estado, agora = Date.now();
    if (estado === 'tocando') {
      const ultima = falas[falas.length - 1];
      if (!falando) falando = ultima && agora - ultima[1] < 1500 ? falas.pop() : [agora, agora];
    } else if (falando && (estado === 'fim' || estado === 'erro')) {
      falando[1] = agora;
      falas.push(falando);
      falas = falas.slice(-10);
      falando = null;
    }
  });

  // variáveis do app.js (let no topo do script): existem para os outros scripts, fora do window
  const conectada = () => typeof ws !== 'undefined' && !!ws && ws.readyState === 1;

  function ocupada() {
    const digitando = document.getElementById('cmdtext');
    return (typeof currentStream !== 'undefined' && !!currentStream) || (typeof _vozOcupada !== 'undefined' && _vozOcupada) ||
      !!(window.JarvisTTS && window.JarvisTTS.estaFalando()) || !!(window.JarvisIntro && window.JarvisIntro.tocando()) ||
      !!(digitando && digitando.value.trim());
  }

  function reconectar() {
    // só depois que o app.js desistiu: com uma tentativa marcada, seriam duas conexões
    if (typeof ws === 'undefined' || typeof connectWS !== 'function' || !ws || ws.readyState !== 3) return;
    if (wsRetry <= _wsMaxRetry) return;
    wsRetry = 0;
    connectWS();
  }

  function recarregar(alvo, forcar) {
    if (!alvo || ocupada() || (!forcar && Date.now() - usada < PARADA_MS)) return;
    try {
      // uma vez por versão: se nem recarregando ela muda, insistir viraria um laço
      if (!forcar && sessionStorage.getItem(CHAVE) === alvo) return;
      sessionStorage.setItem(CHAVE, alvo);
    } catch (_) { return; }
    location.reload();
  }

  async function bater() {
    const agora = Date.now();
    const versoes = [...document.querySelectorAll('script[src*="/static/"],link[href*="/static/"]')]
      .map((x) => { const u = new URL(x.src || x.href); return u.pathname + u.search; }).slice(0, 80);
    const todas = falando ? falas.concat([[falando[0], agora]]) : falas;
    const rosto = window.JarvisRosto && window.JarvisRosto.saude ? window.JarvisRosto.saude() : null;
    const audio = window.JarvisTTS && window.JarvisTTS.diag ? window.JarvisTTS.diag() : {};
    try {
      const r = await fetch('/x/autodiagnostico/janela', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(8000),
        body: JSON.stringify({ id, endereco: location.hostname, ws: conectada(),
          mic: typeof _whisperOk !== 'undefined' && !!_whisperOk, bloqueada: !!audio.bloqueado, rosto, versoes,
          falas: todas.filter((f) => agora - f[1] < 600000).slice(-10).map((f) => [agora - f[0], agora - f[1]]) }),
      });
      if (!r.ok) return;
      const d = await r.json();
      reconectar();                      // o backend respondeu: dá para tentar o WebSocket de novo
      recarregar(d.recarregar, d.forcar);
    } catch (_) { /* backend fora do ar: a tela já mostra */ }
  }
  setTimeout(bater, 5000);
  setInterval(bater, BATIDA_MS);
})();
