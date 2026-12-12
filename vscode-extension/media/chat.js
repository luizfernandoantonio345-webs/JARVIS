// Painel de chat (roda dentro da webview). Fala com extension.js por postMessage.
(function () {
  'use strict';
  const vscode = acquireVsCodeApi();
  const $msgs = document.getElementById('mensagens');
  const $vazio = document.getElementById('vazio');
  const $passo = document.getElementById('passo');
  const $form = document.getElementById('form');
  const $entrada = document.getElementById('entrada');
  const $enviar = document.getElementById('enviar');
  const $parar = document.getElementById('parar');

  // histórico guardado pela própria webview (sobrevive a recarregar a janela)
  let historico = (vscode.getState() || {}).historico || [];
  let atual = null; // { el, texto } da resposta em andamento

  function salvar() {
    vscode.setState({ historico: historico.slice(-60) });
  }

  // ── markdown mínimo e seguro (tudo é escapado antes) ──────────────────────
  function esc(s) {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function inline(s) {
    return esc(s)
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<em>$2</em>')
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2">$1</a>');
  }
  function markdown(texto) {
    const linhas = texto.replace(/\r/g, '').split('\n');
    const out = [];
    let lista = null; // 'ul' | 'ol'
    const fecharLista = () => { if (lista) { out.push(`</${lista}>`); lista = null; } };
    for (let i = 0; i < linhas.length; i++) {
      const l = linhas[i];
      const cerca = l.match(/^\s*(```|~~~)\s*([\w+-]*)/);
      if (cerca) {
        fecharLista();
        const corpo = [];
        i++;
        while (i < linhas.length && !linhas[i].trim().startsWith(cerca[1])) corpo.push(linhas[i++]);
        out.push(`<pre><code>${esc(corpo.join('\n'))}</code></pre>`);
        continue;
      }
      let m;
      if ((m = l.match(/^\s*#{1,6}\s+(.*)/))) { fecharLista(); out.push(`<p class="titulo">${inline(m[1])}</p>`); continue; }
      if ((m = l.match(/^\s*[-*•]\s+(.*)/))) {
        if (lista !== 'ul') { fecharLista(); out.push('<ul>'); lista = 'ul'; }
        out.push(`<li>${inline(m[1])}</li>`); continue;
      }
      if ((m = l.match(/^\s*\d+[.)]\s+(.*)/))) {
        if (lista !== 'ol') { fecharLista(); out.push('<ol>'); lista = 'ol'; }
        out.push(`<li>${inline(m[1])}</li>`); continue;
      }
      fecharLista();
      if (l.trim()) out.push(`<p>${inline(l)}</p>`);
    }
    fecharLista();
    return out.join('');
  }

  // ── tela ─────────────────────────────────────────────────────────────────
  function bolha(papel, texto) {
    $vazio.hidden = true;
    const el = document.createElement('div');
    el.className = `msg ${papel}`;
    if (papel === 'usuario') el.textContent = texto;
    else el.innerHTML = markdown(texto);
    $msgs.appendChild(el);
    el.scrollIntoView({ block: 'end' });
    return el;
  }

  function ocupado(sim) {
    $parar.hidden = !sim;
    $enviar.disabled = sim;
    if (!sim) $passo.hidden = true;
  }

  function redesenhar() {
    $msgs.querySelectorAll('.msg').forEach((e) => e.remove());
    $vazio.hidden = historico.length > 0;
    for (const h of historico) bolha(h.papel, h.texto);
  }

  function evento(ev) {
    if (!atual) return;
    switch (ev.type) {
      case 'token': atual.texto += ev.content || ''; break;
      case 'turbo': atual.texto = ev.response || ''; break;
      case 'reset': atual.texto = ''; break;
      case 'step':
        $passo.textContent = ev.texto || '';
        $passo.hidden = ev.estado !== 'ativo' || !ev.texto;
        return;
      case 'error':
        atual.texto += (atual.texto ? '\n\n' : '') + `⚠️ ${ev.detail || 'erro desconhecido'}`;
        atual.el.classList.add('erro');
        break;
      default: return; // plan, sources, done
    }
    atual.el.innerHTML = markdown(atual.texto) || '<span class="digitando">…</span>';
    atual.el.scrollIntoView({ block: 'end' });
  }

  window.addEventListener('message', ({ data: m }) => {
    switch (m.tipo) {
      case 'usuario':
        historico.push({ papel: 'usuario', texto: m.texto });
        bolha('usuario', m.texto);
        salvar();
        break;
      case 'inicio': {
        const el = bolha('jarvis', '');
        el.innerHTML = '<span class="digitando">…</span>';
        atual = { el, texto: '' };
        ocupado(true);
        break;
      }
      case 'evento': evento(m.ev); break;
      case 'fim':
        if (atual) {
          if (!atual.texto) { atual.texto = '(interrompido)'; atual.el.innerHTML = markdown(atual.texto); }
          historico.push({ papel: 'jarvis', texto: atual.texto });
          salvar();
        }
        atual = null;
        ocupado(false);
        break;
      case 'diagnostico': { // o teste de integração pergunta o que está na tela
        const bolhas = [...$msgs.querySelectorAll('.msg')];
        vscode.postMessage({
          tipo: 'diagnostico',
          bolhas: bolhas.map((b) => ({ classe: b.className, texto: b.textContent })),
          ocupado: !$parar.hidden,
        });
        break;
      }
      case 'limpar':
        historico = [];
        salvar();
        redesenhar();
        ocupado(false);
        $entrada.focus();
        break;
    }
  });

  // ── entrada ──────────────────────────────────────────────────────────────
  function enviar() {
    const texto = $entrada.value.trim();
    if (!texto || $enviar.disabled) return;
    $entrada.value = '';
    historico.push({ papel: 'usuario', texto });
    bolha('usuario', texto);
    salvar();
    vscode.postMessage({ tipo: 'enviar', texto });
  }
  $form.addEventListener('submit', (e) => { e.preventDefault(); enviar(); });
  $entrada.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); enviar(); }
  });
  $parar.addEventListener('click', () => vscode.postMessage({ tipo: 'parar' }));

  redesenhar();
  vscode.postMessage({ tipo: 'pronto' });
})();
