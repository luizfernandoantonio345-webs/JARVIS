/*
 * Arquivos soltos na conversa: arrastar, colar (Ctrl+V) ou escolher no clipe.
 * O arquivo vai para /x/arquivos_soltos/enviar e as perguntas seguintes o usam.
 */
(function () {
  'use strict';
  const ROTA = '/x/arquivos_soltos';
  const MAX = 25 * 1024 * 1024;
  // tipos escritos um a um: com "image/*" o iPhone entrega HEIC em vez de JPG
  const ACEITA = '.pdf,.docx,.xlsx,.csv,.tsv,.txt,.md,.json,.xml,.py,.js,.ts,.html,.css,.sql,.log,.yml,.yaml,' +
    'image/jpeg,image/png,image/webp,image/gif,.mp3,.m4a,.wav,.ogg,.opus,.flac,.aac,audio/*';
  const html = document.documentElement;
  const caixa = document.getElementById('cmdinput');
  const campo = document.getElementById('cmdtext');
  if (!caixa || !campo) return;

  /* global _sessionId, _bearerHeaders, showToast */
  const sessao = () => { try { return _sessionId || 'jarvis'; } catch (_) { return 'jarvis'; } };
  const dizer = (t, tipo) => { if (typeof showToast === 'function') showToast(t, tipo || 'info', 5000); };
  const tamanho = (b) => (b >= 1048576 ? `${(b / 1048576).toFixed(1).replace('.', ',')} MB` : `${Math.max(1, Math.round(b / 1024))} KB`);

  // ── peças da tela ──
  const bandeja = document.createElement('div');
  bandeja.id = 'as-bandeja';
  bandeja.setAttribute('role', 'status');
  bandeja.setAttribute('aria-label', 'Arquivos da conversa');
  document.body.appendChild(bandeja);

  const escolher = document.createElement('input');
  escolher.type = 'file';
  escolher.multiple = true;
  escolher.accept = ACEITA;
  escolher.hidden = true;
  escolher.addEventListener('change', () => { enviarTodos(escolher.files); escolher.value = ''; });
  document.body.appendChild(escolher);

  const clipe = document.createElement('button');
  clipe.id = 'as-clipe';
  clipe.type = 'button';
  clipe.title = 'Anexar arquivo (PDF, foto, planilha, áudio)';
  clipe.setAttribute('aria-label', clipe.title);
  clipe.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" ' +
    'stroke-linejoin="round" aria-hidden="true"><path d="M20.5 11.5 12 20a5.5 5.5 0 0 1-7.8-7.8l8.6-8.6a3.7 3.7 0 0 1 5.2 5.2l-8.6 8.6a1.8 1.8 0 0 1-2.6-2.6l7.9-7.9"/></svg>';
  clipe.addEventListener('click', () => escolher.click());
  // Enter/Espaço no botão não podem virar comando nem ligar o microfone
  clipe.addEventListener('keydown', (e) => e.stopPropagation());
  bandeja.addEventListener('keydown', (e) => e.stopPropagation());

  function posicionar() {
    const soRosto = html.classList.contains('nv-so-rosto') && !html.classList.contains('nv-digitando');
    clipe.classList.toggle('as-solto', soRosto);
    const pai = soRosto ? document.body : caixa;
    if (clipe.parentNode !== pai) pai.insertBefore(clipe, soRosto ? null : campo);
    // só mexe na classe quando muda: classList avisa o observador mesmo sem mudança, e isso virava laço sem fim
    const tem = bandeja.childElementCount > 0;
    if (html.classList.contains('as-tem') !== tem) html.classList.toggle('as-tem', tem);
    if (!tem) return;
    const base = soRosto ? document.getElementById('pttBtn') : caixa;
    const r = base.getBoundingClientRect();
    bandeja.style.bottom = `${Math.max(8, Math.round(innerHeight - r.top + 10))}px`;
    html.style.setProperty('--as-alto', `${bandeja.offsetHeight + 8}px`);
  }
  new MutationObserver(posicionar).observe(html, { attributes: true, attributeFilter: ['class'] });
  addEventListener('resize', posicionar);

  function cartao(nome) {
    const el = document.createElement('div');
    el.className = 'as-item';
    el.innerHTML = '<div class="as-txt"><span class="as-nome"></span><span class="as-info"></span></div>' +
      '<button type="button">✕</button><i class="as-barra"></i>';
    el.querySelector('.as-nome').textContent = nome;
    el.title = nome;
    const b = el.querySelector('button');
    b.setAttribute('aria-label', `Tirar ${nome}`);
    b.addEventListener('click', () => tirar(el));
    bandeja.appendChild(el);
    posicionar();
    return el;
  }
  function estado(el, classe, info) {
    el.classList.remove('as-lendo', 'as-erro', 'as-enviando');
    if (classe) el.classList.add(classe);
    el.querySelector('.as-info').textContent = info;
    if (classe !== 'as-enviando') el.querySelector('.as-barra').style.width = '';
    posicionar();
  }
  function mostrar(el, m) {
    el.dataset.id = m.id;
    if (m.estado === 'lendo') {
      estado(el, 'as-lendo', m.tipo === 'audio' ? 'Ouvindo o áudio...' : 'Lendo...');
      vigiar();
    } else if (m.estado === 'erro') estado(el, 'as-erro', m.erro);
    else {
      estado(el, '', [m.resumo, tamanho(m.bytes)].filter(Boolean).join(' · ') + (m.nota ? ` · ${m.nota}` : ''));
      el.title = m.nota ? `${m.nome}: ${m.nota}` : m.nome;
    }
  }
  function sumir(el) { el.remove(); posicionar(); }

  async function tirar(el) {
    if (el._xhr) { el._xhr.abort(); sumir(el); return; }
    if (!el.dataset.id) { sumir(el); return; }
    try {
      const r = await fetch(`${ROTA}/${el.dataset.id}?sessao=${encodeURIComponent(sessao())}`, { method: 'DELETE' });
      if (!r.ok && r.status !== 404) throw new Error();
      sumir(el);
      campo.focus({ preventScroll: true });
    } catch (_) { dizer('Não consegui tirar o arquivo agora.', 'error'); }
  }

  // ── envio ──
  function motivo(xhr) {
    let d = {};
    try { d = JSON.parse(xhr.responseText); } catch (_) { /* resposta sem JSON */ }
    if (xhr.status === 413) return `O PC recusou: o limite de envio está em ${tamanho(d.max_bytes || MAX)}.`;
    if (xhr.status === 401 || xhr.status === 403) return 'O PC recusou o envio: este aparelho precisa ser autorizado.';
    return typeof d.detail === 'string' ? d.detail : 'Não consegui enviar o arquivo.';
  }
  function enviar(f) {
    return new Promise((pronto) => {
      const el = cartao(f.name || 'imagem colada.png');
      if (f.size > MAX) { estado(el, 'as-erro', 'Esse arquivo passa de 25 MB.'); pronto(); return; }
      if (!f.size) { estado(el, 'as-erro', 'Esse arquivo está vazio.'); pronto(); return; }
      const fd = new FormData();
      fd.append('sessao', sessao());
      fd.append('arquivo', f, f.name || 'imagem colada.png');
      const x = new XMLHttpRequest();          // o fetch não informa o progresso do envio
      el._xhr = x;
      x.open('POST', `${ROTA}/enviar`);
      try { Object.entries(_bearerHeaders()).forEach(([k, v]) => x.setRequestHeader(k, v)); } catch (_) { /* sem token */ }
      estado(el, 'as-enviando', 'Enviando...');
      x.upload.onprogress = (e) => {
        if (!e.lengthComputable) return;
        const p = Math.round((e.loaded / e.total) * 100);
        el.querySelector('.as-barra').style.width = `${p}%`;
        el.querySelector('.as-info').textContent = p < 100 ? `Enviando... ${p}%` : 'Lendo...';
      };
      x.onload = () => {
        el._xhr = null;
        if (x.status === 200) mostrar(el, JSON.parse(x.responseText));
        else estado(el, 'as-erro', motivo(x));
        pronto();
      };
      x.onerror = () => { el._xhr = null; estado(el, 'as-erro', 'Sem conexão com o PC.'); pronto(); };
      x.onabort = () => pronto();
      x.send(fd);
    });
  }
  async function enviarTodos(lista) {
    const fs = [...lista];
    if (!fs.length) return;
    if (fs.length > 5) dizer('Leio até 5 arquivos por conversa; peguei os 5 primeiros.', 'warn');
    for (const f of fs.slice(0, 5)) await enviar(f);      // um por vez: a ordem é a da bandeja
    if (matchMedia('(pointer: fine)').matches) { caixa.classList.add('show'); campo.focus({ preventScroll: true }); }
  }

  // ── estado no servidor: leitura demorada, "esquece o arquivo", recarga da página ──
  let relogio = 0;
  async function conferir() {
    let d;
    try {
      const r = await fetch(`${ROTA}/lista?sessao=${encodeURIComponent(sessao())}`);
      if (!r.ok) return;
      d = await r.json();
    } catch (_) { return; }
    const daqui = new Map(d.arquivos.map((m) => [m.id, m]));
    bandeja.querySelectorAll('.as-item[data-id]').forEach((el) => {
      const m = daqui.get(el.dataset.id);
      if (m) { mostrar(el, m); daqui.delete(m.id); } else sumir(el);
    });
    if (!bandeja.querySelector('.as-enviando')) daqui.forEach((m) => mostrar(cartao(m.nome), m));
  }
  function vigiar() {
    clearTimeout(relogio);
    relogio = setTimeout(conferir, 1500);
  }
  setTimeout(conferir, 1200);                             // a sessão chega pelo WebSocket logo depois de abrir
  // "esquece o arquivo" apaga no servidor: confere quando chega resposta nova
  const resposta = document.getElementById('restext');
  if (resposta) {
    new MutationObserver(() => { if (bandeja.querySelector('.as-item[data-id]')) vigiar(); })
      .observe(resposta, { childList: true, characterData: true, subtree: true });
  }

  // ── arrastar: antes do app.js, que mandava o começo do arquivo para a análise de código ──
  const zona = document.getElementById('dropZone');
  if (zona) zona.innerHTML = '<span>SOLTE O ARQUIVO AQUI</span><small>PDF, Word, planilha, texto, foto ou áudio, até 25 MB. Fica só neste PC.</small>';
  const temArquivo = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  const ouvir = (tipo, fn) => addEventListener(tipo, (e) => {
    if (!temArquivo(e)) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    fn(e);
  }, true);
  ouvir('dragover', (e) => { e.dataTransfer.dropEffect = 'copy'; zona?.classList.add('active'); });
  ouvir('dragleave', (e) => { if (!e.relatedTarget) zona?.classList.remove('active'); });
  ouvir('drop', (e) => {
    zona?.classList.remove('active');
    if (!e.dataTransfer.files.length) { dizer('Pasta eu não leio: solte os arquivos de dentro.', 'warn'); return; }
    enviarTodos(e.dataTransfer.files);
  });

  // ── colar: com texto junto (cópia do Excel ou do Word), fica o texto ──
  addEventListener('paste', (e) => {
    const d = e.clipboardData;
    if (!d || !d.files.length || d.getData('text/plain')) return;
    e.preventDefault();
    enviarTodos(d.files);
  }, true);

  posicionar();
})();
