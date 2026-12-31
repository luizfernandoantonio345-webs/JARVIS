// Orb 3D (FEATURE_ORB): esfera de ~8 mil particulas que reage ao estado do
// Sexta-Feira e a amplitude real da voz.
//
// Evolui o orb da v5 em vez de criar outro: le o mesmo estado que o drawOrb()
// do app.js usa (microfone, voz do TTS, speaking/isRecording) e se posiciona
// no mesmo centro e raio (CX, CY, R). Sem WebGL nada acontece e o orb 2D da
// v5 continua visivel: ele e o fallback leve.

const PARTICLES = 8000;

const STATE_COLORS = {
  idle: [[0.0, 0.85, 1.0], [0.05, 0.35, 0.9]],
  listening: [[0.3, 1.0, 0.75], [0.0, 0.7, 1.0]],
  thinking: [[1.0, 0.75, 0.2], [0.0, 0.6, 1.0]],
  speaking: [[0.55, 0.95, 1.0], [1.0, 0.72, 0.2]],
};

// WebGL por software (sem GPU/driver) desenha 8 mil particulas a poucos
// quadros por segundo e rouba a thread principal da interface inteira.
// failIfMajorPerformanceCaveat recusa esse caso; localStorage v6_orb=force
// ignora a checagem (diagnostico/testes).
const FORCE = () => localStorage.getItem('v6_orb') === 'force';
// O 3D so e desligado se deixar a interface MAIS lenta do que a v5 ja era:
// em maquina sem GPU o orb 2D da v5 e que pesa, e o 3D (com o 2D pausado)
// costuma sair mais leve. Abaixo de SMOOTH_MS nada e desligado.
const SMOOTH_MS = 34;         // ~30 fps: bom o bastante, nao compara
const WORSE_FACTOR = 1.15;    // 3D 15% mais lento que a linha de base = desliga
const PROBE_WARMUP_MS = 1200; // ignora o aquecimento (compilar shader, 1o upload)
const PROBE_WINDOW_MS = 2500; // decide depois desta janela

/* global al, tal, t, cxO, W, H */
// Com o 3D ativo, o orb 2D da v5 (escondido) nao precisa ser desenhado: e a
// parte mais cara do loop do app.js. Fica so a atualizacao da amplitude, com
// a mesma formula do drawOrb(), porque aneis e efeitos usam 'al'.
let originalDrawOrb = null;
function pause2dOrb() {
  if (typeof window.drawOrb !== 'function' || originalDrawOrb) return;
  originalDrawOrb = window.drawOrb;
  try { cxO.clearRect(0, 0, W, H); } catch { /* canvas 2D ainda nao existe */ }
  window.drawOrb = function drawOrbAmplitudeOnly() {
    try {
      const m = getMic();
      const ttsLvl = (window.JarvisTTS && window.JarvisTTS.estaFalando()) ? window.JarvisTTS.nivelTTS() : 0;
      tal = m > 0.01 ? m : (ttsLvl > 0.004 ? ttsLvl : (speaking ? 0.16 + Math.sin(t * 18) * 0.22 : 0));
      al += (tal - al) * 0.082;
    } catch { /* app.js sem essas variaveis: nada a atualizar */ }
  };
}
function resume2dOrb() {
  if (originalDrawOrb) { window.drawOrb = originalDrawOrb; originalDrawOrb = null; }
}

function webglAvailable() {
  try {
    if (!window.WebGLRenderingContext) return false;
    const opts = { failIfMajorPerformanceCaveat: !FORCE() };
    const c = document.createElement('canvas');
    return !!(c.getContext('webgl2', opts) || c.getContext('webgl', opts));
  } catch { return false; }
}

// Le uma variavel global do app.js (let/const de script classico ficam no
// escopo global lexico, que modulos enxergam) sem quebrar se nao existir.
function readGlobal(fn, fallback) {
  try { return fn(); } catch { return fallback; }
}

/* global speaking, isRecording, _elTimer, getMic, CX, CY, R */
function currentState() {
  const tts = window.JarvisTTS;
  const ttsTalking = !!(tts && tts.estaFalando && tts.estaFalando());
  if (ttsTalking || readGlobal(() => speaking, false)) return 'speaking';
  if (readGlobal(() => _elTimer, null) !== null) return 'thinking';
  if (readGlobal(() => isRecording, false)) return 'listening';
  return 'idle';
}

function currentAmplitude(state) {
  const tts = window.JarvisTTS;
  if (state === 'speaking' && tts && tts.nivelTTS) return Math.min(1, tts.nivelTTS() * 2.2);
  const mic = readGlobal(() => getMic(), 0);
  return Math.min(1, mic || 0);
}

function geometry(THREE) {
  const pos = new Float32Array(PARTICLES * 3);
  const seed = new Float32Array(PARTICLES);
  // distribuicao de Fibonacci na esfera: densidade uniforme, sem polos cheios
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < PARTICLES; i++) {
    const y = 1 - (i / (PARTICLES - 1)) * 2;
    const r = Math.sqrt(1 - y * y);
    const th = golden * i;
    // 15% das particulas ficam no miolo, para dar volume
    const shell = i % 7 === 0 ? 0.35 + Math.random() * 0.55 : 1;
    pos[i * 3] = Math.cos(th) * r * shell;
    pos[i * 3 + 1] = y * shell;
    pos[i * 3 + 2] = Math.sin(th) * r * shell;
    seed[i] = Math.random();
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  g.setAttribute('seed', new THREE.BufferAttribute(seed, 1));
  return g;
}

const vertexShader = `
  uniform float uTime, uAmp, uRadius, uPixel, uBusy;
  attribute float seed;
  varying float vSeed, vDepth;
  void main() {
    vec3 p = position;
    float wave = sin(p.y * 6.0 + uTime * 1.6 + seed * 6.28) * 0.5
               + sin(p.x * 9.0 - uTime * 2.3) * 0.3
               + sin(p.z * 7.0 + uTime * 1.1) * 0.2;
    float swell = 1.0 + wave * (0.025 + uAmp * 0.22) + uBusy * 0.03 * sin(uTime * 5.0 + seed * 12.0);
    vec4 mv = modelViewMatrix * vec4(p * swell * uRadius, 1.0);
    vSeed = seed;
    vDepth = clamp((p.z * 0.5 + 0.5), 0.0, 1.0);
    gl_Position = projectionMatrix * mv;
    gl_PointSize = uPixel * (1.1 + seed * 1.6 + uAmp * 2.2) * (0.55 + vDepth * 0.7);
  }`;

const fragmentShader = `
  uniform vec3 uColorA, uColorB;
  uniform float uAmp;
  varying float vSeed, vDepth;
  void main() {
    vec2 c = gl_PointCoord - 0.5;
    float d = length(c);
    if (d > 0.5) discard;
    float glow = smoothstep(0.5, 0.0, d);
    vec3 col = mix(uColorA, uColorB, smoothstep(0.2, 0.9, vSeed));
    float alpha = glow * (0.25 + vDepth * 0.55 + uAmp * 0.25);
    gl_FragColor = vec4(col, alpha);
  }`;

// Tempo medio de quadro da pagina como esta (linha de base da v5).
function measureFrames(ms) {
  return new Promise((resolve) => {
    let n = 0; const t0 = performance.now();
    function f(now) {
      n++;
      if (now - t0 < ms) requestAnimationFrame(f);
      else resolve(n > 1 ? (now - t0) / n : Infinity);
    }
    requestAnimationFrame(f);
  });
}

export async function start() {
  if (!webglAvailable()) return false;
  const baseline = FORCE() ? 0 : await measureFrames(1000);
  const { THREE } = await import('/static/vendor/modules/three.js');

  const scene = document.getElementById('scene') || document.body;
  const canvas = document.createElement('canvas');
  canvas.id = 'v6-orb';
  scene.appendChild(canvas);

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas, alpha: true, antialias: false, powerPreference: 'low-power',
      failIfMajorPerformanceCaveat: !FORCE(),
    });
  } catch (e) {
    canvas.remove();
    return false; // contexto recusado: fica o orb 2D
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));

  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, -2000, 2000);
  const sceneGl = new THREE.Scene();
  const uniforms = {
    uTime: { value: 0 }, uAmp: { value: 0 }, uRadius: { value: 100 },
    uPixel: { value: 1.6 * Math.min(window.devicePixelRatio || 1, 2) }, uBusy: { value: 0 },
    uColorA: { value: new THREE.Color(...STATE_COLORS.idle[0]) },
    uColorB: { value: new THREE.Color(...STATE_COLORS.idle[1]) },
  };
  const points = new THREE.Points(geometry(THREE), new THREE.ShaderMaterial({
    uniforms, vertexShader, fragmentShader,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  }));
  sceneGl.add(points);

  function layout() {
    const w = window.innerWidth; const h = window.innerHeight;
    renderer.setSize(w, h, false);
    camera.left = -w / 2; camera.right = w / 2; camera.top = h / 2; camera.bottom = -h / 2;
    camera.updateProjectionMatrix();
  }
  layout();
  window.addEventListener('resize', layout);
  document.documentElement.dataset.v6Orb = '3d';
  pause2dOrb();

  const targetA = new THREE.Color(); const targetB = new THREE.Color();
  let amp = 0; let last = performance.now(); let looping = false; let stopped = false;
  const probeStart = performance.now(); let probeFrames = 0; let probeMs = 0; let probing = !FORCE();

  // Volta para o orb 2D da v5 e libera a GPU.
  function fallback(reason) {
    stopped = true;
    console.info('[v6] orb 3D desligado:', reason);
    renderer.dispose();
    canvas.remove();
    resume2dOrb();
    document.documentElement.dataset.v6Orb = '2d';
  }

  // Nao desenha com a aba escondida nem com uma pagina da v6 cobrindo o orb.
  const covered = () => document.hidden || !!document.getElementById('v6-page')?.classList.contains('show');
  function kick() {
    if (stopped || looping || covered()) return;
    looping = true; last = performance.now(); requestAnimationFrame(frame);
  }
  document.addEventListener('visibilitychange', kick);
  window.addEventListener('hashchange', () => setTimeout(kick, 50));

  function frame(now) {
    if (stopped || covered()) { looping = false; return; }
    const rawMs = now - last;
    const dt = Math.min(0.05, rawMs / 1000); last = now;
    if (probing) {
      const elapsed = now - probeStart;
      if (elapsed > PROBE_WARMUP_MS) { probeFrames++; probeMs += rawMs; }
      if (elapsed > PROBE_WARMUP_MS + PROBE_WINDOW_MS) {
        probing = false;
        const avg = probeFrames ? probeMs / probeFrames : Infinity;
        if (avg > SMOOTH_MS && avg > baseline * WORSE_FACTOR) {
          fallback(`3D ${Math.round(avg)} ms/quadro vs ${Math.round(baseline)} ms sem ele`);
          looping = false;
          return;
        }
      }
    }
    const st = currentState();
    const a = currentAmplitude(st);
    amp += (a - amp) * Math.min(1, dt * 9);

    const [ca, cb] = STATE_COLORS[st];
    targetA.setRGB(...ca); targetB.setRGB(...cb);
    uniforms.uColorA.value.lerp(targetA, Math.min(1, dt * 4));
    uniforms.uColorB.value.lerp(targetB, Math.min(1, dt * 4));
    uniforms.uBusy.value += ((st === 'thinking' ? 1 : 0) - uniforms.uBusy.value) * Math.min(1, dt * 3);
    uniforms.uTime.value += dt;
    uniforms.uAmp.value = amp;

    // mesmo centro e raio do orb 2D da v5
    const w = window.innerWidth; const h = window.innerHeight;
    const cx = readGlobal(() => CX, w / 2); const cy = readGlobal(() => CY, h / 2);
    const r = readGlobal(() => R, Math.min(w, h) * 0.18);
    points.position.set(cx - w / 2, h / 2 - cy, 0);
    uniforms.uRadius.value = r * 0.92;
    points.rotation.y += dt * (0.12 + amp * 0.9 + uniforms.uBusy.value * 0.6);
    points.rotation.x = Math.sin(uniforms.uTime.value * 0.2) * 0.25;

    renderer.render(sceneGl, camera);
    canvas.dataset.state = st;
    requestAnimationFrame(frame);
  }
  kick();
  window.JarvisOrb3D = { state: currentState, active: () => !stopped, baselineMs: baseline };
  return true;
}
