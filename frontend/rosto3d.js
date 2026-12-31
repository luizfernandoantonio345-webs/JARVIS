/*
 * Rosto 3D holografico da Sexta-Feira (visual novo, no lugar do nucleo).
 *
 * Adaptado do componente JarvisFace.tsx (React) para o frontend sem build:
 *   - malha facial com 52 blendshapes ARKit (vendor/rosto/facecap.glb);
 *   - lip sync pela voz real do TTS: o analisador do tts-voice.js da o volume
 *     (mandibula) e as bandas grave/medio/agudo (funil para O/U, boca larga
 *     para E/I e fricativas);
 *   - estados idle | listening | thinking | speaking, lidos do nucleo.js
 *     (repouso | ouvindo | pensando | falando), com cor, bloom, varredura e
 *     anel de particulas proprios;
 *   - olhos seguem o cursor, piscam (mais devagar pensando), cabeca respira.
 *
 * O audio continua sendo do tts-voice.js (fila, efeito "voz de IA", destrava
 * no primeiro gesto) e do microfone do app.js: aqui so se LE o som.
 *
 * Modo leve: e o proprio nucleo (plasma WebGL ou Canvas 2D). Ele so sai de
 * cena (JarvisNucleo.ceder) depois que o rosto carregou e desenhou; se o
 * modelo falhar ou o WebGL cair, o nucleo volta sozinho.
 *
 * Sem WebAssembly: o modelo vai descomprimido (ver vendor/rosto/CREDITOS.txt),
 * entao a CSP continua sem 'wasm-unsafe-eval'.
 *
 * localStorage nv_rosto = 'off'   -> fica o nucleo antigo
 *                        'force' -> rosto mesmo em WebGL por software
 *                                   (SwiftShader/llvmpipe deformam os
 *                                   blendshapes: por padrao fica o nucleo)
 * localStorage nv_gl    = 'off' -> sem WebGL (nucleo 2D); 'force' aceita
 *                                  WebGL por software
 * window.JarvisRosto.ativo() / .medir(n) (ms por quadro, diagnostico)
 * window.JarvisRosto.musica(analyser|null): em repouso, brilho e anel
 *   pulsam com a musica (abertura, intro.js); a boca fica fechada
 */
const MODELO = '/static/vendor/rosto/facecap.glb';
const ESTADO = { repouso: 'idle', ouvindo: 'listening', pensando: 'thinking', falando: 'speaking' };

function preferencia(chave) {
  try { return localStorage.getItem(chave) || ''; } catch (_) { return ''; }
}

function suportaWebGL() {
  try {
    const c = document.createElement('canvas');
    return !!(window.WebGLRenderingContext && (c.getContext('webgl2') || c.getContext('webgl')));
  } catch (_) { return false; }
}

/* ── audio -> blendshapes ──────────────────────────────────────────────────
 * As matrizes seguem o tamanho do analisador (o do TTS usa fftSize 512):
 * uma matriz maior que o sinal deixaria zeros no fim e o RMS explodiria. */
let freq = null, tempo = null;
function lerAudio(a) {
  if (!a) return null;
  if (!freq || freq.length !== a.frequencyBinCount || tempo.length !== a.fftSize) {
    freq = new Uint8Array(a.frequencyBinCount);
    tempo = new Uint8Array(a.fftSize);
  }
  a.getByteTimeDomainData(tempo);
  a.getByteFrequencyData(freq);
  let soma = 0;
  for (let i = 0; i < tempo.length; i++) { const v = (tempo[i] - 128) / 128; soma += v * v; }
  const rms = Math.sqrt(soma / tempo.length);
  const hz = a.context.sampleRate / a.fftSize;
  const banda = (f0, f1) => {
    const i0 = Math.max(1, Math.floor(f0 / hz)), i1 = Math.min(freq.length - 1, Math.ceil(f1 / hz));
    let s = 0; for (let i = i0; i <= i1; i++) s += freq[i];
    return s / ((i1 - i0 + 1) * 255);
  };
  // gate de ruido + curva de resposta: a boca nao "treme" no silencio.
  // Calibrado na voz da Sexta-Feira (com o efeito "voz de IA"): RMS ~0,03-0,12.
  const level = Math.min(1, Math.max(0, (rms - 0.015) * 9));
  return { level, low: banda(80, 500), mid: banda(500, 2000), high: banda(2000, 6000) };
}

let quedas = 0;                 // a placa de video reiniciou: o rosto volta sozinho, ate 3 vezes
async function iniciar() {
  if (!document.documentElement.classList.contains('ui-nova')) return;
  const nucleo = window.JarvisNucleo;
  const prefGL = preferencia('nv_gl');
  const prefRosto = preferencia('nv_rosto');
  if (!nucleo || prefRosto === 'off' || prefGL === 'off' || !suportaWebGL()) return;

  let M;
  try {
    M = await import('/static/vendor/modules/rosto.js');
  } catch (err) {
    console.warn('[Rosto3D] bibliotecas indisponiveis; fica o nucleo', err);
    return;
  }
  const { THREE, GLTFLoader, EffectComposer, RenderPass, UnrealBloomPass, OutputPass } = M;
  const MOV_REDUZIDO = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ── paleta por estado ── */
  const ESTILO = {
    idle:      { rim: new THREE.Color(0x0bbfff), bloom: 0.75, sweep: 0.35, ring: 0.08 },
    listening: { rim: new THREE.Color(0x29f0ff), bloom: 0.95, sweep: 0.5,  ring: 0.18 },
    thinking:  { rim: new THREE.Color(0x6a7bff), bloom: 1.05, sweep: 1.4,  ring: 0.6  },
    speaking:  { rim: new THREE.Color(0x10d8ff), bloom: 1.0,  sweep: 0.45, ring: 0.15 },
  };

  /* ── camada ── */
  const cena = document.getElementById('scene') || document.body;
  const host = document.createElement('div');
  host.id = 'nv-rosto';
  host.setAttribute('aria-hidden', 'true');
  cena.appendChild(host);

  /* ── renderer / cena ──
   * GPU integrada (low-power): a NVIDIA fica com o modelo de IA. Por
   * software so com nv_gl=force, como no nucleo. */
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      antialias: true, alpha: true, powerPreference: 'low-power',
      failIfMajorPerformanceCaveat: prefGL !== 'force',
    });
  } catch (err) {
    console.warn('[Rosto3D] WebGL indisponivel; fica o nucleo', err);
    host.remove();
    return;
  }
  // WebGL por software nem sempre acusa a perda de desempenho, e nele a
  // textura de blendshapes sai errada (o rosto "explode"): fica o nucleo
  const glc = renderer.getContext();
  const info = glc.getExtension('WEBGL_debug_renderer_info');
  const gpu = info ? String(glc.getParameter(info.UNMASKED_RENDERER_WEBGL)) : '';
  if (/swiftshader|llvmpipe|softpipe|software/i.test(gpu) && prefRosto !== 'force') {
    console.info('[Rosto3D] WebGL por software (' + gpu + '); fica o nucleo');
    renderer.dispose();
    renderer.forceContextLoss();
    host.remove();
    return;
  }
  // tela larga: 1 pixel por pixel CSS (no monitor o 1,1 do zoom so custava
  // 20% a mais de GPU); no celular a tela densa pede ate 1,5
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, window.innerWidth >= 1000 ? 1 : 1.5));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.setClearColor(0x000000, 0);
  host.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  scene.fog = new THREE.FogExp2(0x01040a, 0.18);
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 50);
  camera.position.set(0, 0.05, 4.2);

  scene.add(new THREE.AmbientLight(0x0a2030, 1));
  const rimL = new THREE.PointLight(0x00d8ff, 40, 10); rimL.position.set(-2, 1, -1.5); scene.add(rimL);
  const rimR = new THREE.PointLight(0x2a6bff, 40, 10); rimR.position.set(2, 0.5, -1.5); scene.add(rimR);
  const key = new THREE.DirectionalLight(0x9ff3ff, 0.6); key.position.set(0, 1, 3); scene.add(key);

  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  const bloom = new UnrealBloomPass(new THREE.Vector2(1, 1), 1, 0.6, 0.15);
  composer.addPass(bloom);
  composer.addPass(new OutputPass());

  /* ── anel de particulas + grade polar ── */
  const N = 1800;
  const ringPos = new Float32Array(N * 3);
  for (let i = 0; i < N; i++) {
    const a = Math.random() * Math.PI * 2, r = 1.25 + Math.random() * 0.5 * Math.random();
    ringPos[i * 3] = Math.cos(a) * r; ringPos[i * 3 + 1] = (Math.random() - 0.5) * 0.04; ringPos[i * 3 + 2] = Math.sin(a) * r;
  }
  const ringGeo = new THREE.BufferGeometry();
  ringGeo.setAttribute('position', new THREE.BufferAttribute(ringPos, 3));
  const ringMat = new THREE.PointsMaterial({
    color: 0x37d8ff, size: 0.012, transparent: true, opacity: 0.7,
    blending: THREE.AdditiveBlending, depthWrite: false,
  });
  const ring = new THREE.Points(ringGeo, ringMat);
  ring.position.y = -0.55; ring.rotation.x = 0.12; scene.add(ring);
  const grid = new THREE.PolarGridHelper(1.6, 24, 10, 64, 0x0b4f6a, 0x072d3d);
  grid.position.y = -0.58; scene.add(grid);

  /* ── material holografico: Fresnel + linhas de varredura + faixa que sobe ── */
  const uniforms = { uT: { value: 0 }, uRim: { value: new THREE.Color(0x0bbfff) }, uSweep: { value: 0.35 } };
  const solid = new THREE.MeshPhysicalMaterial({
    color: 0x04121c, metalness: 0.6, roughness: 0.28, clearcoat: 1, clearcoatRoughness: 0.2,
    emissive: 0x001520, iridescence: 0.4,
  });
  solid.onBeforeCompile = (s) => {
    Object.assign(s.uniforms, uniforms);
    s.vertexShader = s.vertexShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vWp;')
      .replace('#include <worldpos_vertex>', '#include <worldpos_vertex>\nvWp = (modelMatrix * vec4(transformed, 1.0)).xyz;');
    s.fragmentShader = s.fragmentShader
      .replace('#include <common>', '#include <common>\nuniform float uT; uniform vec3 uRim; uniform float uSweep; varying vec3 vWp;')
      .replace('#include <dithering_fragment>', `#include <dithering_fragment>
        float fr = pow(1.0 - max(dot(normalize(vNormal), vec3(0.0, 0.0, 1.0)), 0.0), 2.6);
        float scan = smoothstep(0.0, 0.02, abs(fract(vWp.y * 55.0 - uT * 1.2) - 0.5) - 0.44);
        // x*x, nao pow(x, 2.0): pow com base negativa e indefinido em GLSL e
        // a AMD devolve NaN, que o bloom espalha como um clarao branco
        float dSweep = (vWp.y - (mod(uT * uSweep, 2.6) - 1.2)) * 9.0;
        float sweep = exp(-dSweep * dSweep);
        gl_FragColor.rgb += uRim * fr * 1.6 + uRim * scan * 0.12 + mix(uRim, vec3(1.0), 0.5) * sweep * 0.35;`);
  };
  const wireMat = new THREE.MeshBasicMaterial({
    color: 0x2fd6ff, wireframe: true, transparent: true, opacity: 0.07,
    blending: THREE.AdditiveBlending, depthWrite: false,
  });
  const eyeMat = new THREE.MeshBasicMaterial({ color: 0xb8fbff });
  const teethMat = new THREE.MeshBasicMaterial({ color: 0x0a3a4a });

  /* ── posicao: mesmo centro e escala do nucleo ── */
  function medir() {
    const g = nucleo.geometria();
    const h = Math.max(1, Math.round(g.S * 4));
    const w = Math.max(1, Math.round(Math.min(g.W, g.S * 8)));
    host.style.left = Math.round(g.cx - w / 2) + 'px';
    host.style.top = Math.round(g.cy - h / 2) + 'px';
    host.style.width = w + 'px';
    host.style.height = h + 'px';
    renderer.setSize(w, h, false);
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    composer.setSize(w, h);
    bloom.setSize(Math.ceil(w / 2), Math.ceil(h / 2)); // o brilho e borrado: meia resolucao basta
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  medir();
  // o nucleo registrou o resize antes: a geometria ja vem atualizada
  window.addEventListener('resize', medir);

  /* ── olhar segue o ponteiro ── */
  let mx = 0, my = 0, mexeu = 0;
  const aoMover = (e) => {
    const b = host.getBoundingClientRect();
    mx = THREE.MathUtils.clamp((e.clientX - b.left) / b.width - 0.5, -0.6, 0.6);
    mexeu = performance.now();
    my = THREE.MathUtils.clamp((e.clientY - b.top) / b.height - 0.5, -0.6, 0.6);
  };
  window.addEventListener('pointermove', aoMover, { passive: true });

  /* ── modelo ── */
  const head = new THREE.Group();
  scene.add(head);
  let face = null, dict = null, desmontado = false, raf = 0;

  // a malha se chama mesh_N; olho/dente/cabeca esta no nome de um ancestral
  const nomeDe = (o) => { const n = []; for (let p = o; p; p = p.parent) n.push(p.name); return n.join(' ').toLowerCase(); };

  function setM(nome, v) {
    if (!face || !dict || dict[nome] === undefined) return;
    face.morphTargetInfluences[dict[nome]] = v;
  }

  /* ── volta ao nucleo e libera a GPU ── */
  function desmontar(motivo) {
    if (desmontado) return;
    desmontado = true;
    if (motivo) console.warn('[Rosto3D] ' + motivo + '; volta o nucleo');
    cancelAnimationFrame(raf);
    nucleo.ceder(false);
    window.removeEventListener('resize', medir);
    window.removeEventListener('pointermove', aoMover);
    document.removeEventListener('visibilitychange', aoVisibilidade);
    renderer.domElement.removeEventListener('webglcontextlost', aoPerderContexto);
    scene.traverse((o) => {
      if (o.geometry) o.geometry.dispose();
      const mat = o.material;
      if (Array.isArray(mat)) mat.forEach((x) => x.dispose()); else if (mat) mat.dispose();
    });
    composer.dispose();
    renderer.dispose();
    host.remove();
  }

  /* ── pausa com a aba oculta ── */
  let visivel = !document.hidden;
  function aoVisibilidade() {
    visivel = !document.hidden;
    cancelAnimationFrame(raf); // nunca dois lacos ao mesmo tempo
    if (visivel && !desmontado) { antes = ultimo = performance.now(); raf = requestAnimationFrame(quadro); }
  }
  document.addEventListener('visibilitychange', aoVisibilidade);

  function aoPerderContexto(e) { e.preventDefault(); desmontar('contexto WebGL perdido'); if (++quedas <= 3) setTimeout(() => iniciar().catch(() => {}), 5000); }
  renderer.domElement.addEventListener('webglcontextlost', aoPerderContexto);

  /* ── laco ── */
  const sm = { jaw: 0, funnel: 0, smile: 0, wide: 0, brow: 0, lvl: 0 };
  let musica = null;
  const rimColor = new THREE.Color(0x0bbfff);
  let blinkT = 2, antes = performance.now(), t = 0, bloomCur = 0.8, sweepCur = 0.35, ringSpeed = 0.1;

  function passo(dt) {
    t += MOV_REDUZIDO ? dt * 0.35 : dt;
    const st = ESTADO[nucleo.estado()] || 'idle';
    const estilo = ESTILO[st];
    const k = 1 - Math.pow(0.0005, dt); // suavizacao independente do FPS

    /* audio: falando, o analisador do TTS (volume por RMS + bandas); ouvindo,
     * ou falando sem analisador (antes do primeiro gesto), o volume ja
     * suavizado do nucleo. O RMS segue as silabas; o nivel do nucleo satura
     * na voz e deixaria a boca parada aberta. */
    let fa = { level: 0, low: 0, mid: 0, high: 0 };
    if (st === 'idle' && musica) {
      const m = lerAudio(musica);
      if (m) fa = { level: Math.min(1, m.level * 0.8), low: 0, mid: 0, high: 0 };
    } else if (st === 'speaking' || st === 'listening') {
      const tts = window.JarvisTTS;
      const lido = st === 'speaking' && tts && tts.analisadorTTS ? lerAudio(tts.analisadorTTS()) : null;
      fa = lido || { level: Math.min(1, nucleo.nivel()), low: 1, mid: 1, high: 1 };
    }
    sm.lvl += (fa.level - sm.lvl) * Math.min(1, dt * 18);

    /* boca: so falando */
    if (st === 'speaking') {
      const total = fa.low + fa.mid + fa.high + 1e-4;
      const roundness = fa.low / total;   // vogais O/U -> funil
      const brightness = fa.high / total; // fricativas/E/I -> boca larga
      sm.jaw += (fa.level * 0.6 - sm.jaw) * Math.min(1, dt * 22);
      // funil leve: forte, ele fecha os labios por cima da mandibula aberta
      sm.funnel += (fa.level * roundness * 0.35 - sm.funnel) * Math.min(1, dt * 14);
      sm.wide += (fa.level * brightness * 0.8 - sm.wide) * Math.min(1, dt * 14);
    } else {
      sm.jaw += (0 - sm.jaw) * Math.min(1, dt * 10);
      sm.funnel += (0 - sm.funnel) * Math.min(1, dt * 10);
      sm.wide += (0 - sm.wide) * Math.min(1, dt * 10);
    }
    setM('jawOpen', sm.jaw);
    setM('mouthFunnel', sm.funnel);
    setM('mouthPucker', sm.funnel * 0.1);
    setM('mouthStretch_L', sm.wide * 0.5); setM('mouthStretch_R', sm.wide * 0.5);
    // labios acompanham a mandibula: sem isso a boca abre so por dentro
    setM('mouthUpperUp_L', sm.jaw * 0.5); setM('mouthUpperUp_R', sm.jaw * 0.5);
    setM('mouthLowerDown_L', sm.jaw * 0.85); setM('mouthLowerDown_R', sm.jaw * 0.85);

    /* sobrancelhas / sorriso por estado */
    const browTarget = st === 'listening' ? 0.35 : st === 'thinking' ? 0.15 : st === 'speaking' ? sm.lvl * 0.3 : 0.03;
    sm.brow += (browTarget - sm.brow) * k;
    setM('browInnerUp', sm.brow);
    setM('browOuterUp_L', st === 'listening' ? sm.brow * 0.6 : 0); setM('browOuterUp_R', st === 'listening' ? sm.brow * 0.6 : 0);
    setM('browDown_L', st === 'thinking' ? 0.25 : 0); setM('browDown_R', st === 'thinking' ? 0.1 : 0);
    const smileT = st === 'idle' ? 0.12 : st === 'listening' ? 0.18 : 0.05;
    sm.smile += (smileT - sm.smile) * k;
    setM('mouthSmile_L', sm.smile); setM('mouthSmile_R', sm.smile);

    /* piscar (mais devagar pensando) */
    blinkT -= dt;
    let blink = 0;
    if (blinkT < 0) {
      blink = Math.max(0, 1 - Math.abs(blinkT + 0.08) * 12);
      if (blinkT < -0.2) blinkT = (st === 'thinking' ? 4 : 2) + Math.random() * 3;
    }
    setM('eyeBlink_L', blink); setM('eyeBlink_R', blink);

    /* olhar: pensando olha para cima/lado; nos outros segue o ponteiro */
    let lx = mx, ly = my;
    if (st === 'thinking') { lx = 0.35 * Math.sin(t * 0.6); ly = -0.45; }
    setM('eyeLookOut_L', Math.max(0, lx)); setM('eyeLookIn_R', Math.max(0, lx));
    setM('eyeLookIn_L', Math.max(0, -lx)); setM('eyeLookOut_R', Math.max(0, -lx));
    setM('eyeLookUp_L', Math.max(0, -ly)); setM('eyeLookUp_R', Math.max(0, -ly));
    setM('eyeLookDown_L', Math.max(0, ly)); setM('eyeLookDown_R', Math.max(0, ly));

    /* cabeca */
    const tilt = st === 'listening' ? 0.08 : 0;
    head.rotation.y += ((lx * 0.6 + Math.sin(t * 0.35) * 0.15) - head.rotation.y) * k * 0.5;
    head.rotation.x += ((ly * 0.25 + Math.sin(t * 0.5) * 0.03 - sm.jaw * 0.05) - head.rotation.x) * k * 0.5;
    head.rotation.z += (tilt - head.rotation.z) * k * 0.3;
    head.position.y = Math.sin(t * 0.8) * 0.015;

    /* visual por estado */
    rimColor.lerp(estilo.rim, k * 0.6);
    uniforms.uRim.value.copy(rimColor);
    sweepCur += (estilo.sweep - sweepCur) * k;
    uniforms.uSweep.value = sweepCur;
    uniforms.uT.value = t;
    // a voz pulsa o brilho de leve: com mais, o bloom apaga a boca aberta
    bloomCur += (estilo.bloom + sm.lvl * 0.2 - bloomCur) * k;
    bloom.strength = bloomCur;
    ringSpeed += (estilo.ring - ringSpeed) * k;
    ring.rotation.y += ringSpeed * dt;
    ringMat.color.copy(rimColor);
    ringMat.opacity = 0.45 + sm.lvl * 0.55 + (st === 'thinking' ? 0.2 * Math.sin(t * 6) : 0);
    ring.scale.setScalar(1 + sm.lvl * 0.08);
    rimL.intensity = 30 + sm.lvl * 20;
    wireMat.opacity = st === 'thinking' ? 0.12 : 0.07;
  }

  // Quieto, 30 quadros por segundo; falando, ouvindo ou com o cursor andando, 60 (a
  // boca a 30 parece engasgar). Se o PC nao acompanha os 60, volta a 30 por um minuto:
  // 60 o tempo todo deixava a GPU em 100% e a janela travava.
  // localStorage rosto_fps = 15 a 60 fixa um valor.
  let fpsFixo = 0;
  try { fpsFixo = Number(localStorage.getItem('rosto_fps')) || 0; } catch (_) { /* padrao */ }
  if (fpsFixo) fpsFixo = Math.min(60, Math.max(15, fpsFixo));
  let folga = 16, poupar = 0, ritmo = 30;
  function intervalo(agora) {
    const st = nucleo.estado();
    ritmo = fpsFixo || (agora > poupar && (st === 'falando' || st === 'ouvindo' || agora - mexeu < 1500) ? 60 : 30);
    return 1000 / ritmo;
  }
  // para o diagnostico (extras/autodiagnostico.js): quadros e a maior parada desde a ultima leitura
  const saude = { n: 0, desde: performance.now(), pior: 0 };
  let ultimo = performance.now(), erros = 0;

  function quadro(agora) {
    if (desmontado || !visivel) return;
    raf = requestAnimationFrame(quadro);        // primeiro: um erro no desenho nao pode parar o rosto
    if (agora - antes < intervalo(agora) - 4) return;
    // o carimbo do rAF pode ser anterior ao performance.now() lido antes dele:
    // dt negativo faria a suavizacao divergir (cabeca torta, clarao no bloom)
    const dt = Math.min(0.05, Math.max(0, (agora - antes) / 1000));
    if (ritmo === 60 && !fpsFixo) {
      folga += (Math.min(100, agora - antes) - folga) * 0.05;
      if (folga > 25) { poupar = agora + 60000; folga = 16; }
    }
    antes = agora;
    const real = performance.now();
    if (real - ultimo < 60000) saude.pior = Math.max(saude.pior, real - ultimo);   // mais que isso: o PC dormiu
    ultimo = real;
    saude.n++;
    try {
      passo(dt);
      composer.render(dt);
      erros = 0;
    } catch (err) {
      if (++erros === 1) console.warn('[Rosto3D] erro no desenho', err);
      if (erros > 30) desmontar('erros seguidos: ' + (err && err.message));
    }
  }

  // o navegador as vezes nao devolve o quadro pedido (GPU reiniciada, volta da suspensao)
  const vigia = setInterval(() => {
    if (desmontado) { clearInterval(vigia); return; }
    if (!face || !visivel || performance.now() - ultimo < 3000) return;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(quadro);
  }, 2000);

  new GLTFLoader().load(
    MODELO,
    (gltf) => {
      if (desmontado) return;
      const model = gltf.scene.children[0];
      model.traverse((o) => {
        if (!o.isMesh) return;
        const n = nomeDe(o);
        if (n.includes('eye')) { o.material = eyeMat; return; }
        if (n.includes('teeth')) { o.material = teethMat; return; }
        o.material = solid;
        if (o.morphTargetDictionary && !face) {
          face = o; dict = o.morphTargetDictionary;
          // o arquivo traz uma expressao gravada (labios enrolados, mouthClose,
          // bochecha...) que anula a abertura da boca: parte do rosto neutro
          o.morphTargetInfluences.fill(0);
        }
      });
      const box = new THREE.Box3().setFromObject(model);
      const c = box.getCenter(new THREE.Vector3()), s = box.getSize(new THREE.Vector3());
      const k = 1.25 / s.y;
      model.scale.multiplyScalar(k);
      model.position.sub(c.multiplyScalar(k));
      head.add(model);
      if (face) {
        const wire = face.clone();
        wire.material = wireMat;
        wire.morphTargetInfluences = face.morphTargetInfluences; // compartilha os pesos
        face.parent.add(wire);
      }
      // primeiro quadro desenhado antes de o nucleo sair: nunca fica tela vazia
      try {
        passo(0.016);
        composer.render(0.016);
      } catch (err) {
        desmontar('falha ao desenhar: ' + (err && err.message));
        return;
      }
      nucleo.ceder(true);
      host.classList.add('nv-pronto');
      antes = ultimo = saude.desde = performance.now();
      raf = requestAnimationFrame(quadro);
    },
    undefined,
    (err) => desmontar('modelo indisponivel (' + ((err && err.message) || err) + ')'),
  );

  window.JarvisRosto = {
    ativo: () => !desmontado && !!face,
    /** ms por quadro do rosto, isolado do resto da pagina (diagnostico) */
    medir(n = 30) {
      const t0 = performance.now();
      for (let i = 0; i < n; i++) { passo(0.016); composer.render(0.016); }
      renderer.getContext().finish();
      return (performance.now() - t0) / n;
    },
    /** {fps, pior} desde a ultima leitura; pior = maior parada, em ms */
    saude() {
      const t0 = performance.now(), r = { fps: Math.round(saude.n * 1000 / Math.max(1, t0 - saude.desde)), pior: Math.round(saude.pior) };
      saude.n = saude.pior = 0; saude.desde = t0;
      return visivel && face ? r : null;
    },
    desligar: () => desmontar('desligado'),
    musica(a) { musica = a || null; },
  };
}

iniciar().catch((err) => console.warn('[Rosto3D] falhou ao iniciar; fica o nucleo', err));
