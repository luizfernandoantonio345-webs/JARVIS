// Produtividade (FEATURE_PRODUCTIVITY): tarefas, lembretes, habitos, timers,
// copiados, rotinas e gravacao de tela. Uma pagina com abas; cada item do menu
// abre a aba correspondente. Atualiza sozinha com o evento productivity.changed.
import { api, esc, toast, fmtBytes, fmtTime } from '../api.js';

const BASE = '/api/productivity';
const TABS = [
  ['todos', 'Tarefas'], ['reminders', 'Lembretes'], ['habits', 'Hábitos'], ['timers', 'Timers'],
  ['clipboard', 'Copiados'], ['routines', 'Rotinas'], ['recorder', 'Gravar tela'],
];
const RECUR = { none: 'uma vez', daily: 'todo dia', weekdays: 'dias úteis', weekly: 'toda semana', monthly: 'todo mês' };
const DIAS = ['D', 'S', 'T', 'Q', 'Q', 'S', 'S'];
const STEP_LABEL = {
  open_url: 'Abrir URL', play: 'Tocar playlist (URL)', open_app: 'Abrir aplicativo', timer: 'Timer (minutos)',
  notify: 'Notificar', say: 'Falar', wait: 'Esperar (segundos)', command: 'Comando de voz', routine: 'Outra rotina',
};

function fmtLeft(s) {
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600); const m = Math.floor((s % 3600) / 60); const sec = s % 60;
  const p2 = (n) => String(n).padStart(2, '0');
  return h ? `${h}:${p2(m)}:${p2(sec)}` : `${p2(m)}:${p2(sec)}`;
}

function localInput(d) {
  const p2 = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}T${p2(d.getHours())}:${p2(d.getMinutes())}`;
}

export function mount(el, ctx) {
  let tab = TABS.some(([id]) => id === ctx.tab) ? ctx.tab : 'todos';
  let ticker = null;
  let clipQuery = '';
  let alive = true;
  let gen = 0; // cada render() incrementa; resposta de um render antigo e descartada
  const STALE = Symbol('stale');

  async function load(path) {
    const my = gen;
    const data = await api(path);
    if (my !== gen || !alive) throw STALE;
    return data;
  }

  function tick(fn, ms) {
    clearInterval(ticker);
    ticker = setInterval(fn, ms);
  }

  el.innerHTML = `<nav class="v6-tabs" role="tablist">${TABS.map(([id, label]) =>
    `<button type="button" role="tab" data-tab="${id}">${esc(label)}</button>`).join('')}</nav>
    <div id="v6p-body"></div>`;
  const body = el.querySelector('#v6p-body');
  el.querySelector('.v6-tabs').addEventListener('click', (e) => {
    const b = e.target.closest('[data-tab]');
    if (b) ctx.navigate(b.dataset.tab);
  });

  async function guard(fn) {
    try { await fn(); } catch (e) { toast(e.message, 'error'); }
  }

  async function render() {
    if (!alive) return;
    el.querySelectorAll('.v6-tabs button').forEach((b) => {
      b.classList.toggle('active', b.dataset.tab === tab);
      b.setAttribute('aria-selected', b.dataset.tab === tab);
    });
    clearInterval(ticker); ticker = null;
    gen += 1;
    try {
      await VIEWS[tab]();
    } catch (e) {
      if (e === STALE) return;
      body.innerHTML = `<p class="v6-error">Falha ao carregar: ${esc(e.message)}</p>`;
    }
  }

  // ── tarefas ──────────────────────────────────────────────────────────────
  async function todos() {
    const items = await load(`${BASE}/todos`);
    const pend = items.filter((t) => !t.done).length;
    body.innerHTML = `<section class="v6-card">
      <form class="v6-row" id="f"><input class="v6-input v6-grow" name="title" placeholder="Nova tarefa" maxlength="300" required style="flex:1">
        <input class="v6-input" type="date" name="due" title="Prazo (opcional)"><button class="v6-btn primary">Adicionar</button></form>
      <p class="v6-muted" style="margin:10px 0 6px">${pend} pendente${pend === 1 ? '' : 's'}</p>
      <ul class="v6-list">${items.map((t) => `<li data-id="${t.id}">
        <input type="checkbox" ${t.done ? 'checked' : ''} aria-label="Concluída">
        <span class="v6-grow" style="${t.done ? 'text-decoration:line-through;opacity:.55' : ''}">${esc(t.title)}</span>
        ${t.due ? `<span class="v6-muted">${esc(t.due.split('-').reverse().join('/'))}</span>` : ''}
        <button class="v6-btn small danger" data-del type="button" aria-label="Apagar">✕</button></li>`).join('')
        || '<li class="v6-muted">Nada por aqui. Diga “adicionar tarefa …”.</li>'}</ul></section>`;
    body.querySelector('#f').addEventListener('submit', (e) => guard(async () => {
      e.preventDefault();
      const f = new FormData(e.target);
      await api(`${BASE}/todos`, { method: 'POST', body: { title: f.get('title'), due: f.get('due') || null } });
      render();
    }));
    body.querySelectorAll('li[data-id]').forEach((li) => {
      const id = li.dataset.id;
      li.querySelector('input').addEventListener('change', (e) => guard(async () => {
        await api(`${BASE}/todos/${id}`, { method: 'PATCH', body: { done: e.target.checked } }); render();
      }));
      li.querySelector('[data-del]').addEventListener('click', () => guard(async () => {
        await api(`${BASE}/todos/${id}`, { method: 'DELETE' }); render();
      }));
    });
  }

  // ── lembretes ────────────────────────────────────────────────────────────
  async function reminders() {
    const items = await load(`${BASE}/reminders`);
    const def = new Date(Date.now() + 60 * 60 * 1000);
    body.innerHTML = `<section class="v6-card">
      <form class="v6-row" id="f"><input class="v6-input" name="text" placeholder="Lembrar de…" maxlength="300" required style="flex:1">
        <input class="v6-input" type="datetime-local" name="when" value="${localInput(def)}" required>
        <select class="v6-select" name="rec">${Object.entries(RECUR).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>
        <button class="v6-btn primary">Criar</button></form>
      ${'Notification' in window && Notification.permission === 'default'
        ? '<p class="v6-warn" style="margin-top:8px">Permita notificações em Configurações para receber o aviso no navegador.</p>' : ''}
      <ul class="v6-list" style="margin-top:10px">${items.map((r) => `<li data-id="${r.id}" style="${r.active ? '' : 'opacity:.5'}">
        <span class="v6-grow">${esc(r.text)}</span>
        <span class="v6-muted">${r.active ? fmtTime(r.due_at) : 'disparado'} · ${esc(RECUR[r.recurrence] || r.recurrence)}</span>
        <button class="v6-btn small danger" data-del type="button" aria-label="Apagar">✕</button></li>`).join('')
        || '<li class="v6-muted">Sem lembretes. Diga “me lembra de … em 10 minutos”.</li>'}</ul></section>`;
    body.querySelector('#f').addEventListener('submit', (e) => guard(async () => {
      e.preventDefault();
      const f = new FormData(e.target);
      const due = new Date(f.get('when')).getTime() / 1000;
      if (!(due > Date.now() / 1000)) throw new Error('Escolha um horário no futuro');
      await api(`${BASE}/reminders`, { method: 'POST', body: { text: f.get('text'), due_at: due, recurrence: f.get('rec') } });
      render();
    }));
    body.querySelectorAll('[data-del]').forEach((b) => b.addEventListener('click', () => guard(async () => {
      await api(`${BASE}/reminders/${b.closest('li').dataset.id}`, { method: 'DELETE' }); render();
    })));
  }

  // ── habitos ──────────────────────────────────────────────────────────────
  async function habits() {
    const items = await load(`${BASE}/habits`);
    const today = new Date();
    const labels = Array.from({ length: 7 }, (_, i) => DIAS[new Date(today - (6 - i) * 864e5).getDay()]);
    body.innerHTML = `<section class="v6-card">
      <form class="v6-row" id="f"><input class="v6-input" name="name" placeholder="Novo hábito (ex.: Leitura)" maxlength="80" required style="flex:1">
        <label class="v6-muted">meta <input class="v6-input" type="number" name="goal" min="1" max="7" value="7" style="width:56px">×/semana</label>
        <button class="v6-btn primary">Criar</button></form></section>
      <div class="v6-grid" style="margin-top:12px">${items.map((h) => `<section class="v6-card" data-id="${h.id}">
        <div class="v6-row"><h3 style="margin:0">${esc(h.name)}</h3><span class="v6-spacer"></span>
          <button class="v6-btn small danger" data-del type="button" aria-label="Apagar">✕</button></div>
        <div class="v6-row"><span class="v6-big">${h.streak}</span><span class="v6-muted">dia${h.streak === 1 ? '' : 's'} seguidos</span></div>
        <div class="v6-row" style="gap:4px">${h.last7.map((d, i) =>
          `<span title="${labels[i]}" style="width:22px;height:22px;display:grid;place-items:center;border-radius:3px;font-size:10px;border:1px solid var(--v6-line);${d ? 'background:var(--c);color:#001018' : ''}">${labels[i]}</span>`).join('')}</div>
        <div class="v6-row"><div class="v6-bar" style="flex:1"><i style="width:${Math.min(100, (h.week_count / h.weekly_goal) * 100)}%"></i></div>
          <span class="${h.goal_met ? 'v6-ok' : 'v6-muted'}">${h.week_count}/${h.weekly_goal}</span></div>
        <div class="v6-row"><button class="v6-btn ${h.done_today ? '' : 'primary'}" data-check type="button">${h.done_today ? 'Desmarcar hoje' : 'Feito hoje'}</button></div>
      </section>`).join('') || '<p class="v6-muted">Crie um hábito e marque todo dia (ou diga “marcar hábito leitura”).</p>'}</div>`;
    body.querySelector('#f').addEventListener('submit', (e) => guard(async () => {
      e.preventDefault();
      const f = new FormData(e.target);
      await api(`${BASE}/habits`, { method: 'POST', body: { name: f.get('name'), weekly_goal: Number(f.get('goal')) } });
      render();
    }));
    body.querySelectorAll('section[data-id]').forEach((card) => {
      const h = items.find((x) => String(x.id) === card.dataset.id);
      card.querySelector('[data-check]').addEventListener('click', () => guard(async () => {
        await api(`${BASE}/habits/${h.id}/check`, { method: 'POST', body: { checked: !h.done_today } }); render();
      }));
      card.querySelector('[data-del]').addEventListener('click', () => guard(async () => {
        if (!confirm(`Apagar o hábito “${h.name}” e todo o histórico?`)) return;
        await api(`${BASE}/habits/${h.id}`, { method: 'DELETE' }); render();
      }));
    });
  }

  // ── timers ───────────────────────────────────────────────────────────────
  async function timers() {
    const items = await load(`${BASE}/timers`);
    const loadedAt = Date.now() / 1000;
    body.innerHTML = `<section class="v6-card">
      <form class="v6-row" id="f"><input class="v6-input" type="number" name="min" min="0.1" max="1440" step="any" value="5" style="width:80px" required>
        <span class="v6-muted">min</span><input class="v6-input" name="label" placeholder="Rótulo" maxlength="60" style="flex:1">
        <button class="v6-btn primary">Iniciar</button><button class="v6-btn" type="button" id="pomo">Pomodoro 25/5</button></form></section>
      <div class="v6-grid" style="margin-top:12px">${items.map((t) => `<section class="v6-card" data-id="${t.id}">
        <h3>${esc(t.label)} <span class="v6-muted">${t.kind === 'timer' ? '' : '· ' + (t.kind === 'pomodoro' ? 'foco' : 'pausa')}</span></h3>
        <div class="v6-big" data-left="${t.seconds_left}" data-run="${t.status === 'running' ? 1 : 0}">${fmtLeft(t.seconds_left)}</div>
        <div class="v6-bar" style="margin:8px 0"><i style="width:${100 - (t.seconds_left / t.duration) * 100}%"></i></div>
        <div class="v6-row">${t.status === 'running'
          ? '<button class="v6-btn small" data-act="pause" type="button">Pausar</button>'
          : '<button class="v6-btn small" data-act="resume" type="button">Retomar</button>'}
          <button class="v6-btn small danger" data-act="cancel" type="button">Cancelar</button></div></section>`).join('')
        || '<p class="v6-muted">Nenhum timer ativo. Diga “timer de 10 minutos” ou “iniciar pomodoro”.</p>'}</div>`;
    body.querySelector('#f').addEventListener('submit', (e) => guard(async () => {
      e.preventDefault();
      const f = new FormData(e.target);
      await api(`${BASE}/timers`, { method: 'POST', body: { seconds: Number(f.get('min')) * 60, label: f.get('label') || 'Timer' } });
      render();
    }));
    body.querySelector('#pomo').addEventListener('click', () => guard(async () => {
      await api(`${BASE}/timers`, { method: 'POST', body: { seconds: 1500, kind: 'pomodoro' } }); render();
    }));
    body.querySelectorAll('[data-act]').forEach((b) => b.addEventListener('click', () => guard(async () => {
      await api(`${BASE}/timers/${b.closest('[data-id]').dataset.id}`, { method: 'POST', body: { action: b.dataset.act } });
      render();
    })));
    // contagem local; o backend avisa (productivity.changed) quando terminar
    tick(() => {
      const gone = Date.now() / 1000 - loadedAt;
      body.querySelectorAll('[data-left][data-run="1"]').forEach((d) => {
        const left = Number(d.dataset.left) - gone;
        d.textContent = fmtLeft(left);
        const card = d.closest('[data-id]');
        const t = items.find((x) => String(x.id) === card.dataset.id);
        const bar = card.querySelector('.v6-bar > i');
        if (t && bar) bar.style.width = `${100 - (Math.max(0, left) / t.duration) * 100}%`;
      });
    }, 500);
  }

  // ── copiados ─────────────────────────────────────────────────────────────
  async function clipboard() {
    const data = await load(`${BASE}/clipboard?limit=200&q=${encodeURIComponent(clipQuery)}`);
    body.innerHTML = `<section class="v6-card">
      <div class="v6-row"><input class="v6-input" id="q" type="search" placeholder="Buscar no que você copiou" value="${esc(clipQuery)}" style="flex:1">
        <button class="v6-btn" id="pause" type="button">${data.paused ? 'Retomar captura' : 'Pausar captura'}</button>
        <button class="v6-btn danger" id="clear" type="button">Limpar (mantém fixados)</button></div>
      <p class="v6-muted" style="margin:8px 0">${data.available ? (data.paused ? 'Captura pausada.' : 'Capturando. Senhas e tokens são ignorados.') : 'Leitor da área de transferência indisponível neste sistema (no Linux instale xclip, xsel ou wl-clipboard).'} Máximo de 500 itens.</p>
      <ul class="v6-list">${data.items.map((c) => `<li data-id="${c.id}">
        <button class="v6-btn small" data-pin type="button" title="${c.pinned ? 'Desafixar' : 'Fixar'}" aria-pressed="${!!c.pinned}">${c.pinned ? '★' : '☆'}</button>
        <span class="v6-grow" style="white-space:pre-wrap;max-height:4.5em;overflow:hidden">${esc(c.content)}</span>
        <span class="v6-muted">${fmtTime(c.created_at)}</span>
        <button class="v6-btn small" data-copy type="button">Copiar</button>
        <button class="v6-btn small danger" data-del type="button" aria-label="Apagar">✕</button></li>`).join('')
        || '<li class="v6-muted">Nada copiado ainda.</li>'}</ul></section>`;
    const q = body.querySelector('#q');
    let deb;
    q.addEventListener('input', () => { clearTimeout(deb); deb = setTimeout(() => { clipQuery = q.value.trim(); render().then(() => { const n = body.querySelector('#q'); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }); }, 250); });
    body.querySelector('#pause').addEventListener('click', () => guard(async () => {
      await api(`${BASE}/clipboard/pause`, { method: 'POST', body: { paused: !data.paused } }); render();
    }));
    body.querySelector('#clear').addEventListener('click', () => guard(async () => {
      if (!confirm('Apagar o histórico de copiados (os fixados ficam)?')) return;
      await api(`${BASE}/clipboard?keep_pinned=true`, { method: 'DELETE' }); render();
    }));
    body.querySelectorAll('li[data-id]').forEach((li) => {
      const c = data.items.find((x) => String(x.id) === li.dataset.id);
      li.querySelector('[data-pin]').addEventListener('click', () => guard(async () => {
        await api(`${BASE}/clipboard/${c.id}`, { method: 'PATCH', body: { pinned: !c.pinned } }); render();
      }));
      li.querySelector('[data-copy]').addEventListener('click', () => guard(async () => {
        await navigator.clipboard.writeText(c.content); toast('Copiado', 'ok');
      }));
      li.querySelector('[data-del]').addEventListener('click', () => guard(async () => {
        await api(`${BASE}/clipboard/${c.id}`, { method: 'DELETE' }); render();
      }));
    });
  }

  // ── rotinas ──────────────────────────────────────────────────────────────
  function stepToRow(s, types) {
    const val = s.url ?? s.app ?? s.text ?? s.name ?? s.minutes ?? s.seconds ?? '';
    return `<div class="v6-row" data-step>
      <select class="v6-select" data-type>${types.map((t) => `<option value="${t}" ${t === s.type ? 'selected' : ''}>${esc(STEP_LABEL[t] || t)}</option>`).join('')}</select>
      <input class="v6-input" data-val value="${esc(val)}" placeholder="valor" style="flex:1">
      <input class="v6-input" data-label value="${esc(s.label || '')}" placeholder="rótulo do timer" style="width:130px;${s.type === 'timer' ? '' : 'display:none'}">
      <button class="v6-btn small" data-up type="button" aria-label="Subir">↑</button>
      <button class="v6-btn small danger" data-rm type="button" aria-label="Remover">✕</button></div>`;
  }

  function rowToStep(row) {
    const type = row.querySelector('[data-type]').value;
    const v = row.querySelector('[data-val]').value.trim();
    const key = { open_url: 'url', play: 'url', open_app: 'app', timer: 'minutes', wait: 'seconds', routine: 'name' }[type] || 'text';
    const step = { type, [key]: key === 'minutes' || key === 'seconds' ? Number(v) : v };
    if (type === 'timer') step.label = row.querySelector('[data-label]').value.trim() || 'Timer';
    return step;
  }

  function editRoutine(r, types) {
    const back = document.createElement('div');
    back.className = 'v6-dialog-back';
    back.innerHTML = `<form class="v6-dialog" role="dialog" aria-label="Rotina">
      <h2>${r.id ? 'Editar rotina' : 'Nova rotina'}</h2>
      <div class="v6-row"><input class="v6-input" name="name" value="${esc(r.name || '')}" placeholder="Nome (ex.: Modo foco)" required maxlength="60" style="flex:1"></div>
      <div class="v6-row"><input class="v6-input" name="triggers" value="${esc((r.triggers || []).join('; '))}" placeholder="Frases-gatilho separadas por ; (ex.: modo foco; hora de trabalhar)" style="flex:1"></div>
      <h3 style="margin-top:12px" class="v6-muted">Passos (em ordem)</h3>
      <div id="steps">${(r.steps || [{ type: 'notify', text: '' }]).map((s) => stepToRow(s, types)).join('')}</div>
      <div class="v6-row"><button class="v6-btn small" id="add" type="button">+ passo</button><span class="v6-spacer"></span>
        <button class="v6-btn" id="cancel" type="button">Cancelar</button><button class="v6-btn primary">Salvar</button></div>
      <p class="v6-error" id="err" role="alert"></p></form>`;
    document.body.appendChild(back);
    const form = back.querySelector('form');
    const steps = form.querySelector('#steps');
    const close = () => back.remove();
    form.querySelector('#cancel').addEventListener('click', close);
    back.addEventListener('click', (e) => { if (e.target === back) close(); });
    back.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } });
    form.querySelector('#add').addEventListener('click', () => steps.insertAdjacentHTML('beforeend', stepToRow({ type: 'notify' }, types)));
    steps.addEventListener('click', (e) => {
      const row = e.target.closest('[data-step]');
      if (e.target.matches('[data-rm]') && steps.children.length > 1) row.remove();
      if (e.target.matches('[data-up]') && row.previousElementSibling) steps.insertBefore(row, row.previousElementSibling);
    });
    steps.addEventListener('change', (e) => {
      if (e.target.matches('[data-type]')) {
        e.target.closest('[data-step]').querySelector('[data-label]').style.display = e.target.value === 'timer' ? '' : 'none';
      }
    });
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const f = new FormData(form);
      const payload = {
        name: f.get('name').trim(),
        triggers: f.get('triggers').split(';').map((s) => s.trim()).filter(Boolean),
        steps: [...steps.children].map(rowToStep),
      };
      try {
        await api(r.id ? `${BASE}/routines/${r.id}` : `${BASE}/routines`, { method: r.id ? 'PUT' : 'POST', body: payload });
        close(); render();
      } catch (err) {
        form.querySelector('#err').textContent = err.message;
      }
    });
    form.querySelector('[name=name]').focus();
  }

  async function routinesView() {
    const data = await load(`${BASE}/routines`);
    body.innerHTML = `<section class="v6-card"><div class="v6-row">
      <p class="v6-muted" style="flex:1">Uma frase dispara uma sequência: abrir apps e sites, tocar uma playlist, iniciar timer, notificar, falar.</p>
      <button class="v6-btn primary" id="new" type="button">Nova rotina</button></div></section>
      <div class="v6-grid" style="margin-top:12px">${data.routines.map((r) => `<section class="v6-card" data-id="${r.id}">
        <h3>${esc(r.name)}</h3>
        <p class="v6-muted">${r.triggers.length ? r.triggers.map((t) => `“${esc(t)}”`).join(', ') : 'sem gatilho de voz'}</p>
        <ol style="margin:8px 0 8px 18px;font-size:12px">${r.steps.map((s) => `<li>${esc(STEP_LABEL[s.type] || s.type)}: ${esc(s.url ?? s.app ?? s.text ?? s.name ?? s.minutes ?? s.seconds ?? '')}</li>`).join('')}</ol>
        <p class="v6-muted">Última execução: ${fmtTime(r.last_run)}</p>
        <div class="v6-row"><button class="v6-btn small primary" data-run type="button">Executar</button>
          <button class="v6-btn small" data-edit type="button">Editar</button>
          <button class="v6-btn small danger" data-del type="button">Apagar</button></div></section>`).join('')
        || '<p class="v6-muted">Nenhuma rotina ainda.</p>'}</div>`;
    body.querySelector('#new').addEventListener('click', () => editRoutine({}, data.step_types));
    body.querySelectorAll('section[data-id]').forEach((card) => {
      const r = data.routines.find((x) => String(x.id) === card.dataset.id);
      card.querySelector('[data-run]').addEventListener('click', () => guard(async () => {
        const res = await api(`${BASE}/routines/${r.id}/run`, { method: 'POST', timeout: 330000 });
        toast(`${r.name}: ${res.ok}/${res.total} passos ok`, res.ok === res.total ? 'ok' : 'warn');
        render();
      }));
      card.querySelector('[data-edit]').addEventListener('click', () => editRoutine(r, data.step_types));
      card.querySelector('[data-del]').addEventListener('click', () => guard(async () => {
        if (!confirm(`Apagar a rotina “${r.name}”?`)) return;
        await api(`${BASE}/routines/${r.id}`, { method: 'DELETE' }); render();
      }));
    });
  }

  // ── gravacao de tela ─────────────────────────────────────────────────────
  async function recorder() {
    const st = await load(`${BASE}/recorder`);
    const startedAt = Date.now() / 1000 - st.elapsed;
    body.innerHTML = `<section class="v6-card">
      ${st.ffmpeg ? '' : '<p class="v6-warn" style="margin-bottom:8px">ffmpeg não encontrado. Instale-o (ou aponte JARVIS_FFMPEG no .env) para gravar.</p>'}
      <div class="v6-row"><span class="v6-big" id="clock" style="${st.recording ? 'color:var(--v6-bad)' : ''}">${st.recording ? '● ' + fmtLeft(st.elapsed) : '○ parado'}</span>
        <span class="v6-spacer"></span>
        ${st.recording ? '<button class="v6-btn danger" id="stop" type="button">Parar e salvar</button>'
          : `<button class="v6-btn primary" id="start" type="button" ${st.ffmpeg ? '' : 'disabled'}>Gravar tela</button>`}</div>
      <p class="v6-muted" style="margin-top:8px">Pasta: <code>${esc(st.folder)}</code>. Voz: “gravar a tela” / “parar gravação”.</p></section>
      <section class="v6-card" style="margin-top:12px"><h3>Gravações</h3>
        <table class="v6-table"><thead><tr><th>Arquivo</th><th>Tamanho</th><th>Data</th></tr></thead><tbody>
        ${st.files.map((f) => `<tr><td>${esc(f.name)}</td><td>${fmtBytes(f.size)}</td><td>${fmtTime(f.mtime)}</td></tr>`).join('')
          || '<tr><td colspan="3" class="v6-muted">Nenhuma ainda.</td></tr>'}</tbody></table></section>`;
    body.querySelector('#start')?.addEventListener('click', () => guard(async () => {
      await api(`${BASE}/recorder/start`, { method: 'POST' }); render();
    }));
    body.querySelector('#stop')?.addEventListener('click', () => guard(async () => {
      const r = await api(`${BASE}/recorder/stop`, { method: 'POST', timeout: 20000 });
      toast(r.file ? `Gravação salva (${fmtBytes(r.size)})` : 'Gravação parada', 'ok'); render();
    }));
    if (st.recording) {
      tick(() => {
        const c = body.querySelector('#clock');
        if (c) c.textContent = '● ' + fmtLeft(Date.now() / 1000 - startedAt);
      }, 1000);
    }
  }

  const VIEWS = { todos, reminders, habits, timers, clipboard, routines: routinesView, recorder };

  // atualiza quando o backend (voz, agente, agendador) muda algo desta aba
  function onUi(e) {
    const m = e.detail || {};
    if (m.type !== 'productivity.changed') return;
    const d = m.data || {};
    const affects = d.page === tab || (tab === 'timers' && d.timers?.length) || (tab === 'reminders' && d.reminders?.length);
    if (affects && !document.querySelector('.v6-dialog-back')) render();
  }
  window.addEventListener('v6:ui', onUi);

  render();
  return {
    unmount() {
      alive = false;
      clearInterval(ticker);
      window.removeEventListener('v6:ui', onUi);
      document.querySelectorAll('.v6-dialog-back').forEach((d) => d.remove());
    },
  };
}
