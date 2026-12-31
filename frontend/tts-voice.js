/**
 * TTS no navegador — faz o orb reagir à voz REAL da Sexta-Feira.
 *
 * O áudio toca no navegador e a Web Audio API mede a amplitude, para o orb
 * responder às vogais e pausas em vez de pulsar numa senoide fixa.
 *
 * Fila por frase: o app.js entrega cada frase assim que o modelo termina de
 * escrevê-la (`enfileirar`). A síntese das próximas começa na hora, em paralelo,
 * e elas tocam em ordem — a primeira frase sai enquanto o resto ainda está
 * sendo gerado, em vez de esperar a resposta inteira.
 *
 * A frase da vez toca enquanto o áudio ainda chega (MediaSource). Onde o
 * navegador não suporta (iPhone), ou se a transmissão cair, toca o arquivo inteiro.
 *
 * Autoplay: o Chrome só libera som depois de um clique/tecla. O primeiro gesto
 * destrava o áudio; se uma fala for barrada antes disso, ela fica guardada e
 * toca no gesto seguinte, e a página recebe o evento 'jarvis-tts' para avisar.
 *
 * Uso:
 *     JarvisTTS.falar('Sistemas operacionais, senhor.');   // substitui o que estiver tocando
 *     JarvisTTS.enfileirar('Primeira frase.');               // soma à fila
 *     JarvisTTS.nivelTTS();  // 0..1 — ligado no 'tal' do drawOrb
 */

const ENDPOINT = '/tts-iron/tts';
const SUAVIZACAO = 0.84;   // mesmo valor do analisador de microfone do app.js
// Margem após o fim: o reconhecimento de voz ainda entrega o final da
// própria fala da Sexta-Feira um instante depois de o áudio parar.
const MARGEM_ECO_MS = 1200;

let ctx = null;
let analisador = null;
let bins = null;
let elemento = null;
let fonteLigada = false;
let tocando = false;        // há áudio saindo agora
let nivel = 0;
let _fimEm = 0;
let _geracao = 0;           // muda a cada calar(): itens antigos se descartam
let _fila = [];             // [{texto, som: Promise<Blob|Fluxo|null>|null, ger, resolver}]
const ADIANTAR = 3;         // frases sintetizadas antes da vez: resposta longa não pede 20 de uma vez
let _rodando = false;
let _bloqueado = null;      // item barrado pelo autoplay, à espera de gesto

function _avisar(estado, info) {
  try { window.dispatchEvent(new CustomEvent('jarvis-tts', { detail: { estado, info } })); } catch { /* */ }
}

/** Estado do audio, para diagnostico (relatado ao backend pela janela). */
export function diag() {
  return {
    ctx: ctx ? ctx.state : 'sem-contexto', analiseLigada: fonteLigada, tocando,
    fila: _fila.length, bloqueado: _bloqueado !== null,
    elemento: elemento ? { pausado: elemento.paused, mudo: elemento.muted, volume: elemento.volume,
                           erro: elemento.error ? elemento.error.code : null } : null,
  };
}

function _garantir() {
  if (elemento) return;
  elemento = new Audio();
  elemento.preload = 'auto';
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return;
  ctx = new AC();
  analisador = ctx.createAnalyser();
  analisador.fftSize = 512;
  analisador.smoothingTimeConstant = SUAVIZACAO;
  bins = new Uint8Array(analisador.frequencyBinCount);
}

/**
 * Liga o elemento ao analisador só com o contexto RODANDO. Ligado a um
 * contexto suspenso, o elemento "toca" em silêncio — e a ligação não se
 * desfaz. Sem contexto, ele toca direto no alto-falante (sem reação do orb).
 */
async function _ligarAnalise() {
  if (fonteLigada || !ctx) return;
  if (ctx.state === 'suspended') {
    try { await ctx.resume(); } catch { /* sem gesto ainda */ }
  }
  if (ctx.state !== 'running') return;
  try {
    const fonte = ctx.createMediaElementSource(elemento);
    _efeitoIA(fonte, analisador);
    analisador.connect(ctx.destination);
    fonteLigada = true;
  } catch (err) {
    console.warn('[TTS] análise indisponível; tocando sem reação', err);
  }
}

/**
 * "Voz de IA" (amostra 8 escolhida pelo dono): o sinal seco mais duas cópias
 * muito próximas (9 e 17 ms — dão o timbre levemente metálico) e quatro ecos
 * curtos decrescentes (sala pequena). Ganho final normaliza o volume.
 */
const EFEITO_IA = {
  dobras: [[0.009, 0.45], [0.017, 0.25]],
  sala: [[0.045, 0.22], [0.080, 0.14], [0.130, 0.08], [0.190, 0.04]],
  ganho: 0.5,  // soma dos ramos ~2,2x: evita estourar
};
function _efeitoIA(fonte, destino) {
  const saida = ctx.createGain();
  saida.gain.value = EFEITO_IA.ganho;
  fonte.connect(saida);
  for (const [seg, g] of [...EFEITO_IA.dobras, ...EFEITO_IA.sala]) {
    const atraso = ctx.createDelay(1);
    atraso.delayTime.value = seg;
    const ganho = ctx.createGain();
    ganho.gain.value = g;
    fonte.connect(atraso).connect(ganho).connect(saida);
  }
  saida.connect(destino);
}

const MP3 = 'audio/mpeg';
const AO_VIVO = typeof MediaSource !== 'undefined' && MediaSource.isTypeSupported(MP3);

/** MP3 que ainda está chegando: guarda os pedaços e avisa quem estiver tocando. */
class Fluxo {
  constructor(resp) {
    this.pedacos = [];
    this.estado = 'chegando';   // 'completo' | 'caiu'
    this.aoMudar = null;
    this._ler(resp.body.getReader());
  }
  async _ler(leitor) {
    try {
      for (;;) {
        const { done, value } = await leitor.read();
        if (done) break;
        this.pedacos.push(value);
        if (this.aoMudar) this.aoMudar();
      }
      this.estado = 'completo';
    } catch { this.estado = 'caiu'; }
    if (this.aoMudar) this.aoMudar();
  }
}

function _sintetizar(texto, aoVivo = AO_VIVO) {
  const url = `${ENDPOINT}?text=${encodeURIComponent(texto.slice(0, 500))}&lang=pt${aoVivo ? '&stream=1' : ''}`;
  return fetch(url)
    .then((r) => {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const mp3 = (r.headers.get('content-type') || '').startsWith(MP3);
      // do cache (tamanho conhecido) ou voz local (WAV): o arquivo inteiro
      return aoVivo && mp3 && r.body && !r.headers.get('content-length') ? new Fluxo(r) : r.blob();
    })
    .catch((err) => { _avisar('erro', String(err && err.message || err)); return null; });
}

/** Alimenta um MediaSource com os pedaços do fluxo, na ordem. */
function _fonteAoVivo(fluxo) {
  const ms = new MediaSource();
  ms.addEventListener('sourceopen', () => {
    const sb = ms.addSourceBuffer(MP3);
    let i = 0;
    const seguir = () => {
      if (ms.readyState !== 'open' || sb.updating) return;
      try {
        if (i < fluxo.pedacos.length) sb.appendBuffer(fluxo.pedacos[i++]);
        else if (fluxo.estado === 'completo') ms.endOfStream();
        else if (fluxo.estado === 'caiu') ms.endOfStream('network');
      } catch { try { ms.endOfStream('decode'); } catch { /* já fechou */ } }
    };
    sb.addEventListener('updateend', seguir);
    fluxo.aoMudar = seguir;
    seguir();
  }, { once: true });
  return ms;
}

/** Toca um Blob ou Fluxo; resolve 'ok' | 'bloqueado' | 'erro' | 'cancelado'. */
function _tocarSom(som, ger) {
  if (som instanceof Fluxo) {
    if (som.estado === 'caiu') return Promise.resolve('erro');
    som = som.estado === 'completo' ? new Blob(som.pedacos, { type: MP3 }) : _fonteAoVivo(som);
  }
  return new Promise((resolve) => {
    const src = URL.createObjectURL(som);
    let feito = false;
    const fim = (r) => {
      if (feito) return;
      feito = true;
      elemento.removeEventListener('ended', aoTerminar);
      elemento.removeEventListener('error', aoFalhar);
      clearInterval(vigia);
      URL.revokeObjectURL(src);
      resolve(r);
    };
    const aoTerminar = () => fim('ok');
    const aoFalhar = () => fim('erro');
    // calar() no meio: pause() não dispara 'ended'.
    const vigia = setInterval(() => { if (ger !== _geracao) fim('cancelado'); }, 100);
    elemento.addEventListener('ended', aoTerminar);
    elemento.addEventListener('error', aoFalhar);
    elemento.src = src;
    elemento.play().then(() => { tocando = true; }).catch((err) => {
      if (ger !== _geracao) return fim('cancelado');
      fim(err && err.name === 'NotAllowedError' ? 'bloqueado' : 'erro');
    });
  });
}

function _adiantar() {
  for (const item of _fila.slice(0, ADIANTAR)) item.som ??= _sintetizar(item.texto);
}

/** Tira ESTE item. Depois de calar() a fila já é da resposta nova: shift() comeria a 1ª frase dela. */
function _tirar(item) {
  if (_fila[0] === item) _fila.shift();
}

async function _rodarFila() {
  if (_rodando) return;
  _rodando = true;
  try {
    while (_fila.length) {
      _adiantar();
      const item = _fila[0];
      const som = await item.som;
      if (item.ger !== _geracao) { _tirar(item); item.resolver(false); continue; }
      if (!som) { _tirar(item); item.resolver(false); continue; }
      await _ligarAnalise();
      _avisar('tocando', item.texto.slice(0, 300));
      let r = await _tocarSom(som, item.ger);
      if (r === 'erro' && som instanceof Fluxo) {
        // Caiu no meio: pede a frase de novo, inteira (o servidor usa a voz local).
        const inteiro = await _sintetizar(item.texto, false);
        if (inteiro) r = await _tocarSom(inteiro, item.ger);
      }
      _avisar('fim', r);
      tocando = false;
      _fimEm = Date.now();
      if (r === 'bloqueado') {
        // Fica guardado; o próximo clique/tecla toca de novo a partir daqui.
        _bloqueado = item.ger;
        _avisar('bloqueado', 'clique na página para ativar a voz');
        return;
      }
      if (r === 'erro') _avisar('erro', 'falha ao tocar o áudio');
      _tirar(item);
      item.resolver(r === 'ok');
    }
  } finally {
    _rodando = false;
  }
}

/** Soma uma frase à fila. A síntese começa já, em paralelo com o que toca. */
export function enfileirar(texto) {
  if (!texto || !texto.trim()) return Promise.resolve(false);
  if (window._outraJanelaFala) return Promise.resolve(false);   // ver 'voz' no app.js
  _garantir();
  _avisar('pedido', texto.slice(0, 40));
  return new Promise((resolver) => {
    _fila.push({ texto, som: null, ger: _geracao, resolver });
    _adiantar();
    if (_bloqueado === null) _rodarFila();
  });
}

/** Interrompe o que estiver tocando e fala só este texto. */
export function falar(texto) {
  calar();
  return enfileirar(texto);
}

/** O que ainda não foi falado, a partir da frase que está tocando. */
export function restante() {
  return _fila.filter((i) => i.ger === _geracao).map((i) => i.texto);
}

/** Para tudo e esvazia a fila. */
export function calar() {
  _geracao++;
  for (const item of _fila) item.resolver(false);
  _fila = [];
  _bloqueado = null;
  if (elemento && !elemento.paused) {
    elemento.pause();
    _fimEm = Date.now();
  }
  tocando = false;
}

export function estaFalando() {
  return tocando || _fila.length > 0 || Date.now() < _fimEm + MARGEM_ECO_MS;
}

/**
 * Nível atual da voz, 0..1. Usa os primeiros 40% dos bins: a voz vive nos
 * graves e médios, e o resto do espectro diluiria o sinal com silêncio.
 */
export function nivelTTS() {
  if (!tocando || !analisador || !fonteLigada) {
    nivel += (0 - nivel) * 0.12;
    return nivel;
  }
  analisador.getByteFrequencyData(bins);
  const uteis = Math.floor(bins.length * 0.4);
  let soma = 0;
  for (let i = 0; i < uteis; i++) soma += bins[i];
  const bruto = (soma / uteis) / 255;
  nivel += (Math.min(bruto * 1.9, 1) - nivel) * 0.30;
  return nivel;
}

/**
 * O próprio analisador (depois do efeito "voz de IA"), só enquanto toca:
 * o rosto 3D lê graves/médios/agudos para a forma da boca. Somente leitura.
 */
export function analisadorTTS() {
  return tocando && analisador && fonteLigada ? analisador : null;
}

/** Espectro cru, para quem quiser desenhar banda a banda. */
export function espectroTTS() {
  if (!tocando || !analisador || !fonteLigada) return null;
  analisador.getByteFrequencyData(bins);
  return bins;
}

// Primeiro gesto: destrava o contexto de áudio e retoma fala barrada.
function _aoGesto() {
  _garantir();
  if (ctx && ctx.state === 'suspended') ctx.resume().catch(() => {});
  if (_bloqueado !== null && _bloqueado === _geracao) {
    _bloqueado = null;
    _rodarFila();
  }
}
['pointerdown', 'keydown', 'touchstart'].forEach((ev) =>
  document.addEventListener(ev, _aoGesto, { capture: true, passive: true }));

// Exposto também em window: o app.js é script clássico, não módulo.
window.JarvisTTS = { falar, enfileirar, calar, restante, nivelTTS, espectroTTS, analisadorTTS, estaFalando, diag };
