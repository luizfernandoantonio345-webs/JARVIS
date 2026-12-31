/**
 * Aviso de "pode falar": aparece enquanto a próxima frase vale sem "Sexta-Feira".
 * O app.js avisa pelo evento 'jarvis-conversa'; no PC, enquanto estiver aberto,
 * confere com o servidor se a conversa já foi encerrada por voz.
 */
(function () {
  'use strict';
  const NO_PC = ['localhost', '127.0.0.1', '::1', '[::1]'].includes(location.hostname);
  const el = document.createElement('div');
  el.id = 'conversaAviso';
  el.setAttribute('role', 'status');
  el.innerHTML = '<i></i><span></span><b></b>';
  document.body.appendChild(el);
  const texto = el.querySelector('span'), barra = el.querySelector('b');
  let vigia = null, fim = null, ctx = null;

  function fechar() {
    clearInterval(vigia); clearTimeout(fim);
    vigia = null;
    el.classList.remove('on');
  }

  // Curto (60 ms) e baixo: a escuta só considera fala a partir de 120 ms.
  function som() {
    try {
      ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
      if (ctx.state !== 'running') { ctx.resume().catch(() => {}); return; }
      const o = ctx.createOscillator(), g = ctx.createGain(), t = ctx.currentTime;
      o.frequency.value = 1050;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.04, t + 0.015);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.06);
      o.connect(g).connect(ctx.destination);
      o.start(t); o.stop(t + 0.07);
    } catch (e) { /* sem áudio */ }
  }

  function mostrar(e) {
    clearTimeout(fim);
    el.classList.add('on');
    el.classList.toggle('modo', !!e.modo);
    texto.textContent = e.modo ? 'MODO CONVERSA' : 'PODE FALAR';
    barra.style.animation = 'none';
    if (!e.modo) {
      void barra.offsetWidth;                       // reinicia a contagem
      barra.style.animation = `conversaResta ${e.restante_ms}ms linear forwards`;
    }
    fim = setTimeout(fechar, e.restante_ms);
  }

  async function conferir() {
    try {
      const r = await fetch('/x/conversa_continua/estado');
      const e = r.ok ? await r.json() : null;
      if (vigia && !(e && e.aberta)) fechar();
    } catch (err) { fechar(); }
  }

  window.addEventListener('jarvis-conversa', (ev) => {
    const e = ev.detail || {};
    if (!e.aberta) return fechar();
    const abriuAgora = !vigia;
    mostrar(e);
    if (abriuAgora && e.som) som();
    clearInterval(vigia);
    vigia = setInterval(NO_PC ? conferir : () => {}, 1000);
  });
})();
