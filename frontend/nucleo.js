/*
 * Nucleo vivo da Sexta-Feira (visual novo, ui-nova.js).
 *
 * WebGL (padrao):
 *   - shader de plasma: esfera de energia com ruido fractal, filamentos,
 *     brilho de borda (Fresnel) e halo, reagindo ao estado e a voz;
 *   - shader de particulas (~6 mil, brilho aditivo): a esfera vira um rosto
 *     holografico 3D quando a Sexta-Feira fala; boca, olhos e sobrancelhas sao
 *     animados na GPU.
 * Canvas 2D por cima: aneis orbitais, moldura do HUD e brilho dos olhos.
 * Sem WebGL: tudo em Canvas 2D (mesmo comportamento, menos particulas).
 *
 * A janela da Sexta-Feira roda na GPU integrada; a NVIDIA fica com o modelo de IA.
 *
 *   repouso  -> energia fluindo devagar, aneis lentos
 *   ouvindo  -> verde; aneis e energia seguem o volume do microfone
 *   pensando -> orbitas aceleram, filamentos dourados
 *   falando  -> rosto 3D; boca e mandibula seguem a voz real do TTS, olhos
 *               piscam e seguem o cursor. Volta a esfera ~1,6 s depois.
 *
 * Estado lido do app.js como no orb3d.js (JarvisTTS, _elTimer, isRecording,
 * getMic). Substitui o desenho do orb antigo (drawOrb/drawRings/drawFx).
 *
 * window.JarvisNucleo.forcar('falando'|'ouvindo'|'pensando'|'repouso'|null)
 * window.JarvisNucleo.ceder(true|false): o rosto 3D (rosto3d.js) assume o
 *   desenho; o nucleo segue lendo estado, voz e legenda, mas nao desenha.
 * localStorage nv_gl = 'off' (forca 2D) | 'force' (WebGL mesmo por software)
 */
(function () {
  'use strict';
  if (!document.documentElement.classList.contains('ui-nova')) return;

  const MOV_REDUZIDO = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const SEGURA_ROSTO_MS = 1600;
  const pref = (() => { try { return localStorage.getItem('nv_gl') || ''; } catch (_) { return ''; } })();

  // ── camadas ────────────────────────────────────────────────────────────────
  const cena = document.getElementById('scene') || document.body;
  const cvGL = document.createElement('canvas');
  cvGL.id = 'nv-nucleo-gl';
  cvGL.setAttribute('aria-hidden', 'true');
  const cv = document.createElement('canvas');
  cv.id = 'nv-nucleo';
  cv.setAttribute('aria-hidden', 'true');
  cena.append(cvGL, cv);
  const ctx = cv.getContext('2d');
  const legenda = document.createElement('div');
  legenda.id = 'nv-estado';
  legenda.setAttribute('aria-live', 'polite');
  cena.appendChild(legenda);

  let gl = null;
  if (pref !== 'off') {
    try {
      gl = cvGL.getContext('webgl', {
        alpha: true, premultipliedAlpha: true, antialias: false, depth: false,
        failIfMajorPerformanceCaveat: pref !== 'force', powerPreference: 'low-power',
      });
    } catch (_) { gl = null; }
  }
  if (!gl) cvGL.remove();

  let W = 0, H = 0, DPR = 1, GDPR = 1, cx = 0, cy = 0, S = 1;
  function medir() {
    DPR = Math.min(1.5, window.devicePixelRatio || 1);
    GDPR = Math.min(1.25, window.devicePixelRatio || 1);
    W = window.innerWidth; H = window.innerHeight;
    cv.width = Math.round(W * DPR); cv.height = Math.round(H * DPR);
    cv.style.width = W + 'px'; cv.style.height = H + 'px';
    if (gl) {
      cvGL.width = Math.round(W * GDPR); cvGL.height = Math.round(H * GDPR);
      cvGL.style.width = W + 'px'; cvGL.style.height = H + 'px';
    }
    cx = W / 2; cy = H * 0.47;
    // celular (retrato): pela largura; na formula do desktop o rosto ficava
    // com ~100 px no meio de uma tela vazia
    S = W < 700 ? Math.min(W * 0.27, H * 0.14) : Math.min(W * 0.42, H * 0.8) * 0.3;
    legenda.style.top = Math.round(cy + S * 1.5) + 'px';
  }
  medir();
  window.addEventListener('resize', medir);

  // ── modelo do rosto (unidades: altura ~2, frente = z positivo) ─────────────
  const T = { SUP: 0, CONT: 1, OLHO: 2, IRIS: 3, SOBR: 4, NARIZ: 5, LAB_S: 6, LAB_I: 7, BOCA: 8 };
  const OLHO_Y = 0.15, OLHO_X = 0.30, BOCA_Y = -0.52;

  function bordaX(y) {
    if (y > 1.04 || y < -1.0) return 0;
    if (y >= -0.25) return 0.74 * Math.sqrt(Math.max(0, 1 - ((y + 0.25) / 1.29) ** 2));
    const k = (-0.25 - y) / 0.75;
    return 0.74 * (1 - 0.72 * Math.pow(k, 1.7));
  }
  function rostoZ(x, y) {
    let z = 0.8 * Math.sqrt(Math.max(0, 1 - (x / 0.8) ** 2 - (y / 1.12) ** 2));
    z += 0.16 * Math.exp(-((x / 0.075) ** 2)) * Math.exp(-(((y + 0.08) / 0.2) ** 2));   // dorso do nariz
    z += 0.12 * Math.exp(-((x / 0.07) ** 2) - ((y + 0.27) / 0.07) ** 2);                 // ponta do nariz
    for (const s of [-1, 1]) z -= 0.07 * Math.exp(-(((x - s * OLHO_X) / 0.12) ** 2) - ((y - OLHO_Y) / 0.07) ** 2);
    z += 0.04 * Math.exp(-(((Math.abs(x) - 0.36) / 0.12) ** 2) - ((y + 0.12) / 0.12) ** 2); // macas
    z += 0.05 * Math.exp(-((x / 0.2) ** 2) - ((y - BOCA_Y) / 0.06) ** 2);                // labios
    z += 0.06 * Math.exp(-((x / 0.14) ** 2) - ((y + 0.88) / 0.08) ** 2);                 // queixo
    return z;
  }
  // luz de cima/esquerda pela normal da superficie + contraluz nas bordas
  const LUZ = (() => { const v = [-0.45, 0.55, 0.7], n = Math.hypot(...v); return v.map(c => c / n); })();
  function luz(x, y) {
    const e = 0.01, zx = (rostoZ(x + e, y) - rostoZ(x - e, y)) / (2 * e), zy = (rostoZ(x, y + e) - rostoZ(x, y - e)) / (2 * e);
    const n = Math.hypot(zx, zy, 1), d = (-zx * LUZ[0] - zy * LUZ[1] + LUZ[2]) / n;
    const borda = Math.min(1, Math.hypot(zx, zy) / 3);
    return 0.28 + 0.72 * Math.max(0, d) + 0.5 * borda * borda;
  }

  /** Pontos do rosto. denso: mais linhas de varredura e tracos mais cheios. */
  function gerarRosto(denso) {
    const pts = [];
    const add = (x, y, tipo, olho) =>
      pts.push({ x, y, z: rostoZ(x, y) + (tipo === T.SUP ? 0 : 0.012), tipo, olho: olho || 0, luz: luz(x, y) });
    const f = denso ? 2 : 1;
    const LINHAS = denso ? 86 : 50, PASSO = denso ? 0.016 : 0.03;
    for (let r = 0; r < LINHAS; r++) {
      const y = 1.0 - r * (2.0 / (LINHAS - 1));
      const meia = bordaX(y);
      const n = Math.max(2, Math.round((meia * 2) / PASSO));
      for (let j = 0; j <= n; j++) {
        const x = -meia + j * ((2 * meia) / n);
        const noOlho = [-1, 1].some(s => ((x - s * OLHO_X) / 0.16) ** 2 + ((y - OLHO_Y) / 0.08) ** 2 < 1);
        const naBoca = (x / 0.26) ** 2 + ((y - BOCA_Y) / 0.07) ** 2 < 1;
        if (!noOlho && !naBoca) add(x, y, T.SUP);
      }
    }
    for (let i = 0; i <= 64 * f; i++) {
      const y = 1.04 - i * (2.04 / (64 * f)), m = bordaX(y);
      add(-m, y, T.CONT); if (m > 0.01) add(m, y, T.CONT);
    }
    for (const s of [-1, 1]) {
      const ox = s * OLHO_X;
      for (let i = 0; i < 44 * f; i++) {
        const a = (i / (44 * f)) * Math.PI * 2, sa = Math.sin(a);
        add(ox + 0.135 * Math.cos(a), OLHO_Y + (sa > 0 ? 0.055 : 0.042) * sa, T.OLHO, s);
      }
      for (let k = 0; k < (denso ? 3 : 1); k++) {
        const rr = 0.042 - k * 0.013;
        for (let i = 0; i < 20 * f - k * 8; i++) {
          const a = (i / (20 * f - k * 8)) * Math.PI * 2;
          add(ox + rr * Math.cos(a), OLHO_Y + rr * Math.sin(a), T.IRIS, s);
        }
      }
      for (let i = 0; i < 22 * f; i++) {
        const u = i / (22 * f - 1);
        add(s * (0.15 + 0.3 * u), 0.31 + 0.045 * Math.sin(Math.PI * (u * 0.85 + 0.1)) - 0.02 * u, T.SOBR, s);
      }
    }
    for (let i = 0; i < 14 * f; i++) add(0, 0.1 - i * (0.34 / (14 * f - 1)), T.NARIZ);
    for (const s of [-1, 1]) for (let i = 0; i < 10 * f; i++) {
      const a = Math.PI * (1 + i / (10 * f - 1));
      add(s * 0.06 + 0.035 * Math.cos(a) * s, -0.3 + 0.025 * Math.sin(a), T.NARIZ);
    }
    for (let i = 0; i < 34 * f; i++) {
      const u = -1 + (2 * i) / (34 * f - 1);
      add(0.22 * u, BOCA_Y + 0.02 + 0.018 * Math.cos(u * Math.PI / 2) - 0.012 * Math.exp(-((u / 0.15) ** 2)), T.LAB_S);
      add(0.2 * u, BOCA_Y - 0.03 - 0.03 * (1 - u * u), T.LAB_I);
    }
    for (let i = 0; i < 26 * f; i++) add(0.21 * (-1 + (2 * i) / (26 * f - 1)), BOCA_Y - 0.005, T.BOCA);
    // cada particula sai da mesma faixa de altura da esfera em que chega no
    // rosto: a transformacao parece a esfera se moldando
    pts.sort((a, b) => b.y - a.y || a.x - b.x);
    return pts;
  }

  const pts = gerarRosto(!!gl);
  const N = pts.length;
  const ouro = Math.PI * (3 - Math.sqrt(5));
  const esf = new Float32Array(N * 3), semente = new Float32Array(N), atraso = new Float32Array(N);
  for (let i = 0; i < N; i++) {
    const y = 1 - (i / (N - 1)) * 2, r = Math.sqrt(1 - y * y), th = ouro * i;
    const casca = i % 9 === 0 ? 0.45 + Math.random() * 0.45 : 1;
    esf[i * 3] = Math.cos(th) * r * casca; esf[i * 3 + 1] = y * casca; esf[i * 3 + 2] = Math.sin(th) * r * casca;
    semente[i] = Math.random(); atraso[i] = Math.random();
  }

  // ── estado do app.js ───────────────────────────────────────────────────────
  /* global _elTimer, isRecording, getMic */
  let forcado = null;
  function estadoAtual() {
    if (forcado) return forcado;
    const tts = window.JarvisTTS;
    if (tts && tts.estaFalando && tts.estaFalando()) return 'falando';
    try { if (_elTimer !== null && _elTimer !== undefined) return 'pensando'; } catch (_) { /* sem app.js */ }
    try { if (isRecording) return 'ouvindo'; } catch (_) { /* sem app.js */ }
    return 'repouso';
  }
  function amplitude(est, t) {
    if (est === 'falando') {
      if (forcado) return 0.35 + 0.35 * Math.abs(Math.sin(t * 9)) * Math.abs(Math.sin(t * 3.7));
      const tts = window.JarvisTTS;
      return tts && tts.nivelTTS ? Math.min(1, tts.nivelTTS() * 2.2) : 0;
    }
    if (est === 'ouvindo') { try { return Math.min(1, getMic() || 0); } catch (_) { return 0; } }
    return 0;
  }

  const TEXTO = { ouvindo: 'Ouvindo', pensando: 'Pensando', falando: 'Falando' };
  let legendaAtual = '';
  function atualizarLegenda(est) {
    if (est === legendaAtual) return;
    legendaAtual = est;
    legenda.className = 'nv-' + est;
    legenda.innerHTML = TEXTO[est] ? `<i></i>${TEXTO[est]}` : '';
  }

  // ── cursor (o rosto olha para ele) ─────────────────────────────────────────
  let mx = 0, my = 0;
  window.addEventListener('mousemove', (e) => {
    mx = Math.max(-1, Math.min(1, (e.clientX - cx) / (W / 2)));
    my = Math.max(-1, Math.min(1, (e.clientY - cy) / (H / 2)));
  }, { passive: true });

  // ── estado da animacao ─────────────────────────────────────────────────────
  const A = {
    t: 0, morf: 0, amp: 0, rot: 0, velRot: 0.12, yaw: 0, pitch: 0, pisca: 0,
    pensar: 0, ouvir: 0, abre: 0, scan: 0, est: 'repouso',
  };
  let antes = performance.now(), ultimaFala = -1e9, piscaEm = 2.5, piscaIni = -1;

  function passo(agora) {
    const dt = Math.min(0.05, (agora - antes) / 1000); antes = agora;
    A.t += MOV_REDUZIDO ? dt * 0.35 : dt;
    const est = A.est = estadoAtual();
    atualizarLegenda(est);
    A.amp += (amplitude(est, A.t) - A.amp) * Math.min(1, dt * 14);
    if (est === 'falando') ultimaFala = agora;
    const alvoMorf = agora - ultimaFala < SEGURA_ROSTO_MS ? 1 : 0;
    A.morf += (alvoMorf - A.morf) * Math.min(1, dt * (alvoMorf ? 2.4 : 1.6));
    const alvoVel = est === 'pensando' ? 1.1 : est === 'ouvindo' ? 0.35 : 0.12;
    A.velRot += (alvoVel - A.velRot) * Math.min(1, dt * 2);
    A.rot += A.velRot * dt;
    A.pensar += ((est === 'pensando' ? 1 : 0) - A.pensar) * Math.min(1, dt * 3);
    A.ouvir += ((est === 'ouvindo' ? 1 : 0) - A.ouvir) * Math.min(1, dt * 3);
    A.yaw += ((mx * 0.55 + Math.sin(A.t * 0.45) * 0.12) - A.yaw) * Math.min(1, dt * 3);
    A.pitch += ((my * 0.22 + Math.sin(A.t * 0.33) * 0.05 + A.amp * 0.06) - A.pitch) * Math.min(1, dt * 3);
    A.abre = A.morf > 0.01 ? Math.min(0.14, A.amp * 0.16) : 0;
    A.scan = 1.15 - ((A.t * 0.55) % 2.6);
    if (A.t > piscaEm && piscaIni < 0) piscaIni = A.t;
    A.pisca = 0;
    if (piscaIni >= 0) {
      const p = (A.t - piscaIni) / 0.17;
      if (p >= 1) { piscaIni = -1; piscaEm = A.t + 2.2 + Math.random() * 4; } else A.pisca = Math.sin(Math.PI * p);
    }
  }

  // ══ WebGL ══════════════════════════════════════════════════════════════════
  const VS_PLASMA = `
attribute vec2 aP;
uniform vec2 uCg; uniform float uHalf; uniform vec2 uResG;
void main(){
  vec2 px = uCg + aP * uHalf;
  gl_Position = vec4(px / uResG * 2.0 - 1.0, 0.0, 1.0);
}`;
  const FS_PLASMA = `
precision highp float;
uniform vec2 uCg; uniform float uR, uT, uAmp, uFace, uPensar, uOuvir;
float h(vec3 p){ p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float n3(vec3 x){
  vec3 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(h(i), h(i + vec3(1,0,0)), f.x), mix(h(i + vec3(0,1,0)), h(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(h(i + vec3(0,0,1)), h(i + vec3(1,0,1)), f.x), mix(h(i + vec3(0,1,1)), h(i + vec3(1,1,1)), f.x), f.y), f.z);
}
float fbm(vec3 p){ float a = 0.5, s = 0.0; for (int i = 0; i < 5; i++){ s += a * n3(p); p = p * 2.03 + vec3(1.7, 9.2, 3.1); a *= 0.5; } return s; }
mat3 rotY(float a){ float c = cos(a), s = sin(a); return mat3(c,0.,-s, 0.,1.,0., s,0.,c); }
mat3 rotX(float a){ float c = cos(a), s = sin(a); return mat3(1.,0.,0., 0.,c,s, 0.,-s,c); }
void main(){
  vec2 p = (gl_FragCoord.xy - uCg) / uR;
  float r = length(p);
  float R0 = 0.92 + uAmp * 0.08 + sin(uT * 1.4) * 0.01;
  vec3 cA = mix(vec3(0.0, 0.85, 1.0), vec3(0.25, 1.0, 0.7), uOuvir);
  vec3 cB = vec3(1.0, 0.7, 0.25);
  vec3 col = vec3(0.0);
  float halo = exp(-max(r - R0, 0.0) * 3.2) * (1.0 - smoothstep(R0, R0 * 2.3, r));
  col += cA * halo * (0.16 + uAmp * 0.3);
  float dentro = 0.0;
  if (r < R0 + 0.01) {
    vec2 q = p / R0;
    float z = sqrt(max(0.0, 1.0 - dot(q, q)));
    vec3 n = vec3(q, z);
    vec3 m = rotY(uT * (0.08 + uPensar * 0.5)) * rotX(0.35) * n;
    vec3 w = vec3(fbm(m * 1.4 + uT * 0.08), fbm(m * 1.4 + vec3(5.2) + uT * 0.07), fbm(m * 1.4 + vec3(1.3, 7.7, 2.1) - uT * 0.06));
    // filamentos de descarga: ruido "ridged" bem fino, nao manchas
    float n1 = fbm(m * 3.0 + w * 2.2 + vec3(0.0, uT * 0.3, uT * 0.12));
    float fil = pow(1.0 - abs(n1 * 2.0 - 1.0), 24.0 - uAmp * 10.0);
    float n2 = fbm(m * 6.0 - w * 2.6 - uT * 0.35);
    float fil2 = pow(1.0 - abs(n2 * 2.0 - 1.0), 34.0);
    float prof = 0.35 + 0.65 * z;
    float fres = pow(1.0 - z, 3.0);
    float aro = pow(1.0 - z, 10.0);
    float centro = exp(-dot(q, q) * 3.2);
    float brasa = exp(-dot(q, q) * 18.0);
    // ondas de energia saindo do centro
    float onda = pow(0.5 + 0.5 * sin(length(q) * 22.0 - uT * (2.2 + uAmp * 6.0)), 6.0) * (1.0 - length(q)) * 0.18;
    vec3 cor = mix(cA, cB, uPensar * smoothstep(0.4, 0.7, n2));
    vec3 c = vec3(0.0, 0.025, 0.06) * prof;
    c += cor * fil * (0.55 + uAmp * 1.4) * prof;
    c += mix(cor, vec3(1.0), 0.55) * fil2 * (0.28 + uAmp * 0.5) * prof;
    c += cA * fres * 0.75 + mix(cA, vec3(1.0), 0.5) * aro * 0.7;
    c += mix(cA, vec3(0.6, 0.9, 1.0), 0.5) * centro * (0.3 + uAmp * 0.8 + uPensar * 0.15);
    c += vec3(1.0) * brasa * (0.55 + uAmp * 0.9);
    c += cor * onda * (1.0 + uAmp * 2.0);
    dentro = 1.0 - smoothstep(R0 - 0.012, R0 + 0.006, r);
    col += c * dentro;
  }
  col *= 1.0 - uFace * 0.96;
  float a = clamp(max(max(col.r, max(col.g, col.b)), dentro * 0.6 * (1.0 - uFace * 0.7)), 0.0, 1.0);
  gl_FragColor = vec4(col, a);
}`;
  const VS_PART = `
attribute vec3 aS; attribute vec3 aF; attribute vec4 aI;
uniform vec2 uRes, uC, uGaze;
uniform float uS, uDpr, uT, uMorf, uAmp, uAbre, uPisca, uRot, uYaw, uPitch, uScan, uPensar, uOuvir;
varying vec3 vCol; varying float vA;
const float OLHO_Y = 0.15; const float BOCA_Y = -0.52;
void main(){
  float tipo = aI.x, s = aI.y, atr = aI.z, luz = aI.w;
  float resp = 1.0 + 0.025 * sin(uT * 1.4 + s * 6.28) + uAmp * 0.22 * sin(s * 40.0 + uT * 9.0) * (1.0 - uMorf);
  vec3 e = aS * resp;
  float cr = cos(uRot), sr = sin(uRot);
  vec3 e1 = vec3(e.x * cr + e.z * sr, e.y, -e.x * sr + e.z * cr);
  float ci = cos(0.32), si = sin(0.32);
  e = vec3(e1.x, e1.y * ci - e1.z * si, e1.y * si + e1.z * ci) * 0.95;

  vec3 f = aF;
  if (tipo > 5.5 && tipo < 6.5) f.y += uAbre * 0.3;
  else if (tipo > 6.5 && tipo < 7.5) f.y -= uAbre;
  else if (tipo > 7.5) f.y -= uAbre * 0.5;
  else if (f.y < BOCA_Y - 0.04) f.y -= uAbre * 0.85 * min(1.0, (BOCA_Y - 0.04 - f.y) / 0.3);
  if (tipo > 1.5 && tipo < 3.5) {
    f.y = OLHO_Y + (f.y - OLHO_Y) * (1.0 - uPisca * 0.92);
    if (tipo > 2.5) { f.x += uGaze.x * 0.035; f.y -= uGaze.y * 0.02; }
  }
  if (tipo > 3.5 && tipo < 4.5) f.y += uAbre * 0.18 + uAmp * 0.02;
  f.z -= 0.42;
  float cy0 = cos(uYaw), sy0 = sin(uYaw), cp = cos(uPitch), sp = sin(uPitch);
  vec3 f1 = vec3(f.x * cy0 + f.z * sy0, f.y, -f.x * sy0 + f.z * cy0);
  f = vec3(f1.x, f1.y * cp - f1.z * sp, f1.y * sp + f1.z * cp);

  float k = clamp(uMorf * 1.35 - atr * 0.35, 0.0, 1.0);
  k = k * k * (3.0 - 2.0 * k);
  float tr = sin(k * 3.14159);
  vec3 p = mix(e, f, k);
  p.x += tr * 0.22 * sin(s * 31.0 + uT * 2.0);
  p.y += tr * 0.22 * cos(s * 23.0 + uT * 2.0);
  p.z += tr * 0.30 * sin(s * 17.0);

  float D = 3.4;
  float esc = D / (D - p.z);
  vec2 sc = vec2(uC.x + p.x * uS * esc, uC.y - p.y * uS * esc);
  gl_Position = vec4(sc.x / uRes.x * 2.0 - 1.0, 1.0 - sc.y / uRes.y * 2.0, 0.0, 1.0);

  float prof = clamp((p.z + 1.0) / 2.0, 0.0, 1.0);
  vec3 ciano = vec3(0.0, 0.88, 1.0), gelo = vec3(0.78, 0.97, 1.0), ambar = vec3(1.0, 0.7, 0.25);
  vec3 verde = vec3(0.3, 1.0, 0.72), azul = vec3(0.2, 0.42, 1.0);
  vec3 cs = mix(ciano, verde, uOuvir);
  if (s < 0.1) cs = azul;
  if (s < 0.38) cs = mix(cs, ambar, uPensar);
  float aS_ = 0.05 + prof * 0.2 + uAmp * 0.3;
  float tS = 1.8 + prof * 1.5 + uAmp * 1.2;

  float dest = step(0.5, tipo);
  vec3 cf = mix(mix(azul, ciano, clamp(luz, 0.0, 1.0)), gelo, dest);
  float aF_ = mix(0.12 + 0.5 * luz, 0.95, dest);
  float tF = mix(2.1 + luz * 0.9, 3.4, dest);
  if (tipo > 2.5 && tipo < 3.5) { aF_ = 1.0; tF = 3.6; }
  if (tipo > 4.5 && tipo < 5.5) { aF_ = 0.3 * luz + 0.12; tF = 2.4; }
  if (tipo > 0.5 && tipo < 1.5) aF_ = 0.65;
  aF_ += 0.6 * exp(-pow((aF.y - uScan) / 0.045, 2.0));
  if (tipo > 5.5) aF_ += uAmp * 0.45;

  vA = mix(aS_, aF_, k) * (0.55 + prof * 0.6);
  vCol = mix(cs, cf, k);
  gl_PointSize = mix(tS, tF, k) * esc * (uS / 240.0) * uDpr * 1.7;
}`;
  const FS_PART = `
precision mediump float;
varying vec3 vCol; varying float vA;
void main(){
  vec2 d = gl_PointCoord - 0.5;
  float r2 = dot(d, d) * 4.0;
  float a = exp(-r2 * 4.5);
  float nucleo = exp(-r2 * 26.0);
  vec3 c = (vCol * a + vec3(1.0) * nucleo * 0.55) * vA;
  gl_FragColor = vec4(c, a * vA);
}`;

  let G = null;
  function compilar(vs, fs) {
    const sh = (tipo, src) => {
      const o = gl.createShader(tipo); gl.shaderSource(o, src); gl.compileShader(o);
      if (!gl.getShaderParameter(o, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(o));
      return o;
    };
    const pr = gl.createProgram();
    gl.attachShader(pr, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(pr));
    const u = {}, n = gl.getProgramParameter(pr, gl.ACTIVE_UNIFORMS);
    for (let i = 0; i < n; i++) { const nm = gl.getActiveUniform(pr, i).name; u[nm] = gl.getUniformLocation(pr, nm); }
    return { pr, u };
  }
  function prepararGL() {
    const plasma = compilar(VS_PLASMA, FS_PLASMA);
    const part = compilar(VS_PART, FS_PART);
    const quad = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, quad);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const dados = new Float32Array(N * 10);   // aS(3) aF(3) aI(4)
    for (let i = 0; i < N; i++) {
      const p = pts[i], o = i * 10;
      dados[o] = esf[i * 3]; dados[o + 1] = esf[i * 3 + 1]; dados[o + 2] = esf[i * 3 + 2];
      dados[o + 3] = p.x; dados[o + 4] = p.y; dados[o + 5] = p.z;
      dados[o + 6] = p.tipo; dados[o + 7] = semente[i]; dados[o + 8] = atraso[i]; dados[o + 9] = p.luz;
    }
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, dados, gl.STATIC_DRAW);
    G = {
      plasma, part, quad, buf,
      aP: gl.getAttribLocation(plasma.pr, 'aP'),
      aS: gl.getAttribLocation(part.pr, 'aS'), aF: gl.getAttribLocation(part.pr, 'aF'), aI: gl.getAttribLocation(part.pr, 'aI'),
    };
  }
  if (gl) {
    try { prepararGL(); } catch (e) {
      console.info('[nucleo] WebGL indisponivel, usando 2D:', e && e.message);
      gl = null; cvGL.remove();
    }
  }
  cvGL.addEventListener('webglcontextlost', (e) => { e.preventDefault(); gl = null; cvGL.remove(); });

  function desenharGL() {
    const est = A.est;
    gl.viewport(0, 0, cvGL.width, cvGL.height);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);

    // plasma (esfera de energia + halo)
    const P = G.plasma;
    gl.useProgram(P.pr);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.bindBuffer(gl.ARRAY_BUFFER, G.quad);
    gl.enableVertexAttribArray(G.aP);
    gl.vertexAttribPointer(G.aP, 2, gl.FLOAT, false, 0, 0);
    const ucg = [cx * GDPR, (H - cy) * GDPR];
    gl.uniform2fv(P.u.uCg, ucg);
    gl.uniform1f(P.u.uHalf, S * GDPR * 2.3);
    gl.uniform2f(P.u.uResG, cvGL.width, cvGL.height);
    gl.uniform1f(P.u.uR, S * GDPR);
    gl.uniform1f(P.u.uT, A.t);
    gl.uniform1f(P.u.uAmp, A.amp);
    gl.uniform1f(P.u.uFace, A.morf);
    gl.uniform1f(P.u.uPensar, A.pensar);
    gl.uniform1f(P.u.uOuvir, A.ouvir);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.disableVertexAttribArray(G.aP);

    // particulas
    const Q = G.part;
    gl.useProgram(Q.pr);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.bindBuffer(gl.ARRAY_BUFFER, G.buf);
    const st = 40;
    gl.enableVertexAttribArray(G.aS); gl.vertexAttribPointer(G.aS, 3, gl.FLOAT, false, st, 0);
    gl.enableVertexAttribArray(G.aF); gl.vertexAttribPointer(G.aF, 3, gl.FLOAT, false, st, 12);
    gl.enableVertexAttribArray(G.aI); gl.vertexAttribPointer(G.aI, 4, gl.FLOAT, false, st, 24);
    gl.uniform2f(Q.u.uRes, W, H);
    gl.uniform2f(Q.u.uC, cx, cy);
    gl.uniform2f(Q.u.uGaze, mx, my);
    gl.uniform1f(Q.u.uS, S);
    gl.uniform1f(Q.u.uDpr, GDPR);
    gl.uniform1f(Q.u.uT, A.t);
    gl.uniform1f(Q.u.uMorf, A.morf);
    gl.uniform1f(Q.u.uAmp, A.amp);
    gl.uniform1f(Q.u.uAbre, A.abre);
    gl.uniform1f(Q.u.uPisca, A.pisca);
    gl.uniform1f(Q.u.uRot, A.rot);
    gl.uniform1f(Q.u.uYaw, A.yaw);
    gl.uniform1f(Q.u.uPitch, A.pitch);
    gl.uniform1f(Q.u.uScan, A.scan);
    gl.uniform1f(Q.u.uPensar, A.pensar);
    gl.uniform1f(Q.u.uOuvir, A.ouvir);
    gl.drawArrays(gl.POINTS, 0, N);
    gl.disableVertexAttribArray(G.aS); gl.disableVertexAttribArray(G.aF); gl.disableVertexAttribArray(G.aI);
    void est;
  }

  // ══ Canvas 2D (camada de HUD e reserva sem WebGL) ═══════════════════════════
  function sprite(r, g, b) {
    const c = document.createElement('canvas');
    c.width = c.height = 32;
    const x = c.getContext('2d');
    const gr = x.createRadialGradient(16, 16, 0, 16, 16, 16);
    gr.addColorStop(0, 'rgba(255,255,255,1)');
    gr.addColorStop(0.18, `rgba(${r},${g},${b},0.95)`);
    gr.addColorStop(0.45, `rgba(${r},${g},${b},0.28)`);
    gr.addColorStop(1, `rgba(${r},${g},${b},0)`);
    x.fillStyle = gr; x.fillRect(0, 0, 32, 32);
    return c;
  }
  const SPR = {
    ciano: sprite(0, 229, 255), gelo: sprite(175, 245, 255), ambar: sprite(255, 190, 70),
    verde: sprite(80, 255, 190), azul: sprite(40, 120, 255),
  };
  const D = 3.4;

  function particulas2D() {
    const { t, morf, amp, rot, yaw, pitch, pisca, abre, scan, est } = A;
    const core = 1 - morf;
    const corEst = est === 'ouvindo' ? SPR.verde : SPR.ciano;
    const raioG = S * (0.95 + amp * 0.25 + Math.sin(t * 1.6) * 0.03);
    const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, raioG * 1.25);
    const ag = 0.16 * core + 0.06 * morf + amp * 0.08;
    g.addColorStop(0, `rgba(40,140,255,${ag * 1.4})`);
    g.addColorStop(0.45, `rgba(0,200,255,${ag * 0.6})`);
    g.addColorStop(1, 'rgba(0,229,255,0)');
    ctx.globalAlpha = 1; ctx.fillStyle = g;
    ctx.beginPath(); ctx.arc(cx, cy, raioG * 1.25, 0, Math.PI * 2); ctx.fill();
    const cr = Math.cos(rot), sr = Math.sin(rot), cy0 = Math.cos(yaw), sy0 = Math.sin(yaw);
    const cp = Math.cos(pitch), sp = Math.sin(pitch), ci = Math.cos(0.32), si = Math.sin(0.32);
    for (let i = 0; i < N; i++) {
      const s = semente[i];
      const resp = 1 + 0.025 * Math.sin(t * 1.4 + s * 6.28) + amp * 0.22 * Math.sin(s * 40 + t * 9) * core;
      let ex = esf[i * 3] * resp, ey = esf[i * 3 + 1] * resp, ez = esf[i * 3 + 2] * resp;
      let x1 = ex * cr + ez * sr, z1 = -ex * sr + ez * cr;
      const y1 = ey * ci - z1 * si; z1 = ey * si + z1 * ci;
      ex = x1 * 0.95; ey = y1 * 0.95; ez = z1 * 0.95;
      let fx = 0, fy = 0, fz = 0, tipo = T.SUP;
      const p = pts[i];
      if (morf > 0.002) {
        tipo = p.tipo; fx = p.x; fy = p.y; fz = p.z;
        if (tipo === T.LAB_S) fy += abre * 0.3;
        else if (tipo === T.LAB_I) fy -= abre;
        else if (tipo === T.BOCA) fy -= abre * 0.5;
        else if (fy < BOCA_Y - 0.04) fy -= abre * 0.85 * Math.min(1, (BOCA_Y - 0.04 - fy) / 0.3);
        if (tipo === T.OLHO || tipo === T.IRIS) {
          fy = OLHO_Y + (fy - OLHO_Y) * (1 - pisca * 0.92);
          if (tipo === T.IRIS) { fx += mx * 0.035; fy -= my * 0.02; }
        }
        if (tipo === T.SOBR) fy += abre * 0.18 + amp * 0.02;
        fz -= 0.42;
        const xr = fx * cy0 + fz * sy0; let zr = -fx * sy0 + fz * cy0;
        const yr = fy * cp - zr * sp; zr = fy * sp + zr * cp;
        fx = xr; fy = yr; fz = zr;
      }
      let k = Math.max(0, Math.min(1, morf * 1.35 - atraso[i] * 0.35));
      k = k * k * (3 - 2 * k);
      const x = ex + (fx - ex) * k, y = ey + (fy - ey) * k, z = ez + (fz - ez) * k;
      const esc = D / (D - z);
      const px = cx + x * S * esc, py = cy - y * S * esc;
      const prof = Math.max(0, Math.min(1, (z + 1) / 2));
      let a, tam, spr = corEst;
      if (k > 0.5) {
        const destaque = tipo === T.SUP ? 0 : 1;
        a = destaque ? 0.85 : 0.34 * p.luz;
        tam = destaque ? 5.2 : 3.2 + p.luz * 1.2;
        spr = destaque ? SPR.gelo : (s < 0.12 ? SPR.azul : SPR.ciano);
        if (tipo === T.IRIS) { a = 1; tam = 6; }
        if (tipo === T.NARIZ) { a = 0.32 * p.luz + 0.1; tam = 3.6; }
        if (tipo === T.CONT) a = 0.6;
        a += 0.55 * Math.exp(-(((p.y - scan) / 0.05) ** 2));
        if (tipo === T.LAB_S || tipo === T.LAB_I || tipo === T.BOCA) a += amp * 0.4;
      } else {
        a = 0.22 + prof * 0.5 + amp * 0.3;
        tam = 3 + prof * 2.6 + amp * 1.6;
        if (est === 'pensando' && s < 0.38) spr = SPR.ambar;
        else if (s < 0.1) spr = SPR.azul;
      }
      a *= 0.55 + prof * 0.6;
      tam *= esc * (S / 240);
      if (a < 0.02) continue;
      ctx.globalAlpha = Math.min(1, a);
      ctx.drawImage(spr, px - tam / 2, py - tam / 2, tam, tam);
    }
  }

  function aneis(core) {
    const { est, amp, t, pensar } = A;
    const corA = est === 'pensando' ? '255,190,70' : est === 'ouvindo' ? '80,255,190' : '0,229,255';
    const conf = [
      { rx: 1.42, ry: 0.3, inc: -0.28, vel: 0.35, tr: [14, 22] },
      { rx: 1.28, ry: 0.52, inc: 0.62, vel: -0.22, tr: [4, 18] },
      { rx: 1.55, ry: 0.16, inc: 0.12, vel: 0.5, tr: [30, 40] },
    ];
    ctx.lineCap = 'round';
    conf.forEach((c, i) => {
      const pulso = 1 + amp * 0.18 + Math.sin(t * 1.2 + i) * 0.01;
      const rx = S * c.rx * pulso, ry = S * c.ry * pulso;
      ctx.globalAlpha = core * (0.1 + amp * 0.25);
      ctx.strokeStyle = `rgba(${corA},1)`; ctx.lineWidth = 1;
      ctx.setLineDash([]);
      ctx.beginPath(); ctx.ellipse(cx, cy, rx, ry, c.inc, 0, Math.PI * 2); ctx.stroke();
      ctx.globalAlpha = core * (0.5 + amp * 0.4);
      ctx.lineWidth = 2;
      ctx.setLineDash(c.tr);
      ctx.lineDashOffset = -t * 60 * c.vel * (1 + pensar * 4);
      ctx.beginPath(); ctx.ellipse(cx, cy, rx, ry, c.inc, 0, Math.PI * 0.6 + pensar * Math.PI); ctx.stroke();
    });
    ctx.setLineDash([]);
  }

  // anel com marcas girando em volta do nucleo/rosto (HUD)
  function moldura(m) {
    const { t, amp } = A;
    const r = S * 1.36;
    ctx.strokeStyle = 'rgba(0,229,255,1)';
    ctx.globalAlpha = 0.1 + 0.06 * m; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke();
    ctx.globalAlpha = 0.25 + 0.3 * m; ctx.lineWidth = 2;
    for (let i = 0; i < 3; i++) {
      const a0 = t * 0.35 + i * (Math.PI * 2 / 3);
      ctx.beginPath(); ctx.arc(cx, cy, r, a0, a0 + 0.55 + amp * 0.4); ctx.stroke();
    }
    ctx.globalAlpha = 0.14 + 0.18 * m; ctx.lineWidth = 1;
    for (let i = 0; i < 90; i++) {
      const a = -t * 0.12 + (i / 90) * Math.PI * 2, l = i % 15 === 0 ? 12 : i % 5 === 0 ? 7 : 3;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * (r + 8), cy + Math.sin(a) * (r + 8));
      ctx.lineTo(cx + Math.cos(a) * (r + 8 + l), cy + Math.sin(a) * (r + 8 + l));
      ctx.stroke();
    }
    // arco externo fino que gira ao contrario
    ctx.globalAlpha = 0.18 + 0.2 * m; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, r + 30, -t * 0.2, -t * 0.2 + Math.PI * 0.8); ctx.stroke();
    ctx.beginPath(); ctx.arc(cx, cy, r + 30, -t * 0.2 + Math.PI, -t * 0.2 + Math.PI * 1.5); ctx.stroke();
  }

  function brilhoOlhos() {
    const { morf, pisca, yaw, pitch } = A;
    if (morf <= 0.4) return;
    const cy0 = Math.cos(yaw), sy0 = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const aOl = (morf - 0.4) / 0.6 * (1 - pisca * 0.85);
    for (const s of [-1, 1]) {
      const ox = s * OLHO_X + mx * 0.035, oy = OLHO_Y - my * 0.02, oz = rostoZ(s * OLHO_X, OLHO_Y) - 0.42;
      const xr = ox * cy0 + oz * sy0; let zr = -ox * sy0 + oz * cy0;
      const yr = oy * cp - zr * sp; zr = oy * sp + zr * cp;
      const esc = D / (D - zr), tam = S * 0.17 * esc;
      ctx.globalAlpha = 0.8 * aOl;
      ctx.drawImage(SPR.gelo, cx + xr * S * esc - tam / 2, cy - yr * S * esc - tam / 2, tam, tam);
    }
  }

  function desenhar2D() {
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.globalCompositeOperation = 'lighter';
    if (!gl) particulas2D();
    // no WebGL o plasma ja tem volume; as orbitas so ficam na reserva 2D
    if (!gl && A.morf < 0.98) aneis(1 - A.morf);
    moldura(A.morf);
    brilhoOlhos();
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'source-over';
  }

  let cedido = false;
  function quadro(agora) {
    requestAnimationFrame(quadro);              // primeiro: um erro no desenho nao para o nucleo
    passo(agora);
    if (!cedido) {
      if (gl && G) desenharGL();
      desenhar2D();
    }
  }

  // ── desliga o desenho do orb antigo (fica so a amplitude 'al') ─────────────
  /* global al, tal, cxO */
  function substituirOrbAntigo() {
    if (typeof window.drawOrb !== 'function') return false;
    window.drawOrb = function () {
      try {
        const m = getMic();
        const tts = window.JarvisTTS;
        const lv = tts && tts.estaFalando && tts.estaFalando() ? tts.nivelTTS() : 0;
        tal = m > 0.01 ? m : (lv > 0.004 ? lv : 0);
        al += (tal - al) * 0.082;
      } catch (_) { /* app.js sem essas variaveis */ }
    };
    window.drawRings = function () {};
    window.drawFx = function () {};
    // estrelas de fundo (app.js): 350 circulos na tela inteira a 60 quadros
    // por segundo. O brilho e lento; 15 quadros por segundo bastam.
    const estrelas = window.drawStars;
    let ultimaEstrela = 0;
    if (typeof estrelas === 'function') {
      window.drawStars = function () {
        const agora = performance.now();
        if (agora - ultimaEstrela < 66) return;
        ultimaEstrela = agora;
        estrelas();
      };
    }
    try { cxO.clearRect(0, 0, cxO.canvas.width, cxO.canvas.height); } catch (_) { /* ainda nao existe */ }
    return true;
  }
  if (!substituirOrbAntigo()) window.addEventListener('load', substituirOrbAntigo);

  window.JarvisNucleo = {
    forcar(e) { forcado = e || null; if (forcado === 'falando') ultimaFala = performance.now(); },
    estado: estadoAtual,
    /** volume suavizado da voz (falando) ou do microfone (ouvindo), 0..1 */
    nivel: () => A.amp,
    /** centro e escala do nucleo na tela, em px CSS */
    geometria: () => ({ cx, cy, S, W, H }),
    ceder(sim) {
      cedido = !!sim;
      cvGL.style.display = cv.style.display = cedido ? 'none' : '';
    },
    modo: () => (cedido ? 'rosto3d' : gl && G ? 'webgl' : '2d'),
    particulas: () => N,
    /** ms por desenho do nucleo, isolado do resto da pagina (diagnostico) */
    medir(n = 30) {
      const t0 = performance.now();
      for (let i = 0; i < n; i++) { if (gl && G) desenharGL(); desenhar2D(); }
      if (gl) gl.finish();
      return (performance.now() - t0) / n;
    },
  };
  requestAnimationFrame(quadro);
})();
