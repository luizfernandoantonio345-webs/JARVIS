/*
 * Nucleo vivo do JARVIS (visual novo, ui-nova.js).
 *
 * Canvas 2D com ~2.5 mil particulas em brilho aditivo. Nao usa WebGL de
 * proposito: a placa de video e dividida com o modelo de IA (6 GB).
 *
 *   repouso  -> esfera holografica que respira, aneis orbitais lentos
 *   ouvindo  -> aneis e particulas seguem o volume do microfone
 *   pensando -> orbitas aceleram, particulas douradas
 *   falando  -> as particulas formam um rosto 3D escaneado em linhas; boca e
 *               mandibula seguem a voz real do TTS, olhos piscam e seguem o
 *               cursor. Volta a ser esfera ~1,6 s depois da fala.
 *
 * Le o estado do app.js (JarvisTTS, _elTimer, isRecording, getMic) como o
 * orb3d.js. Substitui o desenho do orb antigo (drawOrb/drawRings/drawFx)
 * para nao pagar os dois.
 *
 * window.JarvisNucleo.forcar('falando'|'ouvindo'|'pensando'|'repouso'|null)
 * fixa um estado (diagnostico/testes).
 */
(function () {
  'use strict';
  if (!document.documentElement.classList.contains('ui-nova')) return;

  const MOV_REDUZIDO = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const SEGURA_ROSTO_MS = 1600;

  // ── canvas e legenda ───────────────────────────────────────────────────────
  const cena = document.getElementById('scene') || document.body;
  const cv = document.createElement('canvas');
  cv.id = 'nv-nucleo';
  cv.setAttribute('aria-hidden', 'true');
  cena.appendChild(cv);
  const ctx = cv.getContext('2d');
  const legenda = document.createElement('div');
  legenda.id = 'nv-estado';
  legenda.setAttribute('aria-live', 'polite');
  cena.appendChild(legenda);

  let W = 0, H = 0, DPR = 1, cx = 0, cy = 0, S = 1;
  function medir() {
    DPR = Math.min(1.5, window.devicePixelRatio || 1);
    W = window.innerWidth; H = window.innerHeight;
    cv.width = Math.round(W * DPR); cv.height = Math.round(H * DPR);
    cv.style.width = W + 'px'; cv.style.height = H + 'px';
    cx = W / 2; cy = H * 0.47;
    S = Math.min(W * 0.42, H * 0.8) * 0.3;
    legenda.style.top = Math.round(cy + S * 1.42) + 'px';
  }
  medir();
  window.addEventListener('resize', medir);

  // ── sprites de brilho (um por cor) ─────────────────────────────────────────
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
    ciano: sprite(0, 229, 255),
    gelo: sprite(175, 245, 255),
    ambar: sprite(255, 190, 70),
    verde: sprite(80, 255, 190),
    azul: sprite(40, 120, 255),
  };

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

  const pts = [];
  // luz vinda de cima/esquerda pela normal da superficie + contraluz nas bordas
  const LUZ = (() => { const v = [-0.45, 0.55, 0.7], n = Math.hypot(...v); return v.map(c => c / n); })();
  function luz(x, y) {
    const e = 0.01, zx = (rostoZ(x + e, y) - rostoZ(x - e, y)) / (2 * e), zy = (rostoZ(x, y + e) - rostoZ(x, y - e)) / (2 * e);
    const n = Math.hypot(zx, zy, 1), d = (-zx * LUZ[0] - zy * LUZ[1] + LUZ[2]) / n;
    const borda = Math.min(1, Math.hypot(zx, zy) / 3);
    return 0.28 + 0.72 * Math.max(0, d) + 0.5 * borda * borda;
  }
  function add(x, y, tipo, olho) {
    pts.push({ x, y, z: rostoZ(x, y) + (tipo === T.SUP ? 0 : 0.012), tipo, olho: olho || 0, luz: luz(x, y) });
  }

  // superficie em linhas de varredura (visual de escaneamento 3D)
  const LINHAS = 50;
  for (let r = 0; r < LINHAS; r++) {
    const y = 1.0 - r * (2.0 / (LINHAS - 1));
    const meia = bordaX(y);
    const n = Math.max(2, Math.round((meia * 2) / 0.03));
    for (let j = 0; j <= n; j++) {
      const x = -meia + j * ((2 * meia) / n);
      const noOlho = [-1, 1].some(s => ((x - s * OLHO_X) / 0.16) ** 2 + ((y - OLHO_Y) / 0.08) ** 2 < 1);
      const naBoca = (x / 0.26) ** 2 + ((y - BOCA_Y) / 0.07) ** 2 < 1;
      if (!noOlho && !naBoca) add(x, y, T.SUP);
    }
  }
  // contorno
  for (let i = 0; i <= 64; i++) {
    const y = 1.04 - i * (2.04 / 64);
    const m = bordaX(y);
    add(-m, y, T.CONT); if (m > 0.01) add(m, y, T.CONT);
  }
  // olhos, iris, sobrancelhas
  for (const s of [-1, 1]) {
    const ox = s * OLHO_X;
    for (let i = 0; i < 44; i++) {
      const a = (i / 44) * Math.PI * 2, sa = Math.sin(a);
      add(ox + 0.135 * Math.cos(a), OLHO_Y + (sa > 0 ? 0.055 : 0.042) * sa, T.OLHO, s);
    }
    for (let i = 0; i < 20; i++) {
      const a = (i / 20) * Math.PI * 2;
      add(ox + 0.042 * Math.cos(a), OLHO_Y + 0.042 * Math.sin(a), T.IRIS, s);
    }
    for (let i = 0; i < 22; i++) {
      const u = i / 21;
      add(s * (0.15 + 0.3 * u), 0.31 + 0.045 * Math.sin(Math.PI * (u * 0.85 + 0.1)) - 0.02 * u, T.SOBR, s);
    }
  }
  // nariz
  for (let i = 0; i < 14; i++) add(0, 0.1 - i * (0.34 / 13), T.NARIZ);
  for (const s of [-1, 1]) for (let i = 0; i < 10; i++) {
    const a = Math.PI * (1 + i / 9);
    add(s * 0.06 + 0.035 * Math.cos(a) * s, -0.3 + 0.025 * Math.sin(a), T.NARIZ);
  }
  // boca
  for (let i = 0; i < 34; i++) {
    const u = -1 + (2 * i) / 33;
    add(0.22 * u, BOCA_Y + 0.02 + 0.018 * Math.cos(u * Math.PI / 2) - 0.012 * Math.exp(-((u / 0.15) ** 2)), T.LAB_S);
    add(0.2 * u, BOCA_Y - 0.03 - 0.03 * (1 - u * u), T.LAB_I);
  }
  for (let i = 0; i < 26; i++) add(0.21 * (-1 + (2 * i) / 25), BOCA_Y - 0.005, T.BOCA);

  const N = pts.length;
  // ordem por altura: cada particula sai da mesma faixa da esfera em que
  // chega no rosto, entao a transformacao parece a esfera se moldando
  pts.sort((a, b) => b.y - a.y || a.x - b.x);

  // esfera (Fibonacci, ja ordenada de cima para baixo)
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
      const tts = window.JarvisTTS;
      if (forcado) return 0.35 + 0.35 * Math.abs(Math.sin(t * 9)) * Math.abs(Math.sin(t * 3.7));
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

  // ── animacao ───────────────────────────────────────────────────────────────
  let t = 0, antes = performance.now(), morf = 0, amp = 0, rot = 0, velRot = 0.12;
  let yaw = 0, pitch = 0, ultimaFala = -1e9, piscaEm = 2.5, piscaIni = -1;
  let anelPensar = 0;

  function quadro(agora) {
    const dt = Math.min(0.05, (agora - antes) / 1000); antes = agora;
    t += MOV_REDUZIDO ? dt * 0.35 : dt;
    const est = estadoAtual();
    atualizarLegenda(est);
    const alvoAmp = amplitude(est, t);
    amp += (alvoAmp - amp) * Math.min(1, dt * 14);
    if (est === 'falando') ultimaFala = agora;
    const alvoMorf = agora - ultimaFala < SEGURA_ROSTO_MS ? 1 : 0;
    morf += (alvoMorf - morf) * Math.min(1, dt * (alvoMorf ? 2.4 : 1.6));
    const alvoVel = est === 'pensando' ? 1.1 : est === 'ouvindo' ? 0.35 : 0.12;
    velRot += (alvoVel - velRot) * Math.min(1, dt * 2);
    rot += velRot * dt;
    anelPensar += ((est === 'pensando' ? 1 : 0) - anelPensar) * Math.min(1, dt * 3);

    // cabeca: segue o cursor, balanca de leve, acena com a fala
    yaw += ((mx * 0.55 + Math.sin(t * 0.45) * 0.12) - yaw) * Math.min(1, dt * 3);
    pitch += ((my * 0.22 + Math.sin(t * 0.33) * 0.05 + amp * 0.06) - pitch) * Math.min(1, dt * 3);
    // piscar
    if (t > piscaEm && piscaIni < 0) piscaIni = t;
    let pisca = 0;
    if (piscaIni >= 0) {
      const p = (t - piscaIni) / 0.17;
      if (p >= 1) { piscaIni = -1; piscaEm = t + 2.2 + Math.random() * 4; } else pisca = Math.sin(Math.PI * p);
    }

    desenhar(est, pisca);
    requestAnimationFrame(quadro);
  }

  function desenhar(est, pisca) {
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.globalCompositeOperation = 'lighter';
    const core = 1 - morf;
    const corEst = est === 'ouvindo' ? SPR.verde : SPR.ciano;

    // brilho interno
    const raioG = S * (0.95 + amp * 0.25 + Math.sin(t * 1.6) * 0.03);
    const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, raioG * 1.25);
    const ag = 0.16 * core + 0.06 * morf + amp * 0.08;
    g.addColorStop(0, `rgba(40,140,255,${ag * 1.4})`);
    g.addColorStop(0.45, `rgba(0,200,255,${ag * 0.6})`);
    g.addColorStop(1, 'rgba(0,229,255,0)');
    ctx.globalAlpha = 1; ctx.fillStyle = g;
    ctx.beginPath(); ctx.arc(cx, cy, raioG * 1.25, 0, Math.PI * 2); ctx.fill();

    // aneis orbitais (somem quando vira rosto)
    if (core > 0.02) aneis(core, est);

    // particulas
    const cr = Math.cos(rot), sr = Math.sin(rot), cy0 = Math.cos(yaw), sy0 = Math.sin(yaw);
    const cp = Math.cos(pitch), sp = Math.sin(pitch), inc = 0.32, ci = Math.cos(inc), si = Math.sin(inc);
    const abre = morf > 0.01 ? Math.min(0.14, amp * 0.16) : 0;
    const varredura = 1.15 - ((t * 0.55) % 2.6);   // faixa de leitura descendo pelo rosto
    const D = 3.4;
    for (let i = 0; i < N; i++) {
      const s = semente[i];
      // 1) esfera girando, com respiracao e vibracao da voz
      const resp = 1 + 0.025 * Math.sin(t * 1.4 + s * 6.28) + amp * 0.22 * Math.sin(s * 40 + t * 9) * core;
      let ex = esf[i * 3] * resp, ey = esf[i * 3 + 1] * resp, ez = esf[i * 3 + 2] * resp;
      let x1 = ex * cr + ez * sr, z1 = -ex * sr + ez * cr;
      const y1 = ey * ci - z1 * si; z1 = ey * si + z1 * ci;
      ex = x1 * 0.95; ey = y1 * 0.95; ez = z1 * 0.95;

      // 2) rosto, com boca, mandibula, olhos e sobrancelhas animados
      let fx = 0, fy = 0, fz = 0, tipo = T.SUP;
      if (morf > 0.002) {
        const p = pts[i];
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
        fz -= 0.42;   // centra a profundidade
        const xr = fx * cy0 + fz * sy0; let zr = -fx * sy0 + fz * cy0;
        const yr = fy * cp - zr * sp; zr = fy * sp + zr * cp;
        fx = xr; fy = yr; fz = zr;
      }

      // 3) mistura com atraso individual (as particulas chegam em ondas)
      let k = Math.max(0, Math.min(1, morf * 1.35 - atraso[i] * 0.35));
      k = k * k * (3 - 2 * k);
      const x = ex + (fx - ex) * k, y = ey + (fy - ey) * k, z = ez + (fz - ez) * k;
      const esc = D / (D - z);
      const px = cx + x * S * esc, py = cy - y * S * esc;
      const prof = Math.max(0, Math.min(1, (z + 1) / 2));

      // brilho e tamanho por tipo
      let a, tam, spr = corEst;
      if (k > 0.5) {
        const destaque = tipo === T.SUP ? 0 : 1;
        const lz = pts[i].luz;
        a = destaque ? 0.85 : 0.34 * lz;
        tam = destaque ? 5.2 : 3.2 + lz * 1.2;
        if (tipo === T.NARIZ) { a = 0.32 * lz + 0.1; tam = 3.6; }
        if (tipo === T.CONT) a = 0.6;
        spr = destaque ? SPR.gelo : (s < 0.12 ? SPR.azul : SPR.ciano);
        if (tipo === T.IRIS) { a = 1; tam = 6; }
        a += 0.55 * Math.exp(-(((p0y(i) - varredura) / 0.05) ** 2));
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

    if (morf > 0.05) moldura(morf);

    // olhos: brilho extra quando o rosto esta formado
    if (morf > 0.4) {
      const aOl = (morf - 0.4) / 0.6 * (1 - pisca * 0.85);
      for (const s of [-1, 1]) {
        let ox = s * OLHO_X + mx * 0.035, oy = OLHO_Y - my * 0.02, oz = rostoZ(s * OLHO_X, OLHO_Y) - 0.4;
        const xr = ox * cy0 + oz * sy0; let zr = -ox * sy0 + oz * cy0;
        const yr = oy * cp - zr * sp; zr = oy * sp + zr * cp;
        const esc = D / (D - zr), tam = S * 0.16 * esc;
        ctx.globalAlpha = 0.75 * aOl;
        ctx.drawImage(SPR.gelo, cx + xr * S * esc - tam / 2, cy - yr * S * esc - tam / 2, tam, tam);
      }
    }
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'source-over';
  }
  function p0y(i) { return pts[i].y; }

  // anel fino com marcas girando em volta do rosto (HUD)
  function moldura(m) {
    const r = S * 1.32;
    ctx.strokeStyle = 'rgba(0,229,255,1)';
    ctx.globalAlpha = 0.12 * m; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke();
    ctx.globalAlpha = 0.45 * m; ctx.lineWidth = 2;
    for (let i = 0; i < 3; i++) {
      const a0 = t * 0.35 + i * (Math.PI * 2 / 3);
      ctx.beginPath(); ctx.arc(cx, cy, r, a0, a0 + 0.55 + amp * 0.4); ctx.stroke();
    }
    ctx.globalAlpha = 0.3 * m; ctx.lineWidth = 1;
    for (let i = 0; i < 72; i++) {
      const a = -t * 0.12 + (i / 72) * Math.PI * 2, l = i % 6 === 0 ? 10 : 4;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * (r + 6), cy + Math.sin(a) * (r + 6));
      ctx.lineTo(cx + Math.cos(a) * (r + 6 + l), cy + Math.sin(a) * (r + 6 + l));
      ctx.stroke();
    }
  }

  function aneis(core, est) {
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
      ctx.globalAlpha = core * (0.13 + amp * 0.25);
      ctx.strokeStyle = `rgba(${corA},1)`; ctx.lineWidth = 1;
      ctx.setLineDash([]);
      ctx.beginPath(); ctx.ellipse(cx, cy, rx, ry, c.inc, 0, Math.PI * 2); ctx.stroke();
      // segmentos brilhantes correndo no anel (mais rapidos ao pensar)
      ctx.globalAlpha = core * (0.55 + amp * 0.4);
      ctx.lineWidth = 2;
      ctx.setLineDash(c.tr);
      ctx.lineDashOffset = -t * 60 * c.vel * (1 + anelPensar * 4);
      ctx.beginPath(); ctx.ellipse(cx, cy, rx, ry, c.inc, 0, Math.PI * 0.6 + anelPensar * Math.PI); ctx.stroke();
    });
    ctx.setLineDash([]);
  }

  // ── desliga o desenho do orb antigo (fica so a amplitude 'al') ─────────────
  /* global al, tal, speaking, cxO, cxF, cxR */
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
    try { cxO.clearRect(0, 0, cxO.canvas.width, cxO.canvas.height); } catch (_) { /* ainda nao existe */ }
    return true;
  }
  if (!substituirOrbAntigo()) window.addEventListener('load', substituirOrbAntigo);

  window.JarvisNucleo = {
    forcar(e) { forcado = e || null; if (forcado === 'falando') ultimaFala = performance.now(); },
    estado: estadoAtual,
    /** ms por desenho do nucleo, isolado do resto da pagina (diagnostico) */
    medir(n = 30) {
      const e = estadoAtual(), t0 = performance.now();
      for (let i = 0; i < n; i++) desenhar(e, 0);
      return (performance.now() - t0) / n;
    },
  };
  requestAnimationFrame(quadro);
})();
