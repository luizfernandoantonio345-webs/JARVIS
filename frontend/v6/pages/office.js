// Escritorio 3D (FEATURE_OFFICE3D): cada agente numa mesa, animado pelo que
// esta fazendo agora (topico "office" do /ws/v6). three.js so carrega aqui.
// Sem WebGL: cartoes 2D com o mesmo estado.
import { api, esc, fmtTime } from '../api.js';
import * as events from '../events.js';

const COLOR = { idle: '#3a4a55', thinking: '#00e5ff', working: '#38d39f', waiting: '#ffb020', meeting: '#c08bff', error: '#ff2a4a' };
const PALETTE = ['#4fc3f7', '#ff8a65', '#aed581', '#ba68c8', '#ffd54f', '#4db6ac', '#f06292', '#90a4ae', '#7986cb', '#e57373'];

function hue(id) { let h = 0; for (const c of id) h = (h * 31 + c.charCodeAt(0)) >>> 0; return PALETTE[h % PALETTE.length]; }
function webglOk() {
  if (localStorage.getItem('v6_office') === '2d') return false;
  try {
    const c = document.createElement('canvas');
    return !!(c.getContext('webgl2', { failIfMajorPerformanceCaveat: localStorage.getItem('v6_office') !== '3d' })
      || c.getContext('webgl', { failIfMajorPerformanceCaveat: localStorage.getItem('v6_office') !== '3d' }));
  } catch { return false; }
}

export async function mount(el, ctx) {
  let alive = true;
  const agents = new Map(); // id -> estado do backend
  el.style.padding = '0';
  el.innerHTML = `
    <div id="of-wrap" style="position:absolute;inset:0;overflow:hidden;background:radial-gradient(ellipse at 50% 30%,#06202a,#000 70%)">
      <div id="of-view" style="position:absolute;inset:0"></div>
      <div id="of-labels" style="position:absolute;inset:0;pointer-events:none;overflow:hidden"></div>
      <aside class="v6-card" id="of-feed" style="position:absolute;left:10px;bottom:10px;width:min(340px,50%);max-height:28%;overflow:auto;background:rgba(0,10,16,.85)">
        <h2>Atividade</h2><ul class="v6-list" id="of-feed-list" style="font-size:11px"><li class="v6-muted">Esperando os agentes…</li></ul></aside>
      <aside class="v6-card" id="of-info" style="position:absolute;top:10px;right:10px;width:320px;max-height:calc(100% - 20px);overflow:auto;background:rgba(0,10,16,.9);display:none"></aside>
      <p class="v6-muted" id="of-mode" style="position:absolute;top:8px;left:12px;font-size:11px"></p>
    </div>`;
  const $ = (s) => el.querySelector(s);
  const view = $('#of-view'); const labels = $('#of-labels');

  // ── painel de detalhes ───────────────────────────────────────────────────
  async function openInfo(id) {
    let d;
    try { d = await api(`/api/office/agents/${encodeURIComponent(id)}`); } catch (e) { return; }
    if (!alive) return;
    const box = $('#of-info');
    box.innerHTML = `<div class="v6-row"><h2 style="margin:0;flex:1">${esc(d.nome)}</h2><button class="v6-close" type="button" aria-label="Fechar">✕</button></div>
      <p class="v6-muted" style="margin:4px 0 8px">${esc(d.descricao || '')}</p>
      <dl class="v6-kv"><dt>Estado</dt><dd><span style="color:${COLOR[d.status] || '#fff'}">●</span> ${esc(d.status_pt)} desde ${fmtTime(d.desde)}</dd>
      <dt>Tarefa</dt><dd>${esc(d.tarefa || '—')}</dd><dt>Ferramenta</dt><dd>${esc(d.ferramenta || '—')}</dd>
      <dt>Concluídas</dt><dd>${d.concluidas}</dd><dt>Ferramentas usadas</dt><dd>${d.ferramentas_usadas}</dd><dt>Erros</dt><dd>${d.erros}</dd></dl>
      <h3 style="margin-top:12px">Últimos eventos</h3>
      <ul class="v6-list" style="font-size:11px">${d.atividade.map((a) => `<li><span class="v6-muted">${new Date(a.ts * 1000).toLocaleTimeString('pt-BR')}</span>
        <span class="v6-grow">${esc(a.kind)}${a.ferramenta ? ' · ' + esc(a.ferramenta) : ''}${a.texto ? ' — ' + esc(a.texto.slice(0, 90)) : ''}</span></li>`).join('') || '<li class="v6-muted">Nada ainda.</li>'}</ul>`;
    box.style.display = 'block';
    box.dataset.id = id;
    box.querySelector('.v6-close').addEventListener('click', () => { box.style.display = 'none'; box.dataset.id = ''; });
  }

  function pushFeed(a, kind) {
    const ul = $('#of-feed-list');
    if (ul.firstElementChild?.classList.contains('v6-muted')) ul.innerHTML = '';
    const li = document.createElement('li');
    li.innerHTML = `<span style="color:${COLOR[a.status]}">●</span><span class="v6-grow"><b>${esc(a.nome)}</b> ${esc(a.status_pt)}${a.ferramenta ? ' · ' + esc(a.ferramenta) : ''}${a.tarefa && kind !== 'decay' ? ' — ' + esc(a.tarefa.slice(0, 70)) : ''}</span><span class="v6-muted">${new Date().toLocaleTimeString('pt-BR')}</span>`;
    ul.prepend(li);
    while (ul.children.length > 30) ul.lastElementChild.remove();
  }

  // ── renderizador 2D ──────────────────────────────────────────────────────
  function start2d() {
    view.style.overflow = 'auto';
    const draw = () => {
      view.innerHTML = `<div class="v6-grid" style="padding:40px 16px 16px;grid-template-columns:repeat(auto-fill,minmax(200px,1fr))">${[...agents.values()].map((a) => `
        <button type="button" class="v6-card" data-agent="${esc(a.id)}" style="text-align:left;cursor:pointer;border-color:${COLOR[a.status]}">
          <div class="v6-row"><span style="color:${COLOR[a.status]}">●</span><b style="flex:1">${esc(a.nome)}</b></div>
          <p style="margin-top:6px">${esc(a.status_pt)}${a.ferramenta ? ' · ' + esc(a.ferramenta) : ''}</p>
          <p class="v6-muted" style="font-size:11px;margin-top:4px">${esc((a.tarefa || '').slice(0, 80))}</p></button>`).join('')}</div>`;
    };
    view.addEventListener('click', (e) => { const b = e.target.closest('[data-agent]'); if (b) openInfo(b.dataset.agent); });
    return { layout: draw, update: draw, destroy() { view.innerHTML = ''; } };
  }

  // ── renderizador 3D ──────────────────────────────────────────────────────
  async function start3d() {
    const { THREE, OrbitControls } = await import('/static/vendor/modules/three.js');
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
    renderer.setPixelRatio(Math.min(2, devicePixelRatio));
    renderer.setSize(view.clientWidth, view.clientHeight);
    view.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    scene.fog = new THREE.Fog(0x000000, 18, 40);
    const camera = new THREE.PerspectiveCamera(45, view.clientWidth / view.clientHeight, 0.1, 100);
    camera.position.set(0, 9, 13);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true; controls.maxPolarAngle = Math.PI * 0.47; controls.minDistance = 5; controls.maxDistance = 28;
    controls.autoRotate = true; controls.autoRotateSpeed = 0.35;
    scene.add(new THREE.HemisphereLight(0x9fe8ff, 0x050a10, 0.9));
    const sun = new THREE.DirectionalLight(0xffffff, 0.8); sun.position.set(5, 10, 6); scene.add(sun);
    const floor = new THREE.Mesh(new THREE.CircleGeometry(16, 64), new THREE.MeshStandardMaterial({ color: 0x061018, roughness: 0.9 }));
    floor.rotation.x = -Math.PI / 2; scene.add(floor);
    const grid = new THREE.GridHelper(32, 32, 0x00e5ff, 0x00e5ff);
    grid.material.transparent = true; grid.material.opacity = 0.08; scene.add(grid);

    const disposables = [floor.geometry, floor.material, grid.geometry, grid.material];
    const geo = {
      desk: new THREE.BoxGeometry(1.7, 0.08, 0.9), leg: new THREE.BoxGeometry(0.06, 0.72, 0.06),
      screen: new THREE.BoxGeometry(0.95, 0.56, 0.05), body: new THREE.CapsuleGeometry(0.26, 0.5, 4, 12),
      head: new THREE.SphereGeometry(0.22, 20, 16), light: new THREE.SphereGeometry(0.08, 12, 8),
      ring: new THREE.RingGeometry(0.55, 0.68, 40), chair: new THREE.BoxGeometry(0.6, 0.08, 0.6),
    };
    Object.values(geo).forEach((g) => disposables.push(g));
    const deskMat = new THREE.MeshStandardMaterial({ color: 0x1b2a33, roughness: 0.6, metalness: 0.3 });
    const legMat = new THREE.MeshStandardMaterial({ color: 0x0d151a });
    disposables.push(deskMat, legMat);
    const nodes = new Map(); // id -> {group, body, head, light, ring, screenMat, label}
    const pickables = [];

    function build(a) {
      const g = new THREE.Group();
      const desk = new THREE.Mesh(geo.desk, deskMat); desk.position.y = 0.76; g.add(desk);
      for (const [x, z] of [[-0.78, -0.38], [0.78, -0.38], [-0.78, 0.38], [0.78, 0.38]]) {
        const l = new THREE.Mesh(geo.leg, legMat); l.position.set(x, 0.36, z); g.add(l);
      }
      const screenMat = new THREE.MeshStandardMaterial({ color: 0x02080c, emissive: new THREE.Color(COLOR.idle), emissiveIntensity: 0.4 });
      const screen = new THREE.Mesh(geo.screen, screenMat); screen.position.set(0, 1.1, -0.25); g.add(screen);
      const chair = new THREE.Mesh(geo.chair, legMat); chair.position.set(0, 0.45, 0.85); g.add(chair);
      const bodyMat = new THREE.MeshStandardMaterial({ color: new THREE.Color(hue(a.id)), roughness: 0.5 });
      const body = new THREE.Mesh(geo.body, bodyMat); body.position.set(0, 0.95, 0.85); g.add(body);
      const head = new THREE.Mesh(geo.head, bodyMat); head.position.set(0, 1.55, 0.85); g.add(head);
      const lightMat = new THREE.MeshBasicMaterial({ color: new THREE.Color(COLOR.idle) });
      const light = new THREE.Mesh(geo.light, lightMat); light.position.set(0, 1.95, 0.85); g.add(light);
      const ringMat = new THREE.MeshBasicMaterial({ color: new THREE.Color(COLOR.idle), transparent: true, opacity: 0.5, side: THREE.DoubleSide });
      const ring = new THREE.Mesh(geo.ring, ringMat); ring.rotation.x = -Math.PI / 2; ring.position.set(0, 0.01, 0.85); g.add(ring);
      disposables.push(screenMat, bodyMat, lightMat, ringMat);
      for (const m of [body, head, desk, screen]) { m.userData.agent = a.id; pickables.push(m); }
      const label = document.createElement('div');
      label.style.cssText = 'position:absolute;transform:translate(-50%,-100%);font:11px var(--f,monospace);color:#cfefff;text-align:center;white-space:nowrap;text-shadow:0 0 4px #000';
      labels.appendChild(label);
      scene.add(g);
      return { group: g, body, head, light, ring, screenMat, label, seed: Math.random() * 10 };
    }

    function layout() {
      for (const a of agents.values()) if (!nodes.has(a.id)) nodes.set(a.id, build(a));
      const ids = [...agents.keys()];
      const cols = Math.ceil(Math.sqrt(ids.length)); const rows = Math.ceil(ids.length / cols);
      ids.forEach((id, i) => {
        const n = nodes.get(id);
        const c = i % cols; const r = Math.floor(i / cols);
        n.group.position.set((c - (cols - 1) / 2) * 3.3, 0, (r - (rows - 1) / 2) * 3.2);
      });
      update();
    }

    function update() {
      for (const [id, n] of nodes) {
        const a = agents.get(id); if (!a) continue;
        const col = new THREE.Color(COLOR[a.status] || COLOR.idle);
        n.light.material.color.copy(col); n.ring.material.color.copy(col);
        n.screenMat.emissive.copy(a.status === 'idle' ? new THREE.Color(0x0a2030) : col);
        n.label.innerHTML = `<b>${esc(a.nome)}</b><br><span style="color:${COLOR[a.status]}">${esc(a.status_pt)}${a.ferramenta ? ' · ' + esc(a.ferramenta) : ''}</span>`;
      }
    }

    const ray = new THREE.Raycaster(); const mouse = new THREE.Vector2();
    let downAt = null;
    renderer.domElement.addEventListener('pointerdown', (e) => { downAt = [e.clientX, e.clientY]; });
    renderer.domElement.addEventListener('pointerup', (e) => {
      if (!downAt || Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]) > 5) return; // foi arrasto
      const r = renderer.domElement.getBoundingClientRect();
      mouse.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(mouse, camera);
      const hit = ray.intersectObjects(pickables, false)[0];
      if (hit) { controls.autoRotate = false; openInfo(hit.object.userData.agent); }
    });

    const v = new THREE.Vector3(); const t0 = performance.now();
    let raf = 0; let last = 0;
    function frame(t) {
      raf = requestAnimationFrame(frame);
      if (t - last < 33) return; // ~30 fps e suficiente
      last = t;
      const time = (t - t0) / 1000;
      controls.update();
      for (const [id, n] of nodes) {
        const a = agents.get(id); if (!a) continue;
        const s = a.status; const k = time + n.seed;
        n.body.position.y = 0.95 + (s === 'working' ? Math.abs(Math.sin(k * 9)) * 0.03 : 0);
        n.head.rotation.y = s === 'thinking' ? Math.sin(k * 1.5) * 0.6 : s === 'meeting' ? Math.atan2(-n.group.position.x, -n.group.position.z) : 0;
        n.screenMat.emissiveIntensity = s === 'working' ? 0.6 + Math.sin(k * 6) * 0.3 : s === 'idle' ? 0.25 : 0.5;
        n.light.visible = !((s === 'waiting' || s === 'error') && Math.sin(k * 8) < 0);
        n.ring.material.opacity = s === 'idle' ? 0.15 : 0.35 + Math.sin(k * 3) * 0.25;
        n.ring.scale.setScalar(s === 'idle' ? 1 : 1 + Math.sin(k * 3) * 0.08);
        n.head.getWorldPosition(v); v.y += 0.55; v.project(camera);
        const vis = v.z < 1;
        n.label.style.display = vis ? 'block' : 'none';
        if (vis) n.label.style.left = `${(v.x * 0.5 + 0.5) * view.clientWidth}px`, n.label.style.top = `${(-v.y * 0.5 + 0.5) * view.clientHeight}px`;
      }
      renderer.render(scene, camera);
    }
    raf = requestAnimationFrame(frame);
    const onVis = () => { cancelAnimationFrame(raf); if (!document.hidden) raf = requestAnimationFrame(frame); };
    document.addEventListener('visibilitychange', onVis);
    const ro = new ResizeObserver(() => {
      renderer.setSize(view.clientWidth, view.clientHeight);
      camera.aspect = view.clientWidth / Math.max(1, view.clientHeight); camera.updateProjectionMatrix();
    });
    ro.observe(view);
    return {
      layout, update,
      destroy() {
        cancelAnimationFrame(raf); ro.disconnect(); document.removeEventListener('visibilitychange', onVis);
        controls.dispose(); disposables.forEach((d) => d.dispose()); renderer.dispose();
        renderer.forceContextLoss && renderer.forceContextLoss();
        view.innerHTML = ''; labels.innerHTML = '';
      },
    };
  }

  // ── inicio ───────────────────────────────────────────────────────────────
  let R = null;
  if (webglOk()) {
    try { R = await start3d(); } catch (e) { console.warn('[v6] escritório 3D indisponível', e); }
  }
  const is3d = !!R;
  if (!R) R = start2d();
  if (!alive) { R.destroy(); return {}; }
  $('#of-mode').innerHTML = `${is3d ? 'Arraste para girar · clique num agente' : 'Modo 2D'} · <a href="#" id="of-toggle">${is3d ? 'usar 2D' : 'tentar 3D'}</a>`;
  $('#of-toggle').addEventListener('click', (e) => {
    e.preventDefault(); localStorage.setItem('v6_office', is3d ? '2d' : '3d');
    ctx.navigate('home'); setTimeout(() => ctx.navigate('office'), 50);
  });

  try {
    const d = await api('/api/office/agents');
    d.agents.forEach((a) => agents.set(a.id, a));
    const recent = await api('/api/office/activity?limit=10');
    recent.reverse().forEach((x) => { const a = agents.get(x.agent); if (a) pushFeed({ ...a, status: x.status, ferramenta: x.ferramenta, tarefa: x.texto }, x.kind); });
  } catch (e) {
    $('#of-feed-list').innerHTML = `<li class="v6-error">${esc(e.message)}</li>`;
  }
  if (!alive) { R.destroy(); return {}; }
  R.layout();

  const off = events.on('office', (msg) => {
    if (msg.type !== 'office.agent' || !msg.data) return;
    const a = msg.data; const isNew = !agents.has(a.id);
    agents.set(a.id, a);
    if (isNew) R.layout(); else R.update();
    pushFeed(a, 'event');
    if ($('#of-info').dataset.id === a.id) openInfo(a.id);
  });

  return {
    unmount() {
      alive = false; off(); R.destroy(); el.style.padding = '';
    },
  };
}
