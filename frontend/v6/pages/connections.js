// Conexoes (FEATURE_CONNECTORS): WhatsApp (Evolution API), e-mail, GitHub,
// Notion, pasta do PC, Context7 e servidor MCP. Segredos vao para o cofre do
// backend e nunca voltam para a tela. Envio = preview + confirmacao explicita.
import { api, esc, toast, fmtTime } from '../api.js';
import { dialog } from '../dialog.js';

export async function mount(el) {
  let alive = true;
  let kinds = [];
  el.innerHTML = `
    <div class="v6-grid" style="grid-template-columns:minmax(300px,1.3fr) minmax(280px,1fr)">
      <section class="v6-card"><div class="v6-row"><h2 style="flex:1;margin:0">Conexões</h2>
        <select class="v6-select" id="cn-kind" aria-label="Tipo de conexão"></select>
        <button class="v6-btn primary" type="button" id="cn-add">Adicionar</button></div>
        <p class="v6-muted" id="cn-key" style="font-size:11px;margin:6px 0 10px"></p>
        <div id="cn-list"><p class="v6-muted">Carregando…</p></div></section>
      <section>
        <div class="v6-card" id="cn-pending-card"><h2>Aguardando sua confirmação</h2><ul class="v6-list" id="cn-pending"></ul></div>
        <div class="v6-card" style="margin-top:12px"><h2>Resultado</h2><div id="cn-out" class="v6-muted">Escolha uma ação de uma conexão.</div></div>
        <div class="v6-card" style="margin-top:12px"><h2>Histórico</h2><ul class="v6-list" id="cn-log" style="font-size:11px"></ul></div>
      </section>
    </div>`;
  const $ = (s) => el.querySelector(s);

  function form(kind, conn) {
    return kind.fields.map((f) => {
      const val = conn ? (f.secret ? '' : conn.config[f.name] ?? '') : f.default || '';
      const ph = f.secret && conn ? (conn.segredos[f.name] === 'configurado' ? 'configurado — deixe vazio para manter' : 'faltando') : f.placeholder;
      return `<label class="v6-field" style="display:block;margin:8px 0"><span class="v6-muted" style="font-size:11px">${esc(f.label)}${f.required ? '' : ' (opcional)'}</span>
        <input class="v6-input" style="width:100%" name="${esc(f.name)}" type="${f.secret ? 'password' : 'text'}" autocomplete="off"
          value="${esc(val)}" placeholder="${esc(ph || '')}"></label>`;
    }).join('');
  }

  async function edit(kind, conn) {
    const html = `<p class="v6-muted">${esc(kind.descricao)}</p>
      <label style="display:block;margin:8px 0"><span class="v6-muted" style="font-size:11px">Nome</span>
      <input class="v6-input" style="width:100%" name="__name" value="${esc(conn ? conn.name : kind.label)}"></label>${form(kind, conn)}
      <p class="v6-muted" style="font-size:11px">Credenciais ficam criptografadas no backend e nunca voltam para esta tela.</p>`;
    const r = await dialog(conn ? `Editar ${conn.name}` : `Nova conexão: ${kind.label}`, html,
      [{ label: 'Cancelar', value: null }, { label: 'Salvar', value: 'save', cls: 'primary' }]);
    if (!r || r.value !== 'save') return;
    const values = {}; let name = '';
    r.dialog.querySelectorAll('input[name]').forEach((i) => {
      if (i.name === '__name') name = i.value; else if (!(conn && i.type === 'password' && !i.value)) values[i.name] = i.value;
    });
    try {
      const saved = conn
        ? await api(`/api/connections/${conn.id}`, { method: 'PATCH', body: { name, values }, confirm: true })
        : await api('/api/connections', { method: 'POST', body: { kind: kind.id, name, values }, confirm: true });
      toast('Conexão salva; testando…', 'success');
      await load();
      test(saved.id);
    } catch (e) { toast(e.message, 'error'); }
  }

  async function test(id) {
    const b = el.querySelector(`[data-test="${id}"]`); if (b) b.disabled = true;
    try {
      const r = await api(`/api/connections/${id}/test`, { method: 'POST', timeout: 30000 });
      toast(r.ok ? `Funcionando: ${r.mensagem}` : `Falhou: ${r.mensagem}`, r.ok ? 'success' : 'error');
    } catch (e) { toast(e.message, 'error'); }
    load();
  }

  async function action(conn, a) {
    let args = {};
    if (Object.keys(a.params).length) {
      const html = Object.entries(a.params).map(([k, label]) => `<label style="display:block;margin:8px 0"><span class="v6-muted" style="font-size:11px">${esc(label)}</span>
        ${k === 'texto' || k === 'argumentos' ? `<textarea class="v6-textarea" style="width:100%;min-height:80px" name="${esc(k)}"></textarea>` : `<input class="v6-input" style="width:100%" name="${esc(k)}">`}</label>`).join('');
      const r = await dialog(`${conn.name}: ${a.label}`, html, [{ label: 'Cancelar', value: null }, { label: a.write ? 'Ver o que será feito' : 'Executar', value: 'go', cls: 'primary' }]);
      if (!r || r.value !== 'go') return;
      r.dialog.querySelectorAll('[name]').forEach((i) => { if (i.value.trim()) args[i.name] = i.value; });
    }
    if (a.write) {
      try {
        const p = await api(`/api/connections/${conn.id}/preview/${a.name}`, { method: 'POST', body: { args } });
        await confirmPending(p);
      } catch (e) { toast(e.message, 'error'); }
      return;
    }
    $('#cn-out').innerHTML = '<p class="v6-muted">Executando…</p>';
    try {
      const r = await api(`/api/connections/${conn.id}/run/${a.name}`, { method: 'POST', body: { args }, timeout: 30000 });
      if (alive) $('#cn-out').innerHTML = render(r.result);
    } catch (e) { if (alive) $('#cn-out').innerHTML = `<p class="v6-error">${esc(e.message)}</p>`; }
  }

  async function confirmPending(p) {
    const r = await dialog('Confirmar envio', `<p>${esc(p.name)} · ${esc(p.label)}${p.origem === 'agente' ? ' <span class="v6-muted">(pedido pelo agente)</span>' : ''}</p>
      <pre style="white-space:pre-wrap;max-height:260px;overflow:auto;background:rgba(0,0,0,.35);padding:10px;border-radius:6px">${esc(p.preview)}</pre>
      <label class="v6-row" style="margin-top:8px"><input type="checkbox" data-ack> <span>Revisei e quero enviar exatamente isto.</span></label>`,
    [{ label: 'Descartar', value: 'drop' }, { label: 'Agora não', value: null }, { label: 'Enviar', value: 'send', cls: 'danger', disabled: true }]);
    if (r && r.value === 'send') {
      try {
        await api(`/api/connections/confirm/${encodeURIComponent(p.token)}`, { method: 'POST', confirm: true, timeout: 30000 });
        toast('Enviado.', 'success');
      } catch (e) { toast(e.message, 'error'); }
    } else if (r && r.value === 'drop') {
      await api(`/api/connections/pending/${encodeURIComponent(p.token)}`, { method: 'DELETE' }).catch(() => {});
    }
    load();
  }

  function render(v) {
    if (Array.isArray(v)) {
      if (!v.length) return '<p class="v6-muted">Nada encontrado.</p>';
      const keys = Object.keys(v[0]).filter((k) => !['url', 'modificado', 'tamanho', 'pasta'].includes(k)).slice(0, 4);
      return `<ul class="v6-list">${v.slice(0, 50).map((i) => `<li><span class="v6-grow">${keys.map((k, n) => n === 0
        ? (i.url && /^https:\/\//.test(i.url) ? `<a href="${esc(i.url)}" target="_blank" rel="noopener noreferrer">${esc(i[k])}</a>` : `<b>${i.pasta ? '📁 ' : ''}${esc(i[k])}</b>`)
        : `<span class="v6-muted"> · ${esc(typeof i[k] === 'object' ? JSON.stringify(i[k]) : i[k] ?? '')}</span>`).join('')}</span></li>`).join('')}</ul>`;
    }
    if (v && typeof v === 'object' && typeof v.texto === 'string') {
      return `<p class="v6-muted">${esc(v.biblioteca || v.arquivo || '')}</p><pre style="white-space:pre-wrap;max-height:420px;overflow:auto">${esc(v.texto)}</pre>`;
    }
    return `<pre style="white-space:pre-wrap">${esc(JSON.stringify(v, null, 1))}</pre>`;
  }

  async function load() {
    let list; let pend; let log;
    try {
      [list, pend, log] = await Promise.all([api('/api/connections'), api('/api/connections/pending'), api('/api/connections/log?limit=15')]);
    } catch (e) { if (alive) $('#cn-list').innerHTML = `<p class="v6-error">${esc(e.message)}</p>`; return; }
    if (!alive) return;
    const byId = Object.fromEntries(kinds.map((k) => [k.id, k]));
    $('#cn-list').innerHTML = list.connections.length ? list.connections.map((c) => {
      const st = c.last_ok === null ? '<span class="v6-muted">não testada</span>'
        : c.last_ok ? `<span class="v6-ok">● ${esc(c.last_msg || 'ok')}</span>` : `<span class="v6-error">● ${esc(c.last_msg || 'falhou')}</span>`;
      const falta = Object.entries(c.segredos).filter(([, s]) => s === 'faltando').map(([k]) => k);
      return `<div class="v6-card" style="margin:8px 0;padding:10px" data-conn="${c.id}">
        <div class="v6-row"><b style="flex:1">${esc(c.name)}</b><span class="v6-muted" style="font-size:11px">${esc(c.tipo)}</span></div>
        <p style="font-size:12px;margin:4px 0">${st}${c.last_test ? ` <span class="v6-muted">· ${fmtTime(c.last_test)}</span>` : ''}
          ${c.cofre_ok ? '' : ' <span class="v6-error">credencial ilegível (a chave mudou?) — edite e salve de novo</span>'}
          ${falta.length && c.cofre_ok ? ` <span class="v6-muted">· sem ${esc(falta.join(', '))}</span>` : ''}</p>
        <div class="v6-row" style="flex-wrap:wrap;gap:6px">
          ${c.actions.map((a) => `<button class="v6-btn small" type="button" data-act="${esc(a.name)}">${a.write ? '✉ ' : ''}${esc(a.label)}</button>`).join('')}
          <span class="v6-spacer"></span>
          <button class="v6-btn small" type="button" data-test="${c.id}">Testar</button>
          <button class="v6-btn small" type="button" data-edit>Editar</button>
          <button class="v6-btn small danger" type="button" data-del>Remover</button></div></div>`;
    }).join('') : '<p class="v6-muted">Nenhuma conexão. Escolha um tipo e clique em Adicionar.</p>';
    $('#cn-list').querySelectorAll('[data-conn]').forEach((card) => {
      const c = list.connections.find((x) => x.id === Number(card.dataset.conn));
      card.addEventListener('click', async (e) => {
        const b = e.target.closest('button'); if (!b) return;
        if (b.dataset.act) action(c, c.actions.find((a) => a.name === b.dataset.act));
        else if (b.dataset.test) test(c.id);
        else if (b.hasAttribute('data-edit') && byId[c.kind]) edit(byId[c.kind], c);
        else if (b.hasAttribute('data-del')) {
          const r = await dialog(`Remover ${c.name}?`, '<p>A conexão e as credenciais dela serão apagadas do cofre.</p>',
            [{ label: 'Cancelar', value: null }, { label: 'Remover', value: 'del', cls: 'danger' }]);
          if (r && r.value === 'del') {
            try { await api(`/api/connections/${c.id}`, { method: 'DELETE', confirm: true }); load(); } catch (err) { toast(err.message, 'error'); }
          }
        }
      });
    });
    $('#cn-pending').innerHTML = pend.pending.length ? pend.pending.map((p, i) => `<li><span class="v6-grow"><b>${esc(p.name)}</b> · ${esc(p.label)}
      ${p.origem === 'agente' ? '<span class="v6-muted">(agente)</span>' : ''}<br><span class="v6-muted" style="font-size:11px">${esc(p.preview.slice(0, 120))}</span></span>
      <button class="v6-btn small" type="button" data-p="${i}">Revisar</button></li>`).join('') : '<li class="v6-muted">Nada pendente.</li>';
    $('#cn-pending').querySelectorAll('[data-p]').forEach((b) => b.addEventListener('click', () => confirmPending(pend.pending[Number(b.dataset.p)])));
    $('#cn-log').innerHTML = log.length ? log.map((l) => `<li><span class="v6-muted">${fmtTime(l.ts)}</span><span class="v6-grow">${esc(l.action)}${l.dry_run ? ' (preview)' : ''}
      ${l.ok ? '' : '<span class="v6-error">falhou</span>'} · ${esc(l.detail.name || '')} ${esc(l.detail.alvo || '')}</span></li>`).join('') : '<li class="v6-muted">Nada ainda.</li>';
  }

  try {
    const k = await api('/api/connections/kinds');
    kinds = k.kinds;
    $('#cn-kind').innerHTML = kinds.map((x) => `<option value="${esc(x.id)}">${esc(x.label)}</option>`).join('');
    $('#cn-key').textContent = k.chave === 'env'
      ? 'Cofre: chave JARVIS_ENCRYPTION_KEY do .env.'
      : 'Cofre: chave em data/v6-secret.key. Para mais proteção, defina JARVIS_ENCRYPTION_KEY no .env.';
  } catch (e) { $('#cn-list').innerHTML = `<p class="v6-error">${esc(e.message)}</p>`; return { unmount() { alive = false; } }; }
  $('#cn-add').addEventListener('click', () => edit(kinds.find((x) => x.id === $('#cn-kind').value)));
  await load();
  const iv = setInterval(() => { if (!document.hidden) load(); }, 15000); // rascunhos do agente aparecem sozinhos
  return { unmount() { alive = false; clearInterval(iv); } };
}
