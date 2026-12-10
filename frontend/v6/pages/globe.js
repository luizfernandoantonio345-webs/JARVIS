// Globo (FEATURE_GLOBE): camadas de dados publicos num globo 3D (globe.gl,
// carregado sob demanda) com fallback 2D. Todo dado vem de /api/globe/*
// (o backend faz o proxy, cache e falha silenciosa). Nenhuma chave aqui.
import { api, esc, toast, fmtTime } from '../api.js';

const TEXTURE = '/static/vendor/modules/earth-dark.jpg';
const REFRESH_S = { earthquakes: 120, flights: 120, disasters: 900, fires: 1800, weather: 1800, satellites: 21600, radio: 21600 };
const SIZE = {
  earthquakes: (v) => 0.15 + Math.max(0, v - 2) * 0.12,
  fires: (v) => 0.12 + Math.min(1, Math.log10(v + 1) / 3) * 0.5,
  disasters: (v) => 0.35 + v * 0.15,
  flights: () => 0.07, satellites: () => 0.22, weather: () => 0.18, radio: () => 0.1,
  poi: () => 0.06, streetview: () => 0.05, webcams: () => 0.08,
};
const ALT = { earthquakes: (v) => 0.01 + Math.max(0, v - 2) * 0.012, flights: () => 0.012 };
const KEYS_PT = {
  magnitude: 'Magnitude', profundidade_km: 'Profundidade (km)', local: 'Local', quando: 'Quando', tsunami: 'Tsunami',
  alerta: 'Alerta USGS', focos: 'Focos', potencia_max_mw: 'Potência máx. (MW)', potencia_total_mw: 'Potência total (MW)',
  grade: 'Agregação', tipo: 'Tipo', nivel: 'Nível', pais: 'País', severidade: 'Severidade', desde: 'Desde', atual: 'Em curso',
  voo: 'Voo', pais_de_registro: 'País de registro', altitude_m: 'Altitude (m)', velocidade_kmh: 'Velocidade (km/h)',
  rumo: 'Rumo (°)', nome: 'Nome', norad: 'NORAD', grupo: 'Grupo', cidade: 'Cidade', temperatura_c: 'Temperatura (°C)',
  condicao: 'Condição', vento_kmh: 'Vento (km/h)', umidade: 'Umidade (%)', generos: 'Gêneros', codec: 'Formato',
  bitrate: 'kbps', telefone: 'Telefone', endereco: 'Endereço', horario: 'Horário', titulo: 'Título', data: 'Data',
};
const TIME_KEYS = new Set(['quando', 'desde', 'data']);
const httpUrl = (u) => typeof u === 'string' && /^https?:\/\//i.test(u);

function hasGoodWebGL() {
  if (localStorage.getItem('v6_globe') === '2d') return false;
  if (localStorage.getItem('v6_globe') === '3d') return true;
  try {
    const c = document.createElement('canvas');
    return !!(c.getContext('webgl2', { failIfMajorPerformanceCaveat: true }) || c.getContext('webgl', { failIfMajorPerformanceCaveat: true }));
  } catch { return false; }
}

export async function mount(el, ctx) {
  let alive = true;
  const state = { catalog: [], poiTipos: {}, on: new Set(), params: {}, data: {}, timers: {}, focus: null, picked: null };
  el.style.padding = '0';
  el.innerHTML = `
    <div id="gl-wrap" style="position:absolute;inset:0;overflow:hidden;background:#000">
      <div id="gl-view" style="position:absolute;inset:0"></div>
      <aside class="v6-card" id="gl-panel" style="position:absolute;top:10px;left:10px;width:270px;max-height:calc(100% - 20px);overflow:auto;background:rgba(0,10,16,.88)">
        <form id="gl-search" class="v6-row"><input class="v6-input" name="q" placeholder="Lugar ou CEP" aria-label="Buscar lugar ou CEP" style="flex:1;min-width:0"><button class="v6-btn small">Ir</button></form>
        <div id="gl-layers" style="margin-top:10px"></div>
        <p class="v6-muted" id="gl-mode" style="margin-top:10px;font-size:11px"></p>
      </aside>
      <aside class="v6-card" id="gl-info" style="position:absolute;top:10px;right:10px;width:300px;max-height:calc(100% - 20px);overflow:auto;background:rgba(0,10,16,.9);display:none"></aside>
      <p id="gl-attr" class="v6-muted" style="position:absolute;left:10px;bottom:6px;font-size:10px;max-width:70%"></p>
    </div>`;
  const $ = (s) => el.querySelector(s);
  const view = $('#gl-view');

  // ── renderizador: 3D (globe.gl) ou 2D (canvas) ──────────────────────────
  let r3d = null; let r2d = null;
  async function start3d() {
    const G = await import('/static/vendor/modules/globe.js');
    const g = G.Globe({ rendererConfig: { antialias: true, powerPreference: 'high-performance' } })(view)
      .globeImageUrl(TEXTURE).backgroundColor('rgba(0,0,0,0)').showAtmosphere(true).atmosphereColor('#00e5ff')
      .atmosphereAltitude(0.15).width(view.clientWidth).height(view.clientHeight)
      .pointsMerge(true).pointLat('lat').pointLng('lon').pointColor('color').pointRadius('size').pointAltitude('alt')
      .pointsTransitionDuration(0)
      .ringsData([]).ringLat('lat').ringLng('lon').ringColor(() => (t) => `rgba(255,107,53,${1 - t})`)
      .ringMaxRadius('r').ringPropagationSpeed(2).ringRepeatPeriod(1400)
      .labelsData([]).labelLat('lat').labelLng('lon').labelText('text').labelSize(1.1).labelDotRadius(0.3)
      .labelColor(() => 'rgba(56,211,159,.95)').labelResolution(2)
      // satelites flutuam na altitude orbital (particulas), nao saem do chao
      .particlesData([]).particlesList((grp) => grp.pts).particleLat('lat').particleLng('lon')
      .particleAltitude('alt').particlesColor((grp) => grp.color).particlesSize(() => 3).particlesSizeAttenuation(false)
      .onGlobeClick(({ lat, lng }) => pick(lat, lng));
    g.controls().autoRotate = true;
    g.controls().autoRotateSpeed = 0.25;
    g.pointOfView({ lat: -15, lng: -50, altitude: 2.4 });
    return {
      g, G,
      draw(points, labels, rings, floating) {
        g.pointsData(points); g.labelsData(labels); g.ringsData(rings);
        g.particlesData(floating.length ? [{ pts: floating, color: floating[0].color }] : []);
      },
      fly(lat, lon) { g.controls().autoRotate = false; g.pointOfView({ lat, lng: lon, altitude: 1.1 }, 1500); },
      zoomDeg() { return Math.max(0.6, g.pointOfView().altitude * 2.2); },
      resize() { g.width(view.clientWidth).height(view.clientHeight); },
      pause() { g.pauseAnimation(); }, resume() { g.resumeAnimation(); },
      destroy() { try { g.pauseAnimation(); g._destructor && g._destructor(); g.renderer().dispose(); } catch { /* ja liberado */ } view.innerHTML = ''; },
    };
  }

  function start2d() {
    const cv = document.createElement('canvas');
    cv.style.cssText = 'width:100%;height:100%;display:block;cursor:crosshair';
    view.appendChild(cv);
    const img = new Image(); img.src = TEXTURE;
    let pts = []; let lbls = []; let center = null;
    const proj = (lat, lon, w, h) => [((lon + 180) / 360) * w, ((90 - lat) / 180) * h];
    function paint() {
      const w = cv.width = view.clientWidth * devicePixelRatio; const h = cv.height = view.clientHeight * devicePixelRatio;
      const c = cv.getContext('2d');
      c.fillStyle = '#000'; c.fillRect(0, 0, w, h);
      if (img.complete && img.naturalWidth) { c.globalAlpha = 0.9; c.drawImage(img, 0, 0, w, h); c.globalAlpha = 1; }
      c.strokeStyle = 'rgba(0,229,255,.12)';
      for (let lon = -180; lon <= 180; lon += 30) { const [x] = proj(0, lon, w, h); c.beginPath(); c.moveTo(x, 0); c.lineTo(x, h); c.stroke(); }
      for (let lat = -60; lat <= 60; lat += 30) { const [, y] = proj(lat, 0, w, h); c.beginPath(); c.moveTo(0, y); c.lineTo(w, y); c.stroke(); }
      for (const p of pts) {
        const [x, y] = proj(p.lat, p.lon, w, h);
        c.fillStyle = p.color; c.beginPath(); c.arc(x, y, Math.max(1.5, p.size * 6 * devicePixelRatio), 0, 7); c.fill();
      }
      c.fillStyle = 'rgba(56,211,159,.95)'; c.font = `${10 * devicePixelRatio}px monospace`;
      for (const l of lbls) { const [x, y] = proj(l.lat, l.lon, w, h); c.fillText(l.text, x + 4, y - 4); }
      if (center) {
        const [x, y] = proj(center.lat, center.lon, w, h);
        c.strokeStyle = '#ff6b35'; c.lineWidth = 2; c.beginPath(); c.arc(x, y, 10 * devicePixelRatio, 0, 7); c.stroke();
      }
    }
    img.onload = paint;
    cv.addEventListener('click', (e) => {
      const r = cv.getBoundingClientRect();
      pick(90 - ((e.clientY - r.top) / r.height) * 180, ((e.clientX - r.left) / r.width) * 360 - 180);
    });
    return {
      G: null,
      draw(p, l, _r, floating) { pts = [...p, ...floating]; lbls = l; paint(); },
      fly(lat, lon) { center = { lat, lon }; paint(); },
      zoomDeg() { return 3; }, resize: paint, pause() {}, resume() {}, destroy() { view.innerHTML = ''; },
    };
  }

  let R;
  if (hasGoodWebGL()) {
    try { r3d = await start3d(); R = r3d; } catch (e) { console.warn('[v6] globo 3D indisponível', e); }
  }
  if (!R) { r2d = start2d(); R = r2d; }
  $('#gl-mode').innerHTML = `${R === r3d ? 'Globo 3D' : 'Mapa 2D (sem aceleração 3D)'} · <a href="#" id="gl-toggle">${R === r3d ? 'usar 2D' : 'tentar 3D'}</a>`;
  $('#gl-toggle').addEventListener('click', (e) => {
    e.preventDefault();
    localStorage.setItem('v6_globe', R === r3d ? '2d' : '3d');
    ctx.navigate('home'); setTimeout(() => ctx.navigate('globe'), 50);
  });
  if (!alive) { R.destroy(); return {}; }

  // ── desenho ──────────────────────────────────────────────────────────────
  let satTimer = null;
  function satPositions(items) {
    const G = R.G;
    if (!G) return [];
    const now = new Date(); const gmst = G.gstime(now);
    const out = [];
    for (const it of items) {
      try {
        it._rec = it._rec || G.twoline2satrec(it.tle[0], it.tle[1]);
        const pv = G.propagate(it._rec, now);
        if (!pv || !pv.position) continue;
        const geo = G.eciToGeodetic(pv.position, gmst);
        out.push({ ...it, lat: G.degreesLat(geo.latitude), lon: G.degreesLong(geo.longitude), altKm: geo.height });
      } catch { /* TLE invalido: ignora */ }
    }
    return out;
  }

  function redraw() {
    const points = []; const labels = []; const rings = []; const floating = [];
    for (const id of state.on) {
      const d = state.data[id];
      if (!d || !d.items) continue;
      let items = d.items;
      if (id === 'satellites') { items = satPositions(items); d.live = items; }
      for (const it of items) {
        if (it.lat == null || it.lon == null) continue;
        if (id === 'weather') { labels.push({ lat: it.lat, lon: it.lon, text: `${Math.round(it.value)}°`, it, layer: id }); continue; }
        if (id === 'satellites') {
          // altitude real em raios da Terra (ISS ~0,07); GPS e geoestacionarios limitados a 1
          floating.push({ lat: it.lat, lon: it.lon, alt: Math.min(1, (it.altKm || 400) / 6371), color: d.cor, size: 0.2, it, layer: id });
          continue;
        }
        points.push({ lat: it.lat, lon: it.lon, color: d.cor, size: (SIZE[id] || (() => 0.1))(it.value),
          alt: (ALT[id] || (() => 0.005))(it.value), it, layer: id });
        if (id === 'earthquakes' && it.value >= 5) rings.push({ lat: it.lat, lon: it.lon, r: it.value * 0.9 });
      }
    }
    if (state.focus) rings.push({ lat: state.focus.lat, lon: state.focus.lon, r: 3 });
    state.drawn = [...points, ...labels, ...floating];
    R.draw(points, labels, rings, floating);
  }

  function pick(lat, lon) {
    const pointLayer = [...state.on].find((id) => state.catalog.find((l) => l.id === id)?.ponto);
    if (pointLayer) { state.picked = { lat, lon }; loadLayer(pointLayer); }
    const maxD = R.zoomDeg();
    let best = null; let bestD = Infinity;
    for (const p of state.drawn || []) {
      const dlon = Math.abs(((p.lon - lon + 540) % 360) - 180);
      const d = Math.hypot(p.lat - lat, dlon * Math.cos((lat * Math.PI) / 180));
      if (d < bestD) { bestD = d; best = p; }
    }
    if (best && bestD <= maxD) showInfo(best.layer, best.it);
    else if (!pointLayer) $('#gl-info').style.display = 'none';
  }

  function showInfo(layerId, it) {
    const box = $('#gl-info');
    const layer = state.catalog.find((l) => l.id === layerId);
    const rows = Object.entries(it.info || {}).filter(([k, v]) => v !== null && v !== '' && !['url', 'stream', 'imagem', 'site'].includes(k))
      .map(([k, v]) => `<dt>${esc(KEYS_PT[k] || k)}</dt><dd>${TIME_KEYS.has(k) ? fmtTime(v) : esc(typeof v === 'boolean' ? (v ? 'sim' : 'não') : v)}</dd>`).join('');
    box.innerHTML = `<div class="v6-row"><h2 style="margin:0;flex:1">${esc(layer ? layer.nome : 'Local')}</h2>
      <button class="v6-close" type="button" aria-label="Fechar">✕</button></div>
      <p style="margin:6px 0">${esc(it.label)}</p><dl class="v6-kv">${rows}</dl><div id="gl-media"></div><div id="gl-links" class="v6-row" style="margin-top:8px"></div>`;
    box.style.display = 'block';
    box.querySelector('.v6-close').addEventListener('click', () => { box.style.display = 'none'; });
    const media = box.querySelector('#gl-media'); const links = box.querySelector('#gl-links');
    if (httpUrl(it.info?.imagem) && /^https:/i.test(it.info.imagem)) {
      const img = document.createElement('img'); img.src = it.info.imagem; img.alt = it.label;
      img.referrerPolicy = 'no-referrer'; img.style.cssText = 'width:100%;margin-top:8px;border-radius:4px';
      media.appendChild(img);
    }
    if (httpUrl(it.info?.stream)) {
      const audio = document.createElement('audio'); audio.controls = true; audio.preload = 'none';
      audio.src = it.info.stream; audio.style.cssText = 'width:100%;margin-top:8px';
      media.appendChild(audio);
      const note = document.createElement('p'); note.className = 'v6-muted'; note.style.fontSize = '10px';
      note.textContent = 'O áudio vem direto da rádio.'; media.appendChild(note);
    }
    for (const [k, label] of [['url', 'Detalhes'], ['site', 'Site']]) {
      if (httpUrl(it.info?.[k])) {
        const a = document.createElement('a'); a.href = it.info[k]; a.target = '_blank'; a.rel = 'noopener noreferrer';
        a.className = 'v6-btn small'; a.textContent = label; links.appendChild(a);
      }
    }
  }

  // ── camadas ──────────────────────────────────────────────────────────────
  function badge(d) {
    if (!d) return '';
    const map = { ok: ['v6-ok', `${d.count}`], stale: ['v6-warn', `${d.count} (antigo)`], loading: ['v6-muted', 'carregando…'],
      unavailable: ['v6-error', 'indisponível'], needs_key: ['v6-warn', 'precisa de chave'], error: ['v6-error', 'erro'] };
    const [cls, txt] = map[d.status] || ['v6-muted', d.status];
    return `<span class="${cls}" title="${esc(d.message || '')}" style="font-size:11px">${esc(txt)}</span>`;
  }

  function drawPanel() {
    $('#gl-layers').innerHTML = state.catalog.map((l) => `
      <label class="v6-row" style="margin:5px 0;gap:6px">
        <input type="checkbox" data-layer="${l.id}" ${state.on.has(l.id) ? 'checked' : ''}>
        <i style="width:9px;height:9px;border-radius:50%;background:${esc(l.cor)};display:inline-block"></i>
        <span style="flex:1">${esc(l.nome)}${l.ponto ? ' <span class="v6-muted" style="font-size:10px">(clique no globo)</span>' : ''}</span>
        <span data-badge="${l.id}">${l.disponivel ? badge(state.data[l.id]) : '<span class="v6-warn" style="font-size:11px" title="' + esc('Defina ' + l.chave + ' no .env') + '">sem chave</span>'}</span>
      </label>
      ${l.id === 'earthquakes' && state.on.has('earthquakes') ? `<div class="v6-row" style="margin:0 0 6px 22px"><span class="v6-muted">mín.</span>
        <input type="range" min="0" max="7" step="0.5" value="${esc(state.params.earthquakes?.min_mag ?? 2.5)}" data-param="earthquakes.min_mag" style="flex:1">
        <span>${esc(state.params.earthquakes?.min_mag ?? 2.5)}</span>
        <select class="v6-select" data-param="earthquakes.period"><option value="day">24 h</option><option value="week" ${state.params.earthquakes?.period === 'week' ? 'selected' : ''}>7 dias</option></select></div>` : ''}
      ${l.id === 'satellites' && state.on.has('satellites') ? `<div class="v6-row" style="margin:0 0 6px 22px">
        <select class="v6-select" data-param="satellites.group">${[['visual', 'Mais brilhantes'], ['stations', 'Estações espaciais'], ['gps-ops', 'GPS'], ['weather', 'Meteorológicos'], ['science', 'Científicos']]
          .map(([v, t]) => `<option value="${v}" ${state.params.satellites?.group === v ? 'selected' : ''}>${t}</option>`).join('')}</select></div>` : ''}
      ${l.id === 'poi' && state.on.has('poi') ? `<div class="v6-row" style="margin:0 0 6px 22px">
        <select class="v6-select" data-param="poi.type">${Object.entries(state.poiTipos).map(([v, t]) => `<option value="${v}" ${(state.params.poi?.type || 'hospital') === v ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></div>` : ''}`).join('');
    const attrs = [...state.on].map((id) => state.catalog.find((l) => l.id === id)?.atribuicao).filter(Boolean);
    $('#gl-attr').textContent = attrs.join(' · ');
  }

  async function loadLayer(id) {
    clearTimeout(state.timers[id]);
    const layer = state.catalog.find((l) => l.id === id);
    if (!layer || !state.on.has(id)) return;
    const params = { ...(state.params[id] || {}) };
    if (layer.ponto) {
      const at = state.picked || state.focus;
      if (!at) { state.data[id] = { status: 'loading', message: 'Clique num ponto do globo', items: [] }; drawPanel(); return; }
      Object.assign(params, { lat: at.lat.toFixed(4), lon: at.lon.toFixed(4) });
      if (id === 'poi') params.type = params.type || 'hospital';
    }
    const qs = new URLSearchParams(params).toString();
    try {
      const d = await api(`/api/globe/${id}${qs ? '?' + qs : ''}`, { timeout: 12000 });
      if (!alive || !state.on.has(id)) return;
      state.data[id] = d;
      if (d.status === 'loading') state.timers[id] = setTimeout(() => loadLayer(id), 5000);
      else state.timers[id] = setTimeout(() => loadLayer(id), (REFRESH_S[id] || 1800) * 1000);
    } catch (e) {
      state.data[id] = { status: 'error', message: e.message, items: [] };
    }
    drawPanel(); redraw();
    if (id === 'satellites' && !satTimer) satTimer = setInterval(() => { if (state.on.has('satellites')) redraw(); }, 2000);
  }

  $('#gl-layers').addEventListener('change', (e) => {
    const cb = e.target.closest('[data-layer]');
    if (cb) {
      const id = cb.dataset.layer;
      if (cb.checked) { state.on.add(id); state.data[id] = { status: 'loading', items: [] }; drawPanel(); loadLayer(id); } else { state.on.delete(id); clearTimeout(state.timers[id]); drawPanel(); redraw(); }
      return;
    }
    const p = e.target.closest('[data-param]');
    if (p) {
      const [id, key] = p.dataset.param.split('.');
      state.params[id] = { ...(state.params[id] || {}), [key]: p.value };
      drawPanel(); loadLayer(id);
    }
  });

  $('#gl-search').addEventListener('submit', async (e) => {
    e.preventDefault();
    const q = e.target.q.value.trim();
    if (!q) return;
    try {
      let lat; let lon; let label;
      if (/^\d{5}-?\d{3}$/.test(q)) {
        const d = await api(`/api/globe/cep/${encodeURIComponent(q)}`, { timeout: 15000 });
        if (!d.local) throw new Error('CEP sem coordenadas');
        ({ lat, lon } = d.local); label = d.endereco;
      } else {
        const d = await api(`/api/globe/geocode?q=${encodeURIComponent(q)}`, { timeout: 12000 });
        if (!d.items.length) throw new Error('Lugar não encontrado');
        ({ lat, lon, label } = d.items[0]);
      }
      focusOn(lat, lon, label);
    } catch (err) { toast(err.message, 'error'); }
  });

  function focusOn(lat, lon, label) {
    state.focus = { lat, lon }; state.picked = null;
    R.fly(lat, lon); redraw();
    if (label) showInfo('local', { label, info: { latitude: lat.toFixed(4), longitude: lon.toFixed(4) } });
    for (const id of state.on) if (state.catalog.find((l) => l.id === id)?.ponto) loadLayer(id);
  }

  // ── inicio ───────────────────────────────────────────────────────────────
  try {
    const cat = await api('/api/globe/layers');
    state.catalog = cat.layers; state.poiTipos = cat.poi_tipos;
  } catch (e) {
    $('#gl-layers').innerHTML = `<p class="v6-error">${esc(e.message)}</p>`;
  }
  const pend = ctx.pending || {};
  const want = pend.layers && Object.keys(pend.layers).length ? pend.layers : { earthquakes: {} };
  for (const [id, params] of Object.entries(want)) {
    if (!state.catalog.find((l) => l.id === id)) continue;
    state.on.add(id);
    if (params && Object.keys(params).length) state.params[id] = { ...params };
  }
  drawPanel();
  for (const id of state.on) loadLayer(id);
  if (pend.focus) focusOn(pend.focus.lat, pend.focus.lon, pend.focus.label);

  const ro = new ResizeObserver(() => R.resize()); ro.observe(view);
  const onVis = () => (document.hidden ? R.pause() : R.resume());
  document.addEventListener('visibilitychange', onVis);

  return {
    unmount() {
      alive = false;
      Object.values(state.timers).forEach(clearTimeout);
      clearInterval(satTimer);
      ro.disconnect();
      document.removeEventListener('visibilitychange', onVis);
      R.destroy();
      el.style.padding = '';
    },
  };
}
