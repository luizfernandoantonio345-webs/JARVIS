/*
 * O que a Sexta-Feira sabe do Senhor: ver, buscar, corrigir e apagar
 * (backend/extras/memoria_editavel.py). Abre por "abre a memória", pelo botão da
 * barra de cima e pelas configurações. Só no PC. Tudo que vem do servidor entra
 * com textContent.
 */
(function () {
  'use strict';
  let painel = null, lista = null, aviso = null, abas = null, busca = null, conta = null, plano = null;
  let categoria = 'fatos', voltarPara = null, pedido = 0, espera = 0;

  function el(tag, cls, texto) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texto != null) e.textContent = texto;
    if (tag === 'button') e.type = 'button';
    return e;
  }

  function botao(texto, acao, cls, rotulo) {
    const b = el('button', cls || '', texto);
    if (rotulo) b.setAttribute('aria-label', rotulo);
    b.addEventListener('click', () => acao(b));
    return b;
  }

  async function api(caminho, corpo) {
    const r = await fetch('/x/memoria_editavel' + caminho, {
      signal: AbortSignal.timeout(60000),
      ...(corpo && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corpo) }),
    });
    if (r.ok) return r;
    const d = await r.json().catch(() => ({}));
    throw new Error(r.status === 403 ? 'A memória só abre no computador.' :
      typeof d.detail === 'string' ? d.detail : 'Não consegui agora. Confira se a Sexta-Feira está ligada.');
  }
  const dados = async (caminho, corpo) => (await api(caminho, corpo)).json();

  function dizer(texto, ruim, desfazer) {
    aviso.replaceChildren(el('span', '', texto || ''));
    aviso.hidden = !texto;
    aviso.classList.toggle('me-ruim', !!ruim);
    if (desfazer) {
      aviso.append(botao('Desfazer', (b) => fazer(b, async () => {
        dizer((await dados('/desfazer/' + desfazer, {})).texto);
        await carregar();
      })));
    }
  }

  async function fazer(b, f) {
    b.disabled = true;
    try { await f(); } catch (e) { dizer(e.name === 'TimeoutError' ? 'Demorou demais. Tente de novo.' : e.message, true); }
    b.disabled = false;
    if (painel && !painel.parentNode.hidden && !painel.contains(document.activeElement)) painel.focus();
  }

  function linha(x) {
    const li = el('li', 'me-item');
    const corpo = el('div', 'me-corpo');
    const quando = x.data ? new Date(x.data * 1000).toLocaleDateString('pt-BR') : '';
    if (x.detalhe && x.categoria !== 'conversas') corpo.append(el('b', '', x.detalhe));
    corpo.append(el('p', '', x.texto));
    if (x.detalhe && x.categoria === 'conversas') corpo.append(el('p', 'me-resposta', x.detalhe));
    corpo.append(el('span', 'me-origem', [quando, x.origem].filter(Boolean).join(' · ')));
    const acoes = el('div', 'me-acoes');
    if (x.editavel) acoes.append(botao('Editar', () => editar(x, li), '', 'Editar: ' + x.texto.slice(0, 80)));
    const nome = x.categoria === 'arquivos' ? 'Tirar do índice' : 'Apagar';
    acoes.append(botao(nome, (b) => fazer(b, async () => {
      const r = await dados('/apagar', { id: x.id });
      await carregar();
      dizer(r.texto, false, r.desfazer);
    }), 'me-perigo', nome + ': ' + x.texto.slice(0, 80)));
    li.append(corpo, acoes);
    return li;
  }

  function editar(x, li) {
    const form = el('form', 'me-edicao');
    const campo = el('textarea');
    campo.value = x.texto;
    campo.rows = 3;
    campo.maxLength = 1500;
    campo.setAttribute('aria-label', 'Texto novo');
    const salvar = el('button', 'me-forte', 'Salvar');
    salvar.type = 'submit';
    const sair = () => { const novo = linha(x); li.replaceWith(novo); novo.querySelector('button').focus(); };
    form.append(campo, salvar, botao('Cancelar', sair));
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      fazer(salvar, async () => {
        const r = await dados('/editar', { id: x.id, texto: campo.value });
        await carregar();
        dizer(r.texto);
      });
    });
    li.replaceChildren(form);
    campo.focus();
  }

  async function carregar() {
    const meu = ++pedido;                        // digitação rápida: vale o último
    lista.setAttribute('aria-busy', 'true');
    try {
      const d = await dados('?categoria=' + categoria + '&busca=' + encodeURIComponent(busca.value.trim()));
      if (meu !== pedido) return;
      abas.replaceChildren(...Object.entries(d.categorias).map(([id, nome]) => {
        const b = botao(nome, () => { categoria = id; dizer(''); carregar().then(() => abas.querySelector('[aria-pressed=true]').focus()); });
        b.setAttribute('aria-pressed', String(id === categoria));
        return b;
      }));
      conta.textContent = d.total > d.itens.length ? 'Mostrando ' + d.itens.length + ' de ' + d.total + '. Use a busca para achar o resto.' :
        d.total === 1 ? '1 item' : d.total + ' itens';
      lista.replaceChildren(...d.itens.map(linha));
    } catch (e) {
      if (meu !== pedido) return;
      lista.replaceChildren();
      conta.textContent = '';
      dizer(e.name === 'TimeoutError' ? 'Demorou demais. Tente de novo.' : e.message, true);
    } finally {
      if (meu === pedido) lista.removeAttribute('aria-busy');
    }
  }

  function assunto() {
    const form = el('form', 'me-assunto');
    const campo = el('input');
    campo.placeholder = 'Assunto ou nome';
    campo.maxLength = 80;
    campo.required = true;
    campo.setAttribute('aria-label', 'Apagar tudo sobre este assunto');
    const ver = el('button', '', 'Ver o que sai');
    ver.type = 'submit';
    plano = el('div', 'me-plano');
    plano.setAttribute('role', 'status');
    campo.addEventListener('input', () => plano.replaceChildren());
    form.append(campo, ver, plano);
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      fazer(ver, async () => {
        const r = await dados('/assunto', { texto: campo.value });
        if (!r.plano) { plano.replaceChildren(el('p', '', 'Não tenho nada guardado sobre isso.')); return; }
        const ul = el('ul');
        r.grupos.forEach((g) => ul.append(el('li', '', g.nome + ': ' + g.exemplos.join('; '))));
        plano.replaceChildren(ul, el('p', '', 'Não tem volta. ' + r.aviso),
          botao('Apagar tudo isso', (b) => fazer(b, async () => {
            const f = await dados('/assunto/' + r.plano, {});
            plano.replaceChildren();
            campo.value = '';
            await carregar();
            dizer(f.texto);
          }), 'me-perigo me-forte'), botao('Cancelar', () => { plano.replaceChildren(); campo.focus(); }));
      });
    });
    const d = el('details');
    d.append(el('summary', '', 'Apagar por assunto'), form);
    return d;
  }

  async function baixar() {
    const url = URL.createObjectURL(await (await api('/exportar')).blob());
    const a = el('a');
    a.href = url;
    a.download = 'memoria-friday-' + new Date().toISOString().slice(0, 10) + '.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    dizer('Arquivo baixado. Ele tem tudo o que eu sei do senhor: guarde com cuidado.');
  }

  function criar() {
    const fundo = el('div', 'me-fundo');
    fundo.hidden = true;
    fundo.addEventListener('click', (e) => { if (e.target === fundo) fechar(); });
    painel = el('section', 'me-painel');
    painel.tabIndex = -1;
    painel.setAttribute('role', 'dialog');
    painel.setAttribute('aria-modal', 'true');
    painel.setAttribute('aria-labelledby', 'meTitulo');
    const topo = el('header', 'me-topo');
    const titulo = el('h2', '', 'O que eu sei do senhor');
    titulo.id = 'meTitulo';
    topo.append(titulo, botao('Baixar tudo', (b) => fazer(b, baixar)), botao('✕', fechar, 'me-fechar', 'Fechar a memória'));
    busca = el('input', 'me-busca');
    busca.type = 'search';
    busca.placeholder = 'Buscar nesta categoria';
    busca.setAttribute('aria-label', 'Buscar na memória');
    busca.addEventListener('input', () => { clearTimeout(espera); espera = setTimeout(carregar, 250); });
    abas = el('div', 'me-abas');
    aviso = el('div', 'me-aviso');
    aviso.setAttribute('role', 'status');
    aviso.hidden = true;
    conta = el('p', 'me-conta');
    lista = el('ul', 'me-lista');
    const meio = el('div', 'me-meio');
    meio.append(assunto(), conta, lista);
    painel.append(topo, abas, busca, aviso, meio);
    fundo.append(painel);
    document.body.append(fundo);
  }

  // Na captura da janela: o modo rosto e o app.js usam Espaço, letras e Esc
  function teclas(e) {
    if (!painel || painel.parentNode.hidden || !(painel.contains(e.target) || e.target === document.body)) return;
    e.stopPropagation();
    if (e.key === 'Escape') { e.preventDefault(); fechar(); return; }
    if (e.key !== 'Tab') return;
    const f = [...painel.querySelectorAll('button:not(:disabled),input,textarea,summary')].filter((x) => x.getClientRects().length);
    const primeiro = f[0], ultimo = f[f.length - 1], aqui = document.activeElement;
    if (e.shiftKey && (aqui === primeiro || aqui === painel)) { e.preventDefault(); ultimo.focus(); }
    else if (!e.shiftKey && aqui === ultimo) { e.preventDefault(); primeiro.focus(); }
  }

  function abrir() {
    if (!painel) criar();
    if (painel.parentNode.hidden) voltarPara = document.activeElement;
    painel.parentNode.hidden = false;
    categoria = 'fatos';
    busca.value = '';
    plano.replaceChildren();
    dizer('');
    painel.focus();
    carregar();
  }

  function fechar() {
    if (!painel || painel.parentNode.hidden) return;
    painel.parentNode.hidden = true;
    lista.replaceChildren();                     // dado pessoal não fica na página fechada
    if (voltarPara && voltarPara.isConnected) voltarPara.focus();
  }

  function botoes() {
    const topo = document.getElementById('nv-acoes');
    if (topo) {
      const b = botao('MEMÓRIA', abrir, 'me-abrir');
      b.title = 'O que a Sexta-Feira sabe do senhor';
      topo.append(b);
    }
    const conf = document.getElementById('settingsPanel');
    if (conf) conf.append(botao('◈ MEMÓRIA', () => { conf.classList.remove('show'); abrir(); }, 'sbtn'));
  }

  window.addEventListener('keydown', teclas, true);
  window.JarvisMemoria = { abrir, fechar };
  // espera mesmo em 'interactive': a barra de cima (ui-nova.js) nasce neste evento
  if (document.readyState === 'complete') botoes();
  else document.addEventListener('DOMContentLoaded', botoes);
  import('/static/v6/events.js')
    .then((m) => { m.on('ui', (msg) => { if (msg.type === 'memoria_editavel.abrir') abrir(); }); m.start(); })
    .catch(() => { /* sem a v6 na tela: ficam os botões */ });
})();
