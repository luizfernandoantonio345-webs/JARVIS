/**
 * Captura do comando de voz para o Whisper local.
 *
 * Camada 1 de ruido: o microfone abre com noiseSuppression, echoCancellation
 * e autoGainControl do WebRTC (o mesmo processamento do Meet), que limpa
 * ventilador, teclado e o eco da propria voz da Sexta-Feira saindo da caixa.
 *
 * O audio corre o tempo todo num buffer circular dos ultimos 6 s. Quando o
 * reconhecimento do Chrome percebe "Sexta-Feira", a gravacao comeca com os segundos
 * anteriores ja incluidos (pre-roll) — a frase inteira chega ao Whisper, mesmo
 * que a deteccao tenha atrasado. O fim e decidido por silencio: o nivel de
 * ruido de fundo e medido continuamente e "fala" e o que passa dele.
 *
 * Previa: com 0,5 s de pausa o trecho ja vai ao Whisper. Se a pessoa nao voltar
 * a falar, esse e o resultado (r.previa), e um comando completo encerra a
 * gravacao antes da pausa inteira.
 *
 * Saida: WAV PCM 16 kHz mono (o que o Whisper usa; nada de recompressao).
 */
(function () {
  'use strict';
  const ALVO_SR = 16000;
  const RING_S = 6;
  // 1 s: com 0,8 s uma pausa no meio da frase cortava o comando ("como os...").
  const SILENCIO_FIM_MS = 1400;  // pausa que encerra o comando (1 s cortava na respiracao)
  const PREVIA_MS = 500;         // pausa em que o Whisper adianta a transcricao
  const SEM_PREVIA_MS = 60000;   // servidor sem GPU: nao tenta de novo por 1 min
  let _semPreviaAte = 0;
  const SURDO_APOS_BIPE_MS = 450; // o proprio bipe nao conta como fala
  const FALA_MIN_BLOCOS = 3;      // ~130 ms seguidos acima do ruido = fala (estalo nao conta)
  let _surdoAte = 0;
  const PAUSA_WAKE_MS = 450;     // pausa depois de so "Sexta-Feira": hora do bipe
  const ESPERA_POS_WAKE_MS = 7000; // depois do bipe, tempo para comecar a falar
  const MAX_MS = 20000;          // comando mais longo que isto e cortado
  const ESPERA_FALA_MS = 6000;   // armado, sem ninguem falar: desiste

  let ctx = null, proc = null, stream = null, pronto = null;
  let ring = null, ringPos = 0, ringCheio = false;
  let piso = 0.003;              // nivel de ruido de fundo (RMS), adaptativo
  let cap = null;                // captura em andamento
  let nivelAtual = 0;
  const historico = [];

  function iniciar() {
    if (pronto) return pronto;
    pronto = (async () => {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          // Sem autoGainControl: nas pausas ele aumenta o ganho e o ruido
          // "vira fala" — a gravacao nao terminava. O volume e normalizado no
          // servidor antes do Whisper.
          echoCancellation: true, noiseSuppression: true, autoGainControl: false,
          channelCount: 1,
        },
      });
      const AC = window.AudioContext || window.webkitAudioContext;
      ctx = new AC();
      if (ctx.state === 'suspended') { try { await ctx.resume(); } catch (e) { /* gesto */ } }
      ring = new Float32Array(Math.ceil(ctx.sampleRate * RING_S));
      const src = ctx.createMediaStreamSource(stream);
      await ctx.audioWorklet.addModule('/static/voice-worklet.js');
      proc = new AudioWorkletNode(ctx, 'jarvis-captura');
      proc.port.onmessage = (e) => _bloco(e.data);
      src.connect(proc);
      // ligado a saida (mudo) para o grafo "puxar" o worklet
      const mudo = ctx.createGain();
      mudo.gain.value = 0;
      proc.connect(mudo).connect(ctx.destination);
      return true;
    })();
    pronto.catch(() => { pronto = null; });
    return pronto;
  }

  function _bloco(x) {
    // buffer circular
    for (let i = 0; i < x.length; i++) {
      ring[ringPos++] = x[i];
      if (ringPos >= ring.length) { ringPos = 0; ringCheio = true; }
    }
    let s = 0;
    for (let i = 0; i < x.length; i++) s += x[i] * x[i];
    const rms = Math.sqrt(s / x.length);
    nivelAtual = rms;
    // Piso de ruido = percentil 20 do nivel nos ultimos ~3 s. Antes subia
    // 0,2% por bloco: com ventilador/PC ligado levava minutos para alcancar o
    // ruido, tudo contava como fala e a gravacao so parava no limite de 15 s.
    historico.push(rms);
    if (historico.length > 70) historico.shift();
    if (historico.length >= 8) {
      const ord = historico.slice().sort((a, b) => a - b);
      piso = Math.max(ord[Math.floor(ord.length * 0.2)], 0.0008);
    }
    if (!cap) return;

    cap.blocos.push(new Float32Array(x));
    // Escuta continua (iPhone): enquanto ninguem fala, guarda so o pre-roll.
    // Sem isso 20 s de silencio iam inteiros para o Whisper a cada trecho.
    if (cap.aparar && !cap.ouviuFala) {
      cap.amostras += x.length;
      while (cap.amostras > cap.maxPre && cap.blocos.length > 1) cap.amostras -= cap.blocos.shift().length;
    }
    const agora = performance.now();
    // Mais sensivel que antes (3,2x / 0,006): voz baixa ou longe do microfone
    // tambem conta como fala.
    // Fala = acima do ruido de fundo E (depois que a pessoa ja falou) acima de
    // 15% do pico da propria fala nesta captura — evita que ruido logo depois
    // da frase segure a gravacao aberta.
    const limiar = Math.max(piso * 2.5, 0.003, cap.pico * 0.15);
    // O bipe saia pela caixa, entrava no microfone e contava como fala: a
    // gravacao do Super+J terminava antes de a pessoa falar.
    const acima = rms > limiar && agora >= _surdoAte;
    cap.seguidos = acima ? (cap.seguidos || 0) + 1 : 0;
    const fala = acima && (cap.ouviuFala || cap.seguidos >= FALA_MIN_BLOCOS);
    if (fala) { if (!cap.ouviuFala) cap.falaEm = agora; cap.ultimaFala = agora; cap.ouviuFala = true; cap.pico = Math.max(cap.pico, rms); }
    const dur = agora - cap.inicio;
    const pausa = agora - cap.ultimaFala;
    // Disse so "Sexta-Feira" e parou: bipe na hora e continua gravando o comando
    // na MESMA captura (o Whisper recebe "Sexta-Feira ... o que e Python").
    if (cap.ouviuFala && !cap.estendida && cap.soWake && pausa > PAUSA_WAKE_MS && cap.soWake()) {
      cap.estendida = true;
      cap.ouviuFala = false;
      cap.esperaFala = dur + ESPERA_POS_WAKE_MS;
      try { cap.aoSoWake && cap.aoSoWake(); } catch (e) { /* */ }
      return;
    }
    if (cap.ouviuFala && pausa > PREVIA_MS) _adiantar(cap, agora);
    const p = cap.previaFeita;
    const limite = p && p.fala === cap.ultimaFala && p.res.encerrar_ms
      ? Math.min(p.res.encerrar_ms, SILENCIO_FIM_MS) : SILENCIO_FIM_MS;
    if (cap.ouviuFala && pausa > limite) return _fim('silencio');
    if (!cap.ouviuFala && dur > cap.esperaFala) return _fim(cap.estendida ? 'silencio' : 'sem_fala');
    if (dur > MAX_MS) return _fim('max');
  }

  /** Transcreve o que ja foi dito enquanto a pausa corre: uma vez por pausa, uma por vez. */
  function _adiantar(c, agora) {
    if (!c.aoPausar || c.previaVoo || agora < _semPreviaAte) return;
    if (c.previa && c.previa.fala === c.ultimaFala) return;
    const fala = c.ultimaFala;
    c.previaVoo = true;
    const res = Promise.resolve(c.aoPausar(_juntar(c), c.estendida)).catch(() => null).then((j) => {
      c.previaVoo = false;
      if (j && j.reason === 'previa_indisponivel') { _semPreviaAte = performance.now() + SEM_PREVIA_MS; return null; }
      if (j) c.previaFeita = { fala, res: j };
      return j;
    });
    c.previa = { fala, res };
  }

  function _juntar(c) {
    const total = c.blocos.reduce((a, b) => a + b.length, 0);
    const pcm = new Float32Array(total);
    let o = 0;
    for (const b of c.blocos) { pcm.set(b, o); o += b.length; }
    return _wav(_reamostrar(pcm, ctx.sampleRate));
  }

  function _preRoll(ms) {
    const n = Math.min(Math.floor(ctx.sampleRate * ms / 1000), ringCheio ? ring.length : ringPos);
    const out = new Float32Array(n);
    let p = (ringPos - n + ring.length) % ring.length;
    for (let i = 0; i < n; i++) { out[i] = ring[p++]; if (p >= ring.length) p = 0; }
    return out;
  }

  function _fim(motivo) {
    const c = cap;
    cap = null;
    if (!c) return;
    if (motivo === 'sem_fala') return c.resolver({ motivo, wav: null });
    const total = c.blocos.reduce((a, b) => a + b.length, 0);
    c.resolver({ motivo, falaEm: c.falaEm, wav: _juntar(c), segundos: total / ctx.sampleRate, estendida: c.estendida,
                 previa: c.previa && c.previa.fala === c.ultimaFala ? c.previa.res : null });
  }

  function _reamostrar(x, sr) {
    if (sr === ALVO_SR) return x;
    const r = sr / ALVO_SR, n = Math.floor(x.length / r), y = new Float32Array(n);
    // media da janela = filtro passa-baixa simples antes de decimar (sem aliasing grosso)
    for (let i = 0; i < n; i++) {
      const a = Math.floor(i * r), b = Math.min(x.length, Math.floor((i + 1) * r));
      let s = 0;
      for (let j = a; j < b; j++) s += x[j];
      y[i] = s / Math.max(1, b - a);
    }
    return y;
  }

  function _wav(x) {
    const buf = new ArrayBuffer(44 + x.length * 2), v = new DataView(buf);
    const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    str(0, 'RIFF'); v.setUint32(4, 36 + x.length * 2, true); str(8, 'WAVE');
    str(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, ALVO_SR, true); v.setUint32(28, ALVO_SR * 2, true);
    v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    str(36, 'data'); v.setUint32(40, x.length * 2, true);
    for (let i = 0; i < x.length; i++) {
      const s = Math.max(-1, Math.min(1, x[i]));
      v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Blob([buf], { type: 'audio/wav' });
  }

  /**
   * Grava um comando. preRollMs: quanto do passado incluir (a frase ja
   * comecada). jaFalando: true quando o Chrome ja ouviu fala (nao esperar o
   * inicio). Resolve {motivo, wav: Blob|null, previa: Promise|null, falaEm: hora
   * (performance.now) em que a fala comecou}.
   * aoPausar(wav, estendida): transcreve durante a pausa (ver _adiantar).
   */
  function capturar({ preRollMs = 2500, jaFalando = true, esperaFalaMs = ESPERA_FALA_MS,
                      soWake = null, aoSoWake = null, aparar = false, aoPausar = null } = {}) {
    if (!ctx || !ring) return Promise.resolve({ motivo: 'sem_microfone', wav: null });
    if (cap) _fim('substituida');
    if (ctx.state === 'suspended') ctx.resume().catch(() => {});
    return new Promise((resolver) => {
      const agora = performance.now();
      const pre = _preRoll(preRollMs);
      cap = {
        blocos: [pre], amostras: pre.length, maxPre: Math.ceil(ctx.sampleRate * 0.5), aparar,
        inicio: agora, ultimaFala: agora,
        ouviuFala: jaFalando, esperaFala: esperaFalaMs, resolver,
        soWake, aoSoWake, aoPausar, estendida: false, pico: 0, falaEm: agora,
      };
    });
  }

  function cancelar() { if (cap) _fim('sem_fala'); }
  /** Encerra ja e entrega o que foi gravado (botao de microfone solto). */
  function encerrar() { if (cap) _fim('manual'); }

  /** Bipe curto de "estou ouvindo" (duas notas, ~0,2 s). */
  function bipe() {
    _surdoAte = performance.now() + SURDO_APOS_BIPE_MS;
    if (cap && !cap.ouviuFala) cap.ultimaFala = _surdoAte;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      const c = ctx || new AC();
      const t = c.currentTime;
      [[880, 0], [1320, 0.09]].forEach(([f, d]) => {
        const o = c.createOscillator(), g = c.createGain();
        o.frequency.value = f;
        g.gain.setValueAtTime(0.0001, t + d);
        g.gain.exponentialRampToValueAtTime(0.18, t + d + 0.015);
        g.gain.exponentialRampToValueAtTime(0.0001, t + d + 0.09);
        o.connect(g).connect(c.destination);
        o.start(t + d); o.stop(t + d + 0.1);
      });
    } catch (e) { /* sem audio */ }
  }

  // AudioContext nasce suspenso ate um gesto: sem isso o buffer nao enche.
  ['pointerdown', 'keydown', 'touchstart'].forEach((ev) => document.addEventListener(ev, () => {
    if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {});
  }, { capture: true, passive: true }));

  window.JarvisMic = {
    iniciar, capturar, cancelar, encerrar, bipe,
    capturando: () => !!cap,
    pisoRuido: () => piso,
    nivel: () => nivelAtual,
    estado: () => cap && { ouviuFala: cap.ouviuFala, pico: cap.pico, piso, nivel: nivelAtual, estendida: cap.estendida,
                           ms: Math.round(performance.now() - cap.inicio) },
  };
})();
