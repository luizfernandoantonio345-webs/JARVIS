/*
 * Abertura da Sexta-Feira: ao abrir a janela, um trecho da musica do proprio
 * usuario (data/intro/, fora do git; ver routes/intro.py) entra com fade, o
 * rosto pulsa no ritmo e a saudacao falada entra no fim, sobre o fade, como
 * no filme. Sem arquivo, so a saudacao.
 *
 *   - uma vez por janela (sessionStorage): recarregar a pagina nao repete;
 *   - Esc, o microfone, a barra de espaco ou "para"/"chega" por voz encerram;
 *   - enquanto toca, a escuta espera (app.js _jarvisFalando): a musica nao
 *     vira comando.
 *
 * window.JarvisIntro.tocando() / .parar()
 */
const FADE_IN = 1.2;          // s
const FADE_OUT = 3.0;         // s, no fim do trecho
const SAUDACAO_ANTES = 2.4;   // s antes do fim: a voz entra sobre o fade
const FADE_PARAR = 0.5;       // s, quando o usuario interrompe

let tocando = false;
let pararAgora = null;
window.JarvisIntro = { tocando: () => tocando, parar: () => { if (pararAgora) pararAgora(); } };

function mudo() {
  try { return typeof window._ttsMudo === 'function' && window._ttsMudo(); } catch (_) { return false; }
}

function saudar(texto) {
  if (!texto || mudo() || !window.JarvisTTS) return;
  try { window.JarvisTTS.falar(texto); } catch (_) { /* sem voz */ }
}

/** Espera o rosto 3D aparecer (ou desistir): a musica entra com ele na tela. */
function rostoPronto(limiteMs) {
  return new Promise((ok) => {
    const t0 = performance.now();
    const ver = () => {
      const pronto = document.querySelector('#nv-rosto.nv-pronto');
      const semRosto = !document.getElementById('nv-rosto') && performance.now() - t0 > 1500;
      if (pronto || semRosto || performance.now() - t0 > limiteMs) ok();
      else setTimeout(ver, 120);
    };
    ver();
  });
}

async function tocar(cfg) {
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return false;
  let url = '', ctx = null, el = null, fonte = null;
  const timers = [];
  const limpar = () => {
    timers.forEach(clearTimeout);
    tocando = false;
    pararAgora = null;
    window.JarvisRosto?.musica?.(null);
    try { el && el.pause(); } catch (_) { /* ja parado */ }
    try { fonte && fonte.disconnect(); } catch (_) { /* ja desligado */ }
    try { ctx && ctx.close(); } catch (_) { /* ja fechado */ }
    if (url) URL.revokeObjectURL(url);
    document.removeEventListener('keydown', aoTeclar, true);
    document.removeEventListener('pointerdown', aoTocar, true);
  };
  const aoTeclar = (e) => { if (e.key === 'Escape' || e.key === ' ') window.JarvisIntro.parar(); };
  const aoTocar = (e) => { if (e.target && e.target.closest && e.target.closest('#pttBtn')) window.JarvisIntro.parar(); };

  try {
    // blob: o seek para o "inicio" funciona sem Range no servidor
    const r = await fetch(cfg.audio, { cache: 'no-store' });
    if (!r.ok) return false;
    url = URL.createObjectURL(await r.blob());
    el = new Audio();
    el.preload = 'auto';
    el.src = url;
    await new Promise((ok, erro) => { el.onloadedmetadata = ok; el.onerror = () => erro(new Error('audio invalido')); });

    ctx = new AC({ latencyHint: 'playback' });
    fonte = ctx.createMediaElementSource(el);
    const ganho = ctx.createGain();
    const an = ctx.createAnalyser();
    an.fftSize = 512;
    an.smoothingTimeConstant = 0.6;
    ganho.gain.value = 0;
    fonte.connect(ganho); ganho.connect(an); an.connect(ctx.destination);

    const dur = Number.isFinite(el.duration) ? el.duration : cfg.segundos;
    const inicio = Math.min(cfg.inicio || 0, Math.max(0, dur - 3));
    const trecho = Math.max(3, Math.min(cfg.segundos, dur - inicio));
    el.currentTime = inicio;
    await ctx.resume();
    await el.play();                       // autoplay barrado: cai no catch
    if (ctx.state !== 'running') throw new Error('audio suspenso');

    tocando = true;
    const t0 = ctx.currentTime;
    const vol = Math.max(0, Math.min(1, cfg.volume));
    ganho.gain.setValueAtTime(0, t0);
    ganho.gain.linearRampToValueAtTime(vol, t0 + Math.min(FADE_IN, trecho / 3));
    ganho.gain.setValueAtTime(vol, t0 + Math.max(FADE_IN, trecho - FADE_OUT));
    ganho.gain.linearRampToValueAtTime(0, t0 + trecho);
    window.JarvisRosto?.musica?.(an);

    if (cfg.saudacao) timers.push(setTimeout(() => saudar(cfg.saudacao), Math.max(0, trecho - SAUDACAO_ANTES) * 1000));
    timers.push(setTimeout(limpar, trecho * 1000 + 100));
    el.onended = limpar;
    // interrompido: fade curto e nada de saudacao (o usuario quer falar)
    pararAgora = () => {
      timers.forEach(clearTimeout);
      const agora = ctx.currentTime;
      ganho.gain.cancelScheduledValues(agora);
      ganho.gain.setValueAtTime(ganho.gain.value, agora);
      ganho.gain.linearRampToValueAtTime(0, agora + FADE_PARAR);
      pararAgora = null;
      setTimeout(limpar, FADE_PARAR * 1000 + 50);
    };
    document.addEventListener('keydown', aoTeclar, true);
    document.addEventListener('pointerdown', aoTocar, true);
    return true;
  } catch (err) {
    console.info('[Intro] musica nao tocou (' + ((err && err.message) || err) + '); so a saudacao');
    limpar();
    return false;
  }
}

async function iniciar() {
  if (!document.documentElement.classList.contains('ui-nova')) return;
  try {
    if (sessionStorage.getItem('jarvis_intro')) return;
    sessionStorage.setItem('jarvis_intro', '1');
  } catch (_) { /* sem sessionStorage: toca toda vez */ }
  let cfg;
  try {
    const r = await fetch('/intro', { cache: 'no-store' });
    if (!r.ok) return;
    cfg = await r.json();
  } catch (_) { return; }
  if (!cfg || !cfg.ativo) return;
  await rostoPronto(5000);
  if (window._outraJanelaFala) return;   // outra janela do PC ja faz a abertura
  if (cfg.audio && await tocar(cfg)) return;
  if (cfg.saudacao) setTimeout(() => saudar(cfg.saudacao), 700);
}

iniciar().catch((err) => console.warn('[Intro] falhou', err));
