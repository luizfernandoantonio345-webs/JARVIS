// Sexta-Feira v6 — ponto de entrada.
//
// Com todas as feature flags desligadas este arquivo so faz GET /api/features
// e termina: nenhum CSS, DOM ou listener novo, e a interface e a da v5.
// Com alguma ligada, monta o "Command Center": menu lateral, busca global
// (Ctrl+K), paginas carregadas sob demanda com import() e o orb 3D.
import { api, esc } from './api.js';
import * as events from './events.js';

const ALWAYS = '*'; // item do shell: aparece com qualquer flag ligada

// Itens do menu, na ordem pedida. module/tab: pagina carregada sob demanda.
const PAGES = [
  { id: 'home', label: 'Início', icon: '◉', flag: ALWAYS },
  { id: 'chat', label: 'Conversa', icon: '❯', flag: ALWAYS },
  { id: 'memory', label: 'Memória', icon: '◈', flag: ALWAYS },
  { id: 'todos', label: 'Tarefas', icon: '☐', flag: 'productivity', module: './pages/productivity.js' },
  { id: 'reminders', label: 'Lembretes', icon: '⏰', flag: 'productivity', module: './pages/productivity.js' },
  { id: 'habits', label: 'Hábitos', icon: '✓', flag: 'productivity', module: './pages/productivity.js' },
  { id: 'timers', label: 'Timers', icon: '⧗', flag: 'productivity', module: './pages/productivity.js' },
  { id: 'clipboard', label: 'Copiados', icon: '⎘', flag: 'productivity', module: './pages/productivity.js' },
  { id: 'routines', label: 'Rotinas', icon: '↻', flag: 'productivity', module: './pages/productivity.js' },
  { id: 'pc', label: 'Meu PC', icon: '▣', flag: 'pc_health', module: './pages/pc.js' },
  { id: 'recorder', label: 'Gravar tela', icon: '●', flag: 'productivity', module: './pages/productivity.js' },
  { id: 'globe', label: 'Globo', icon: '◍', flag: 'globe', module: './pages/globe.js' },
  { id: 'office', label: 'Escritório', icon: '▦', flag: 'office3d', module: './pages/office.js' },
  { id: 'connections', label: 'Conexões', icon: '⇄', flag: 'connectors', module: './pages/connections.js' },
  { id: 'settings', label: 'Configurações', icon: '⚙', flag: ALWAYS, module: './pages/settings.js' },
];

const state = { flags: {}, current: null, page: null, commands: [] };

function visible(p) {
  return p.flag === ALWAYS || !!state.flags[p.flag];
}

function loadCss() {
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = '/static/v6/v6.css';
  document.head.appendChild(link);
}

// ── menu lateral ────────────────────────────────────────────────────────────
function buildSidebar() {
  const nav = document.createElement('nav');
  nav.id = 'v6-nav';
  nav.setAttribute('aria-label', 'Menu da Sexta-Feira');
  nav.innerHTML = PAGES.filter(visible).map((p) => `
    <a href="#/${p.id}" data-page="${p.id}" title="${esc(p.label)}">
      <span class="v6-ico" aria-hidden="true">${p.icon}</span><span class="v6-lbl">${esc(p.label)}</span>
    </a>`).join('') + `
    <button type="button" id="v6-search-btn" title="Busca global (Ctrl+K)">
      <span class="v6-ico" aria-hidden="true">⌕</span><span class="v6-lbl">Buscar <kbd>Ctrl K</kbd></span>
    </button>`;
  document.body.appendChild(nav);
  nav.querySelector('#v6-search-btn').addEventListener('click', openPalette);
}

function markActive(id) {
  document.querySelectorAll('#v6-nav a').forEach((a) => {
    a.classList.toggle('active', a.dataset.page === id);
  });
}

// ── paginas ─────────────────────────────────────────────────────────────────
function pageHost() {
  let host = document.getElementById('v6-page');
  if (!host) {
    host = document.createElement('section');
    host.id = 'v6-page';
    host.innerHTML = `<header><h1 id="v6-page-title"></h1>
      <button type="button" class="v6-close" title="Fechar (Esc)" aria-label="Fechar">✕</button></header>
      <div id="v6-page-body"></div>`;
    document.body.appendChild(host);
    host.querySelector('.v6-close').addEventListener('click', () => { location.hash = '#/home'; });
  }
  return host;
}

async function closePage() {
  if (state.page && state.page.unmount) {
    try { state.page.unmount(); } catch (e) { console.warn('[v6] unmount', e); }
  }
  state.page = null;
  const host = document.getElementById('v6-page');
  if (host) host.classList.remove('show');
}

async function openPage(id) {
  const p = PAGES.find((x) => x.id === id && visible(x));
  if (!p) return;
  markActive(id);
  state.current = id;

  if (id === 'home' || id === 'chat' || id === 'memory') {
    await closePage();
    if (id === 'chat') {
      if (typeof window.showW === 'function') window.showW(0);
      const input = document.getElementById('cmdinput');
      const text = document.getElementById('cmdtext');
      if (input) input.classList.add('show');
      if (text) text.focus();
    } else if (id === 'memory' && window.JarvisMemoria) {
      window.JarvisMemoria.abrir();
    }
    return;
  }

  await closePage();
  const host = pageHost();
  host.querySelector('#v6-page-title').textContent = p.label;
  const body = host.querySelector('#v6-page-body');
  body.innerHTML = '<p class="v6-muted">Carregando…</p>';
  host.classList.add('show');
  try {
    const mod = await import(p.module);
    if (state.current !== id) return; // usuario ja mudou de pagina
    body.innerHTML = '';
    const pending = state.pendingNav && state.pendingNav.page === id ? state.pendingNav : null;
    state.pendingNav = null;
    state.page = (await mod.mount(body, { tab: id, flags: state.flags, navigate, pending })) || mod;
  } catch (e) {
    console.error('[v6] pagina', id, e);
    body.innerHTML = `<p class="v6-error">Não foi possível abrir ${esc(p.label)}: ${esc(e.message)}</p>`;
  }
}

function navigate(id) { location.hash = '#/' + id; }

function onHash() {
  const id = (location.hash.match(/^#\/([\w-]+)/) || [])[1];
  if (id) openPage(id);
}

// ── busca global (Ctrl+K) ───────────────────────────────────────────────────
function paletteItems() {
  const items = PAGES.filter(visible).map((p) => ({
    kind: 'Página', label: p.label, run: () => navigate(p.id),
  }));
  items.push(
    { kind: 'Configuração', label: 'Painel de configurações da Sexta-Feira', run: () => window.toggleSettings && window.toggleSettings() },
    { kind: 'Configuração', label: 'Feature flags da v6', run: () => navigate('settings') },
  );
  for (const c of state.commands) {
    for (const ex of c.exemplos) {
      items.push({ kind: 'Comando', label: ex, run: () => runCommand(ex) });
    }
  }
  return items;
}

async function runCommand(text) {
  try {
    const r = await api('/api/commands/run', { method: 'POST', body: { texto: text } });
    if (r && r.texto) {
      window.showToast && window.showToast(r.texto, 'ok');
      if (window.JarvisTTS && window.JarvisTTS.falar) window.JarvisTTS.falar(r.texto).catch(() => {});
      return true;
    }
  } catch (e) { /* cai para o chat */ }
  return false;
}

let palette = null;
function openPalette() {
  if (!palette) {
    palette = document.createElement('div');
    palette.id = 'v6-palette';
    palette.innerHTML = `<div class="v6-pal-box" role="dialog" aria-label="Busca global">
      <input type="text" placeholder="Buscar páginas, comandos e configurações… (Enter manda à Sexta-Feira)" aria-label="Buscar">
      <ul role="listbox"></ul></div>`;
    document.body.appendChild(palette);
    palette.addEventListener('click', (e) => { if (e.target === palette) closePalette(); });
    const input = palette.querySelector('input');
    input.addEventListener('input', renderPalette);
    input.addEventListener('keydown', onPaletteKey);
  }
  palette.classList.add('show');
  const input = palette.querySelector('input');
  input.value = '';
  renderPalette();
  input.focus();
}

function closePalette() { if (palette) palette.classList.remove('show'); }

let filtered = [];
let sel = 0;
function norm(s) { return s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase(); }
function renderPalette() {
  const q = norm(palette.querySelector('input').value.trim());
  filtered = paletteItems().filter((it) => !q || norm(it.label + ' ' + it.kind).includes(q)).slice(0, 40);
  sel = 0;
  palette.querySelector('ul').innerHTML = filtered.map((it, i) => `
    <li role="option" data-i="${i}" class="${i === 0 ? 'sel' : ''}">
      <span class="v6-kind">${esc(it.kind)}</span>${esc(it.label)}</li>`).join('')
    || '<li class="v6-muted">Nada encontrado. Enter envia a frase à Sexta-Feira.</li>';
  palette.querySelectorAll('li[data-i]').forEach((li) => {
    li.addEventListener('click', () => { closePalette(); filtered[+li.dataset.i].run(); });
  });
}

function onPaletteKey(e) {
  const lis = palette.querySelectorAll('li[data-i]');
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    if (!lis.length) return;
    sel = (sel + (e.key === 'ArrowDown' ? 1 : -1) + lis.length) % lis.length;
    lis.forEach((li, i) => li.classList.toggle('sel', i === sel));
    lis[sel].scrollIntoView({ block: 'nearest' });
  } else if (e.key === 'Enter') {
    e.preventDefault();
    const text = palette.querySelector('input').value.trim();
    closePalette();
    if (filtered[sel] && (filtered.length && lis.length)) filtered[sel].run();
    else if (text && typeof window.runCmd === 'function') window.runCmd(text);
  } else if (e.key === 'Escape') {
    e.preventDefault();
    closePalette();
  }
  e.stopPropagation(); // atalhos do app.js nao disparam enquanto digita aqui
}

function bindKeys() {
  // Fase de captura: roda antes do Ctrl+K do app.js (que focava o chat).
  // "Conversa" na busca faz o mesmo que o atalho antigo.
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) {
      e.preventDefault();
      e.stopImmediatePropagation();
      if (palette && palette.classList.contains('show')) closePalette(); else openPalette();
    } else if (e.key === 'Escape' && document.getElementById('v6-page')?.classList.contains('show')
               && !(palette && palette.classList.contains('show'))
               && !document.querySelector('.v6-dialog-back')) { // Esc num dialogo fecha so o dialogo
      location.hash = '#/home';
    }
  }, true);
}

// ── eventos do backend para a interface ─────────────────────────────────────
function bindUiEvents() {
  events.on('ui', (msg) => {
    const d = msg.data || {};
    if (msg.type === 'navigate' && d.page) {
      state.pendingNav = d;
      if (state.current === d.page) openPage(d.page); // ja aberta: recarrega com os dados novos
      else navigate(d.page);
    }
    if (d.toast) window.showToast && window.showToast(d.toast, d.level || 'info');
    if (d.notify && 'Notification' in window && Notification.permission === 'granted') {
      try { new Notification('Sexta-Feira', { body: d.notify }); } catch { /* sem notificacao nativa */ }
    }
    if (d.speak && window.JarvisTTS) {
      try { window.JarvisTTS.falar(d.speak); } catch { /* TTS indisponivel */ }
    }
    window.dispatchEvent(new CustomEvent('v6:ui', { detail: msg }));
  });
}

async function main() {
  let flags;
  try {
    flags = (await api('/api/features', { timeout: 5000 })).features || {};
  } catch {
    return; // backend antigo ou fora do ar: nada da v6
  }
  if (!Object.values(flags).some(Boolean)) return; // tudo desligado = v5 pura

  state.flags = flags;
  document.documentElement.dataset.v6 = 'on';
  loadCss();
  buildSidebar();
  bindKeys();
  events.start();
  bindUiEvents();
  window.addEventListener('hashchange', onHash);
  onHash();

  api('/api/commands').then((r) => { state.commands = r.comandos || []; }).catch(() => {});

  if (flags.orb) {
    import('./orb3d.js').then((m) => m.start()).catch((e) => console.warn('[v6] orb 3D indisponível', e));
  }
  if (flags.actions) {
    import('./widgets/weather.js').then((m) => m.mount()).catch((e) => console.warn('[v6] clima', e));
  }
  window.JarvisV6 = { navigate, openPalette, flags };
}

main();
