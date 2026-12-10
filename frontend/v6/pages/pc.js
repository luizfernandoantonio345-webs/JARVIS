// Meu PC (FEATURE_PC_HEALTH): saude em tempo real, processos, limpeza de
// temporarios e programas da inicializacao. Toda acao que muda o sistema
// passa por simulacao (dry-run) + confirmacao explicita nesta tela.
import { api, esc, toast, fmtBytes, fmtTime } from '../api.js';
import * as events from '../events.js';

const GRADE = { otimo: ['Ótima', 'v6-ok'], bom: ['Boa', 'v6-ok'], atencao: ['Pede atenção', 'v6-warn'], critico: ['Crítica', 'v6-error'] };

function pct(v) { return v == null ? '—' : `${Math.round(v)}%`; }
function rate(b) { return b == null ? '—' : `${fmtBytes(b)}/s`; }
function bar(v, warn = 75, bad = 90) {
  const color = v >= bad ? 'var(--v6-bad)' : v >= warn ? 'var(--v6-warn)' : 'var(--c)';
  return `<div class="v6-bar"><i style="width:${Math.min(100, v || 0)}%;background:${color}"></i></div>`;
}
function uptime(s) {
  const d = Math.floor(s / 86400); const h = Math.floor((s % 86400) / 3600); const m = Math.floor((s % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}min` : `${m}min`;
}

function dialog(title, html, actions) {
  return new Promise((resolve) => {
    const back = document.createElement('div');
    back.className = 'v6-dialog-back';
    back.innerHTML = `<div class="v6-dialog" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <h2>${esc(title)}</h2>${html}
      <div class="v6-row" style="margin-top:14px"><span class="v6-spacer"></span>
      ${actions.map((a, i) => `<button type="button" class="v6-btn ${a.cls || ''}" data-i="${i}" ${a.disabled ? 'disabled data-needs-ack' : ''}>${esc(a.label)}</button>`).join('')}</div></div>`;
    document.body.appendChild(back);
    const done = (v) => { back.remove(); resolve(v); };
    back.addEventListener('click', (e) => {
      if (e.target === back) return done(null);
      const b = e.target.closest('[data-i]');
      if (b) done({ value: actions[Number(b.dataset.i)].value, dialog: back });
    });
    back.addEventListener('change', (e) => {
      // botao de confirmar so libera com a caixa "entendi" marcada
      if (e.target.matches('[data-ack]')) {
        back.querySelectorAll('[data-needs-ack]').forEach((b) => { b.disabled = !e.target.checked; });
      }
    });
    back.querySelectorAll('button')[actions.length - 1]?.focus();
    back.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); done(null); } });
  });
}

export function mount(el, ctx) {
  let alive = true;
  let procSort = 'cpu';
  el.innerHTML = `
    <div class="v6-grid" style="grid-template-columns:repeat(auto-fill,minmax(250px,1fr))">
      <section class="v6-card" id="pc-health"><h2>Saúde</h2><p class="v6-muted">Medindo…</p></section>
      <section class="v6-card" id="pc-cpu"><h2>CPU</h2></section>
      <section class="v6-card" id="pc-ram"><h2>Memória</h2></section>
      <section class="v6-card" id="pc-net"><h2>Rede e disco</h2></section>
    </div>
    <section class="v6-card" style="margin-top:12px"><h2>Discos</h2><div id="pc-disks"></div></section>
    <section class="v6-card" style="margin-top:12px">
      <div class="v6-row"><h2 style="margin:0">Processos</h2><span class="v6-spacer"></span>
        <select class="v6-select" id="pc-sort" aria-label="Ordenar"><option value="cpu">por CPU</option><option value="mem">por memória</option></select>
        <button class="v6-btn small" id="pc-proc-refresh" type="button">Atualizar</button></div>
      <div id="pc-procs" style="margin-top:8px"><p class="v6-muted">Carregando…</p></div></section>
    <section class="v6-card" style="margin-top:12px">
      <div class="v6-row"><h2 style="margin:0">Limpeza de temporários</h2><span class="v6-spacer"></span>
        <label class="v6-muted">sem uso há <input class="v6-input" id="pc-age" type="number" min="1" value="24" style="width:64px"> h</label>
        <button class="v6-btn primary" id="pc-plan" type="button">Simular limpeza</button></div>
      <div id="pc-clean" style="margin-top:8px"><p class="v6-muted">A simulação lista exatamente o que seria apagado. Nada é apagado sem você confirmar.</p></div></section>
    <section class="v6-card" style="margin-top:12px"><h2>Programas na inicialização</h2><div id="pc-startup"><p class="v6-muted">Carregando…</p></div></section>
    <section class="v6-card" style="margin-top:12px"><h2>Histórico de ações</h2><div id="pc-log"></div></section>`;
  const $ = (s) => el.querySelector(s);

  function guard(fn) { return async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, 'error'); } }; }

  // ── tempo real ───────────────────────────────────────────────────────────
  function drawSnap(s) {
    if (!alive) return;
    const h = s.health;
    const [label, cls] = GRADE[h.grade] || [h.grade, ''];
    $('#pc-health').innerHTML = `<h2>Saúde</h2>
      <div class="v6-row"><span class="v6-big ${cls}">${h.score}</span><span class="${cls}">${label}</span></div>
      <ul class="v6-list" style="margin-top:8px">${h.issues.slice(0, 4).map((i) =>
        `<li><span class="v6-grow"><b>${esc(i.message)}</b><br><span class="v6-muted">${esc(i.tip)}</span></span><span class="v6-muted">−${i.points}</span></li>`).join('')
        || '<li class="v6-muted">Nada fora do normal.</li>'}</ul>
      <p class="v6-muted" style="margin-top:6px">${esc(s.os.system)} ${esc(s.os.release)} · ligado há ${uptime(s.os.uptime_s)}</p>`;
    const c = s.cpu;
    $('#pc-cpu').innerHTML = `<h2>CPU</h2><div class="v6-row"><span class="v6-big">${pct(c.percent)}</span>
      <span class="v6-muted">${c.cores || '?'} núcleos / ${c.threads} threads${c.freq_mhz ? ` · ${(c.freq_mhz / 1000).toFixed(1)} GHz` : ''}${c.temp_c ? ` · ${c.temp_c} °C` : ''}</span></div>
      ${bar(c.percent)}
      <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(18px,1fr));gap:2px;margin-top:8px;height:34px;align-items:end">
      ${c.per_core.map((v) => `<i title="${Math.round(v)}%" style="display:block;height:${Math.max(4, v)}%;background:var(--c);opacity:${0.35 + v / 160}"></i>`).join('')}</div>`;
    const r = s.ram;
    $('#pc-ram').innerHTML = `<h2>Memória</h2><div class="v6-row"><span class="v6-big">${pct(r.percent)}</span>
      <span class="v6-muted">${fmtBytes(r.used)} de ${fmtBytes(r.total)}</span></div>${bar(r.percent, 70, 90)}
      ${s.swap.total ? `<p class="v6-muted" style="margin-top:8px">Swap ${pct(s.swap.percent)} (${fmtBytes(s.swap.used)})</p>` : ''}
      ${s.battery ? `<p class="v6-muted" style="margin-top:4px">Bateria ${pct(s.battery.percent)} ${s.battery.plugged ? '· carregando' : ''}</p>` : ''}`;
    $('#pc-net').innerHTML = `<h2>Rede e disco</h2><dl class="v6-kv">
      <dt>Download</dt><dd>${rate(s.net.down_bps)}</dd><dt>Upload</dt><dd>${rate(s.net.up_bps)}</dd>
      <dt>Leitura</dt><dd>${rate(s.disk_io.read_bps)}</dd><dt>Escrita</dt><dd>${rate(s.disk_io.write_bps)}</dd>
      <dt>Processos</dt><dd>${s.processes.count}</dd>${c.load ? `<dt>Carga</dt><dd>${c.load.join(' · ')}</dd>` : ''}</dl>`;
    $('#pc-disks').innerHTML = `<table class="v6-table"><thead><tr><th>Unidade</th><th>Uso</th><th></th><th>Livre</th><th>Total</th></tr></thead><tbody>
      ${s.disks.map((d) => `<tr><td>${esc(d.mount)}${d.system ? ' <span class="v6-badge v6-muted">sistema</span>' : ''}</td>
        <td style="width:40%">${bar(d.percent, 85, 95)}</td><td>${pct(d.percent)}</td><td>${fmtBytes(d.free)}</td><td>${fmtBytes(d.total)}</td></tr>`).join('')}</tbody></table>`;
  }

  // ── processos ────────────────────────────────────────────────────────────
  const loadProcs = guard(async () => {
    const rows = await api(`/api/pc/processes?sort=${procSort}&limit=40`);
    if (!alive) return;
    $('#pc-procs').innerHTML = `<table class="v6-table"><thead><tr><th>Processo</th><th>PID</th><th>CPU</th><th>Memória</th><th></th></tr></thead><tbody>
      ${rows.map((p) => `<tr><td>${esc(p.name)}</td><td class="v6-muted">${p.pid}</td><td>${p.cpu.toFixed(1)}%</td>
        <td>${fmtBytes(p.rss)} <span class="v6-muted">(${p.mem_percent}%)</span></td>
        <td>${p.protected ? `<span class="v6-muted" title="${esc(p.protected)}">protegido</span>`
          : `<button class="v6-btn small danger" type="button" data-kill="${p.pid}">Encerrar…</button>`}</td></tr>`).join('')}</tbody></table>`;
  });

  async function killFlow(pid) {
    const p = await api(`/api/pc/processes/${pid}`);
    if (p.protected) { toast(`Protegido: ${p.reason}`, 'warn'); return; }
    const res = await dialog('Encerrar processo', `
      <p class="v6-warn" style="margin-bottom:8px">Simulação: nada foi feito ainda.</p>
      <dl class="v6-kv"><dt>Programa</dt><dd>${esc(p.name)} (pid ${p.pid})</dd><dt>Executável</dt><dd>${esc(p.exe || '—')}</dd>
      <dt>Comando</dt><dd style="overflow-wrap:anywhere">${esc(p.cmdline || '—')}</dd><dt>Memória</dt><dd>${fmtBytes(p.rss)}</dd>
      <dt>Filhos</dt><dd>${p.children}</dd><dt>Iniciado</dt><dd>${fmtTime(p.create_time)}</dd></dl>
      <p style="margin-top:10px">${esc(p.will)}</p>
      <p class="v6-muted">Trabalho não salvo nesse programa pode ser perdido.</p>
      <label class="v6-row" style="margin-top:8px"><input type="checkbox" data-force> forçar se não fechar em 5 s</label>
      <label class="v6-row"><input type="checkbox" data-ack> Entendi, pode encerrar</label>`,
    [{ label: 'Cancelar', value: false }, { label: 'Encerrar', value: true, cls: 'danger', disabled: true }]);
    if (!res || !res.value) return;
    const force = res.dialog.querySelector('[data-force]').checked;
    const r = await api(`/api/pc/processes/${pid}/terminate`, { method: 'POST', confirm: true, body: { token: p.token, confirm: true, force } });
    toast(r.ok ? `${r.name}: ${r.result}` : r.result, r.ok ? 'ok' : 'warn');
    loadProcs(); loadLog();
  }

  // ── limpeza ──────────────────────────────────────────────────────────────
  function drawPlan(plan) {
    $('#pc-clean').innerHTML = plan.count ? `
      <p><b>${plan.count}</b> arquivos, <b>${fmtBytes(plan.bytes)}</b>, sem uso há mais de ${plan.min_age_hours} h${plan.truncated ? ' (lista limitada)' : ''}.
      <span class="v6-muted">Simulação: nada foi apagado.</span></p>
      <table class="v6-table" style="margin-top:6px"><thead><tr><th>Pasta</th><th>Arquivos</th><th>Tamanho</th></tr></thead><tbody>
      ${plan.roots.map((r) => `<tr><td>${esc(r.path)}</td><td>${r.count}</td><td>${fmtBytes(r.bytes)}</td></tr>`).join('')}</tbody></table>
      <details style="margin-top:6px"><summary class="v6-muted">Maiores arquivos (${plan.largest.length})</summary>
      <ul class="v6-list" style="margin-top:6px;font-size:11px">${plan.largest.map((f) => `<li><span class="v6-grow">${esc(f.path)}</span><span>${fmtBytes(f.bytes)}</span></li>`).join('')}</ul></details>
      <div class="v6-row" style="margin-top:8px"><button class="v6-btn danger" type="button" id="pc-exec">Apagar ${plan.count} arquivos…</button>
      <span class="v6-muted">A simulação vale por 10 minutos.</span></div>`
      : `<p class="v6-ok">Nenhum temporário com mais de ${plan.min_age_hours} h. Pastas verificadas: ${plan.scanned_roots.map(esc).join(', ')}</p>`;
    $('#pc-exec')?.addEventListener('click', guard(async () => {
      const res = await dialog('Confirmar limpeza', `
        <p>Vou apagar <b>${plan.count}</b> arquivos (${fmtBytes(plan.bytes)}) destas pastas temporárias:</p>
        <ul class="v6-list" style="margin:8px 0">${plan.roots.map((r) => `<li>${esc(r.path)} — ${r.count} arquivos</li>`).join('')}</ul>
        <p class="v6-muted">Só arquivos desta lista. Cada um é conferido de novo antes de apagar; o que mudou desde a simulação fica.</p>
        <label class="v6-row" style="margin-top:8px"><input type="checkbox" data-ack> Entendi, pode apagar</label>`,
      [{ label: 'Cancelar', value: false }, { label: 'Apagar', value: true, cls: 'danger', disabled: true }]);
      if (!res || !res.value) return;
      const r = await api('/api/pc/cleanup/execute', { method: 'POST', confirm: true, timeout: 120000, body: { plan_id: plan.plan_id, confirm: true } });
      $('#pc-clean').innerHTML = `<p class="v6-ok">${r.deleted} arquivos apagados, ${fmtBytes(r.freed_bytes)} liberados.
        ${r.skipped ? `<span class="v6-muted">${r.skipped} ficaram (em uso ou mudaram).</span>` : ''}</p>`;
      toast(`Limpeza: ${fmtBytes(r.freed_bytes)} liberados`, 'ok');
      loadLog();
    }));
  }
  const runPlan = guard(async () => {
    $('#pc-clean').innerHTML = '<p class="v6-muted">Simulando…</p>';
    drawPlan(await api('/api/pc/cleanup/plan', { method: 'POST', timeout: 120000, body: { min_age_hours: Number($('#pc-age').value) || 24 } }));
  });

  // ── inicializacao ────────────────────────────────────────────────────────
  const loadStartup = guard(async () => {
    const data = await api('/api/pc/startup');
    if (!alive) return;
    const rows = data.entries.filter((e) => e.active_here);
    $('#pc-startup').innerHTML = rows.length ? `<table class="v6-table"><thead><tr><th>Programa</th><th>Origem</th><th>Estado</th><th></th></tr></thead><tbody>
      ${rows.map((e) => `<tr><td title="${esc(e.command)}">${esc(e.name)}</td><td class="v6-muted">${esc(e.source)}</td>
        <td>${e.enabled ? '<span class="v6-ok">ativo</span>' : '<span class="v6-muted">desativado</span>'}</td>
        <td>${e.manageable ? `<button class="v6-btn small" type="button" data-startup="${esc(e.id)}" data-enable="${e.enabled ? 0 : 1}">${e.enabled ? 'Desativar…' : 'Ativar…'}</button>`
          : `<span class="v6-muted" title="${esc(e.protected || '')}">protegido</span>`}</td></tr>`).join('')}</tbody></table>`
      : '<p class="v6-muted">Nenhum programa na inicialização.</p>';
  });

  async function startupFlow(id, enable) {
    const p = await api('/api/pc/startup/preview', { method: 'POST', body: { id, enable } });
    if (!p.token) { toast(p.will || p.protected || 'Nada a fazer', 'warn'); return; }
    const res = await dialog(enable ? 'Ativar na inicialização' : 'Desativar na inicialização', `
      <p class="v6-warn" style="margin-bottom:8px">Simulação: nada foi feito ainda.</p>
      <dl class="v6-kv"><dt>Programa</dt><dd>${esc(p.name)}</dd><dt>Comando</dt><dd style="overflow-wrap:anywhere">${esc(p.command || '—')}</dd>
      <dt>Onde</dt><dd style="overflow-wrap:anywhere">${esc(p.path)}</dd></dl>
      <p style="margin-top:10px">${esc(p.will)}</p>
      <label class="v6-row" style="margin-top:8px"><input type="checkbox" data-ack> Confirmo</label>`,
    [{ label: 'Cancelar', value: false }, { label: enable ? 'Ativar' : 'Desativar', value: true, cls: 'primary', disabled: true }]);
    if (!res || !res.value) return;
    const r = await api('/api/pc/startup/apply', { method: 'POST', confirm: true, body: { id, enable, token: p.token, confirm: true } });
    toast(`${p.name}: ${enable ? 'ativado' : 'desativado'}`, 'ok');
    console.info('[v6] inicializacao', r.done);
    loadStartup(); loadLog();
  }

  // ── log ──────────────────────────────────────────────────────────────────
  const loadLog = guard(async () => {
    const rows = (await api('/api/pc/log?limit=30')).filter((r) => !r.dry_run).slice(0, 10);
    if (!alive) return;
    $('#pc-log').innerHTML = rows.length ? `<ul class="v6-list">${rows.map((r) => `<li><span class="${r.ok ? 'v6-ok' : 'v6-error'}">${r.ok ? '✓' : '✕'}</span>
      <span class="v6-grow">${esc(r.action)} — ${esc(JSON.stringify(r.detail).slice(0, 160))}</span><span class="v6-muted">${fmtTime(r.ts)}</span></li>`).join('')}</ul>`
      : '<p class="v6-muted">Nenhuma ação executada ainda.</p>';
  });

  // ── eventos ──────────────────────────────────────────────────────────────
  el.addEventListener('click', (e) => {
    const k = e.target.closest('[data-kill]');
    if (k) guard(killFlow)(Number(k.dataset.kill));
    const s = e.target.closest('[data-startup]');
    if (s) guard(startupFlow)(s.dataset.startup, s.dataset.enable === '1');
  });
  $('#pc-sort').addEventListener('change', (e) => { procSort = e.target.value; loadProcs(); });
  $('#pc-proc-refresh').addEventListener('click', loadProcs);
  $('#pc-plan').addEventListener('click', runPlan);

  const off = events.on('pc', (msg) => { if (msg.type === 'pc.snapshot') drawSnap(msg.data); });
  guard(async () => drawSnap(await api('/api/pc/snapshot')))();
  loadProcs(); loadStartup(); loadLog();
  // processos: a cada 5 s (mais pesado que o snapshot)
  const procTimer = setInterval(() => { if (!document.querySelector('.v6-dialog-back')) loadProcs(); }, 5000);

  if (ctx.pending && ctx.pending.cleanup_plan) {
    guard(async () => drawPlan(await api(`/api/pc/cleanup/plan/${encodeURIComponent(ctx.pending.cleanup_plan)}`)))();
    $('#pc-clean').scrollIntoView({ block: 'center' });
  }

  return {
    unmount() {
      alive = false;
      off();
      clearInterval(procTimer);
      document.querySelectorAll('.v6-dialog-back').forEach((d) => d.remove());
    },
  };
}
