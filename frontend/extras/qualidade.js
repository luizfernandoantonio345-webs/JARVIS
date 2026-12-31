/*
 * Painel de qualidade (backend/extras/qualidade.py): números da semana, gráfico
 * de 8 semanas e a conferência da prova das 50. Abre por "abre o painel de
 * qualidade", pelo botão da barra de cima e pelas configurações. O painel só
 * recebe números; as perguntas da prova só abrem no PC. Texto do servidor entra
 * com textContent.
 */
(function () {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const POUCOS = 10;
  let painel = null, corpo = null, aviso = null, voltarPara = null, pedido = 0, dados = null, serie = 'certas';

  function el(tag, cls, texto) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texto != null) e.textContent = texto;
    if (tag === 'button') e.type = 'button';
    return e;
  }
  function svg(tag, attrs, texto) {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (texto != null) e.textContent = texto;
    return e;
  }
  async function api(caminho, opcoes) {
    const r = await fetch('/x/qualidade' + caminho, { signal: AbortSignal.timeout(20000), ...opcoes });
    if (!r.ok) { const e = new Error('HTTP ' + r.status); e.status = r.status; throw e; }
    return r.json();
  }

  const tempo = (ms) => ms == null ? 'sem dados' : ms < 1000 ? ms + ' ms' : (ms / 1000).toFixed(1).replace('.', ',') + ' s';
  const dia = (ts) => new Date(ts * 1000).toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' });
  const plural = (n, um, varios) => n + ' ' + (n === 1 ? um : varios);

  // ── Cartões ────────────────────────────────────────────────────────────────

  function cartao(titulo, valor, linhas, sinal) {
    const c = el('section', 'ql-cartao');
    c.append(el('h3', '', titulo), el('p', 'ql-valor', valor));
    linhas.filter(Boolean).forEach((t) => c.append(el('p', 'ql-nota', t)));
    if (sinal === 1 || sinal === -1) c.append(el('p', sinal > 0 ? 'ql-sobe' : 'ql-desce', sinal > 0 ? '▲ melhorou' : '▼ piorou'));
    return c;
  }

  function cartoes(d) {
    const a = d.atual, b = d.anterior, grade = el('div', 'ql-grade');
    const sinal = (nome) => (d.comparacao.find((c) => c.nome === nome) || {}).sinal;
    // com poucas avaliações a porcentagem engana: mostra a conta
    grade.append(cartao('Respostas certas',
      !a.avaliadas ? 'Sem avaliação' : a.avaliadas < POUCOS ? a.certas + ' de ' + a.avaliadas : Math.round(100 * a.certas / a.avaliadas) + '%',
      [a.avaliadas ? plural(a.avaliadas, 'avaliada', 'avaliadas') + ' de ' + plural(a.conversas, 'conversa', 'conversas')
        : 'Diga “boa resposta” ou “isso está errado”.',
      a.avaliadas && a.avaliadas < POUCOS ? 'Poucas para virar porcentagem' : '',
      b.avaliadas ? 'Semana anterior: ' + b.certas + ' de ' + b.avaliadas : ''], sinal('respostas certas')));
    const ac = a.acoes;
    grade.append(cartao('Ações que falharam', ac.total ? ac.falhas + ' de ' + ac.total : 'Sem ações',
      [...ac.motivos.map(([m, n]) => m[0].toUpperCase() + m.slice(1) + ': ' + n),
        b.acoes.total ? 'Semana anterior: ' + b.acoes.falhas + ' de ' + b.acoes.total : ''], sinal('ações que deram certo')));
    grade.append(cartao('Correções aprendidas', String(a.correcoes), ['Semana anterior: ' + b.correcoes]));
    const dv = a.duvidas;
    grade.append(cartao('Dúvidas', String(dv.pesquisou + dv.sem_certeza),
      ['Pesquisei: ' + dv.pesquisou, 'Avisei que não tinha certeza: ' + dv.sem_certeza, 'Pedi para explicar melhor: ' + dv.perguntou]));
    const mic = a.microfone;
    grade.append(cartao('Confiança do microfone', mic.n ? mic.confianca + '%' : 'Sem frases',
      [mic.n ? 'Em ' + plural(mic.n, 'frase', 'frases') : 'Nenhuma frase ouvida nesta semana',
        b.microfone.n ? 'Semana anterior: ' + b.microfone.confianca + '% em ' + b.microfone.n : ''], sinal('confiança do microfone')));
    const p = d.prova, u = p.ultima;
    const c = cartao('Prova das suas perguntas', u ? u.certas + ' de ' + u.conferidas : p.valendo + p.revisar ? 'Ainda não rodou' : 'Não montada',
      [u ? 'Em ' + dia(u.ts) + (u.sem_conferir ? '; ' + u.sem_conferir + ' sem conferir' : '') : '',
        p.anterior ? 'Anterior: ' + p.anterior.certas + ' de ' + p.anterior.conferidas : '',
        p.piorou ? plural(p.piorou, 'passou', 'passaram') + ' a errar' : '',
        p.valendo + p.revisar ? p.valendo + ' valendo, ' + p.revisar + ' para conferir' : 'Diga “monta minha prova”.']);
    if (p.valendo + p.revisar) {
      const bt = el('button', '', p.revisar ? 'Conferir respostas' : 'Ver as perguntas');
      bt.addEventListener('click', verProva);
      c.append(bt);
    }
    grade.append(c);
    return grade;
  }

  function tabela(cabecalho, linhas, legenda) {
    const caixa = el('div', 'ql-rola'), t = el('table', 'ql-tabela'), th = el('thead'), tb = el('tbody'), tr = el('tr');
    if (legenda) t.append(el('caption', '', legenda));
    cabecalho.forEach((x) => { const h = el('th', '', x); h.scope = 'col'; tr.append(h); });
    th.append(tr);
    linhas.forEach((l) => {
      const r = el('tr');
      l.forEach((x, i) => { const c = el(i ? 'td' : 'th', '', x); if (!i) c.scope = 'row'; r.append(c); });
      tb.append(r);
    });
    t.append(th, tb);
    caixa.append(t);
    return caixa;
  }

  function tempos(d) {
    const linhas = Object.keys(d.tipos).map((t) => {
      const x = d.atual.tempos[t], y = d.anterior.tempos[t];
      return [d.tipos[t], x.n ? tempo(x.mediana) : '–', x.p90 != null ? tempo(x.p90) : '–', String(x.n), y.n ? tempo(y.mediana) + ' (' + y.n + ')' : '–'];
    });
    const s = el('section', 'ql-secao');
    s.append(el('h3', '', 'Tempo de resposta'), tabela(['Caminho', 'Metade em até', '1 em 10 passa de', 'Casos', 'Antes (casos)'], linhas));
    return s;
  }

  // ── Gráfico ────────────────────────────────────────────────────────────────

  const SERIES = {
    certas: { nome: 'Respostas certas', eixo: '% certas entre as avaliadas', max: 100, un: '%', vazio: 'Nenhuma resposta avaliada em 8 semanas. Diga “boa resposta” ou “isso está errado”.',
      pontos: (d) => d.semanas.map((s) => ({ ts: s.fim, v: s.avaliadas ? 100 * s.certas / s.avaliadas : null, n: s.avaliadas, texto: s.certas + ' de ' + s.avaliadas + ' certas' })) },
    tempo: { nome: 'Tempo do modelo', eixo: 'segundos, metade das respostas em até', un: ' s', vazio: 'Nenhuma resposta do modelo em 8 semanas.',
      pontos: (d) => d.semanas.map((s) => ({ ts: s.fim, v: s.modelo.n ? s.modelo.mediana / 1000 : null, n: s.modelo.n, texto: tempo(s.modelo.mediana) + ' em ' + plural(s.modelo.n, 'resposta', 'respostas') })) },
    prova: { nome: 'Prova', eixo: '% certas nas suas perguntas', max: 100, un: '%', vazio: 'A prova ainda não rodou. Diga “monta minha prova”.',
      pontos: (d) => d.rodadas.map((r) => ({ ts: r.ts, v: r.conferidas ? 100 * r.certas / r.conferidas : null, n: r.conferidas, texto: r.certas + ' de ' + r.conferidas + ' certas' })) },
  };
  const valor = (s, v) => (s.un === '%' ? Math.round(v) : v.toFixed(1).replace('.', ',')) + s.un;

  function teto(m) {                              // 1, 2, 4, 10, 20, 40... divide bem por 2
    const base = 10 ** Math.floor(Math.log10(Math.max(m, .1)));
    return [1, 2, 4, 10].map((k) => k * base).find((t) => t >= m);
  }

  function desenhar(caixa) {
    const s = SERIES[serie], pts = s.pontos(dados), com = pts.filter((p) => p.v != null);
    caixa.replaceChildren();
    if (!com.length) { caixa.append(el('p', 'ql-vazio', s.vazio)); return; }
    const L = Math.max(260, caixa.clientWidth), A = 190, e = 42, dd = 48, t = 16, b = 26;
    const max = s.max || teto(Math.max(...com.map((p) => p.v)));
    const x = (i) => pts.length === 1 ? (e + L - dd) / 2 : e + i * (L - e - dd) / (pts.length - 1);
    const y = (v) => t + (1 - v / max) * (A - t - b);
    const ult = com[com.length - 1], pri = com[0];
    const g = svg('svg', { width: L, height: A, viewBox: '0 0 ' + L + ' ' + A, role: 'img',
      'aria-label': s.nome + ', ' + plural(com.length, 'ponto', 'pontos') + '. Em ' + dia(pri.ts) + ': ' + pri.texto + '. Em ' + dia(ult.ts) + ': ' + ult.texto + '. Os valores estão na tabela abaixo.' });
    [0, max / 2, max].forEach((v) => {
      g.append(svg('line', { class: 'ql-grade-linha', x1: e, x2: L - dd, y1: y(v), y2: y(v) }),
        svg('text', { class: 'ql-eixo', x: e - 6, y: y(v) + 4, 'text-anchor': 'end' }, String(v).replace('.', ',') + s.un));
    });
    const pulo = Math.ceil(pts.length * 44 / (L - e - dd));
    pts.forEach((p, i) => {
      if ((pts.length - 1 - i) % pulo === 0) g.append(svg('text', { class: 'ql-eixo', x: x(i), y: A - 6, 'text-anchor': 'middle' }, dia(p.ts)));
    });
    let traco = '', solto = true;                 // semana sem casos é buraco, não zero
    pts.forEach((p, i) => { if (p.v == null) { solto = true; return; } traco += (solto ? 'M' : 'L') + x(i) + ' ' + y(p.v); solto = false; });
    g.append(svg('path', { class: 'ql-linha', d: traco }));
    const mira = svg('line', { class: 'ql-mira', y1: t, y2: A - b, visibility: 'hidden' });
    g.append(mira);
    pts.forEach((p, i) => { if (p.v != null) g.append(svg('circle', { class: p.n < POUCOS ? 'ql-ponto ql-poucos' : 'ql-ponto', cx: x(i), cy: y(p.v), r: 4.5 })); });
    g.append(svg('text', { class: 'ql-ultimo', x: x(pts.indexOf(ult)) + 9, y: y(ult.v) + 4 }, valor(s, ult.v)));
    const dica = el('p', 'ql-dica');
    dica.hidden = true;
    g.addEventListener('pointermove', (ev) => {
      const px = ev.clientX - g.getBoundingClientRect().left;
      const i = pts.length === 1 ? 0 : Math.max(0, Math.min(pts.length - 1, Math.round((px - e) / ((L - e - dd) / (pts.length - 1)))));
      dica.textContent = 'Até ' + dia(pts[i].ts) + ': ' + (pts[i].v == null ? 'sem casos' : pts[i].texto);
      dica.hidden = false;
      mira.setAttribute('x1', x(i)); mira.setAttribute('x2', x(i)); mira.setAttribute('visibility', 'visible');
      dica.style.left = Math.max(0, Math.min(L - dica.offsetWidth, x(i) - dica.offsetWidth / 2)) + 'px';
    });
    g.addEventListener('pointerleave', () => { dica.hidden = true; mira.setAttribute('visibility', 'hidden'); });
    caixa.append(g, dica);
    if (com.some((p) => p.n < POUCOS)) caixa.append(el('p', 'ql-nota', '○ menos de ' + POUCOS + ' casos: vale pouco para comparar.'));
    const det = el('details', 'ql-det');
    det.append(el('summary', '', 'Ver em tabela'),
      tabela(['Até', s.nome, 'Casos'], pts.map((p) => [dia(p.ts), p.v == null ? 'sem casos' : p.texto, String(p.n)])));
    caixa.append(det);
  }

  function grafico() {
    const s = el('section', 'ql-secao'), escolha = el('div', 'ql-filtros'), eixo = el('p', 'ql-nota'), caixa = el('div', 'ql-grafico');
    const mudar = (id) => {
      serie = id;
      escolha.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.id === id)));
      eixo.textContent = 'Eixo: ' + SERIES[id].eixo;
      desenhar(caixa);
    };
    Object.keys(SERIES).forEach((id) => {
      const b = el('button', 'ql-filtro', SERIES[id].nome);
      b.dataset.id = id;
      b.addEventListener('click', () => mudar(id));
      escolha.append(b);
    });
    s.append(el('h3', '', 'Últimas 8 semanas'), escolha, eixo, caixa);
    s.mudar = () => mudar(serie);
    return s;
  }

  // ── Telas ──────────────────────────────────────────────────────────────────

  function mostrar(...filhos) { corpo.replaceChildren(...filhos); corpo.removeAttribute('aria-busy'); corpo.scrollTop = 0; }

  async function carregar() {
    const meu = ++pedido;
    aviso.textContent = '';
    corpo.setAttribute('aria-busy', 'true');
    if (!corpo.children.length) corpo.append(el('p', 'ql-vazio', 'Carregando os números…'));
    try {
      const d = await api('');
      if (meu !== pedido) return;
      dados = d;
      if (!d.caderno) return mostrar(el('p', 'ql-vazio', 'O caderno de conversas está desligado, então não há números. Para ligar, ponha JARVIS_CADERNO=1 no arquivo .env e reinicie a Sexta-Feira.'));
      if (!d.semanas.some((s) => s.conversas) && !d.atual.acoes.total && !d.prova.valendo && !d.prova.revisar) {
        return mostrar(el('p', 'ql-vazio', 'Ainda não há conversas registradas. Use a Sexta-Feira por alguns dias e volte aqui.'));
      }
      const g = grafico(), filhos = [el('p', 'ql-nota', 'Últimos 7 dias, comparados com os 7 dias antes deles.'), cartoes(d)];
      if (d.fazer.length) {
        const f = el('section', 'ql-secao'), ul = el('ul', 'ql-fazer');
        d.fazer.forEach((t) => ul.append(el('li', '', t)));
        f.append(el('h3', '', 'O que fazer'), ul);
        filhos.push(f);
      }
      mostrar(...filhos, g, tempos(d));
      g.mudar();                                  // só depois de estar na tela: precisa da largura
    } catch (_) {
      if (meu === pedido) mostrar(el('p', 'ql-vazio', 'Não consegui carregar os números. Confira se a Sexta-Feira está ligada.'));
    }
  }

  function item(x) {
    const li = el('li', 'ql-item'), area = el('textarea'), linha = el('div', 'ql-filtros');
    const rot = el('label', '', x.pergunta), ok = el('button', 'ql-ok'), fora = el('button', '', 'Tirar da prova');
    area.id = 'ql-certa-' + x.id;
    rot.htmlFor = area.id;
    area.value = x.certa;
    area.maxLength = 600;
    area.rows = Math.min(5, Math.max(2, Math.ceil(x.certa.length / 60)));
    area.placeholder = 'Escreva a resposta certa';
    const nome = () => {
      ok.textContent = area.value !== x.certa ? 'Salvar esta resposta' : x.estado === 'valendo' ? 'Aprovada' : 'Está certa';
      ok.disabled = !area.value.trim() || (x.estado === 'valendo' && area.value === x.certa);
    };
    area.addEventListener('input', nome);
    fora.setAttribute('aria-label', 'Tirar da prova: ' + x.pergunta);
    const enviar = async (certa) => {
      ok.disabled = fora.disabled = true;
      try {
        const r = await api('/prova/' + x.id, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ certa }) });
        aviso.textContent = r.texto;
        aviso.classList.toggle('ql-ruim', !r.ok);
        if (r.ok) {
          const lista = li.parentNode, vizinho = li.nextElementSibling || li.previousElementSibling;
          if (certa === null) li.remove(); else { x.certa = certa.trim(); area.value = x.certa; x.estado = 'valendo'; }
          (vizinho && vizinho.querySelector('.ql-ok:not(:disabled)') || painel).focus();
          if (!lista.children.length) verProva();
        }
      } catch (_) {
        aviso.textContent = 'Não consegui guardar agora.';
        aviso.classList.add('ql-ruim');
      }
      fora.disabled = false;
      nome();
    };
    ok.addEventListener('click', () => enviar(area.value));
    fora.addEventListener('click', () => enviar(null));
    linha.append(ok, fora);
    li.append(rot, area, linha);
    nome();
    return li;
  }

  async function verProva() {
    const meu = ++pedido;
    aviso.textContent = '';
    corpo.setAttribute('aria-busy', 'true');
    const volta = el('button', '', '← Voltar aos números');
    volta.addEventListener('click', carregar);
    try {
      const d = await api('/prova');
      if (meu !== pedido) return;
      const filhos = [volta, el('p', 'ql-nota', 'Só vale nota a resposta que o senhor aprovar. Eu confiro pelos fatos (nome, data, número), não pelo texto igual.')];
      if (d.piorou.length) {
        const s = el('section', 'ql-secao'), ul = el('ul', 'ql-fazer');
        d.piorou.forEach((x) => ul.append(el('li', '', x.pergunta + ' Certo: ' + x.certa + ' Respondi: ' + x.dada)));
        s.append(el('h3', '', 'Passei a errar nesta semana'), ul);
        filhos.push(s);
      }
      const ol = el('ol', 'ql-prova');
      d.itens.forEach((x) => ol.append(item(x)));
      filhos.push(d.itens.length ? ol : el('p', 'ql-vazio', 'A prova está vazia. Diga “monta minha prova”.'));
      mostrar(...filhos);
    } catch (e) {
      if (meu === pedido) {
        mostrar(volta, el('p', 'ql-vazio', e.status === 403 ? 'As perguntas da prova só abrem no PC da Sexta-Feira.' : 'Não consegui carregar a prova. Confira se a Sexta-Feira está ligada.'));
      }
    }
    if (meu === pedido) painel.focus();
  }

  // ── Janela ─────────────────────────────────────────────────────────────────

  function criar() {
    const fundo = el('div', 'ql-fundo');
    fundo.hidden = true;
    fundo.addEventListener('click', (e) => { if (e.target === fundo) fechar(); });
    painel = el('section', 'ql-painel');
    painel.tabIndex = -1;
    painel.setAttribute('role', 'dialog');
    painel.setAttribute('aria-modal', 'true');
    painel.setAttribute('aria-labelledby', 'qlTitulo');
    const topo = el('header', 'ql-topo'), titulo = el('h2', '', 'Como a Sexta-Feira está indo'), x = el('button', 'ql-fechar', '✕');
    titulo.id = 'qlTitulo';
    x.setAttribute('aria-label', 'Fechar o painel de qualidade');
    x.addEventListener('click', fechar);
    topo.append(titulo, x);
    aviso = el('p', 'ql-aviso');
    aviso.setAttribute('role', 'status');
    corpo = el('div', 'ql-corpo');
    painel.append(topo, aviso, corpo);
    fundo.append(painel);
    document.body.append(fundo);
    let espera = 0;
    window.addEventListener('resize', () => {
      clearTimeout(espera);
      espera = setTimeout(() => { const c = corpo.querySelector('.ql-grafico'); if (c && !fundo.hidden) desenhar(c); }, 150);
    });
  }

  // Na janela e na captura, como no histórico: o modo rosto e o app.js roubam Espaço, letras e Esc
  function teclas(e) {
    if (!painel || painel.parentNode.hidden || !(painel.contains(e.target) || e.target === document.body)) return;
    e.stopPropagation();
    if (e.key === 'Escape') { e.preventDefault(); fechar(); return; }
    if (e.key !== 'Tab') return;
    const f = [...painel.querySelectorAll('button:not(:disabled),textarea,summary')];
    const primeiro = f[0], ultimo = f[f.length - 1], aqui = document.activeElement;
    if (e.shiftKey && (aqui === primeiro || aqui === painel)) { e.preventDefault(); ultimo.focus(); }
    else if (!e.shiftKey && aqui === ultimo) { e.preventDefault(); primeiro.focus(); }
  }

  function abrir(naProva) {
    if (!painel) criar();
    const fundo = painel.parentNode;
    if (fundo.hidden) voltarPara = document.activeElement;
    fundo.hidden = false;
    painel.focus();
    if (naProva === true) verProva(); else carregar();
  }

  function fechar() {
    if (!painel || painel.parentNode.hidden) return;
    painel.parentNode.hidden = true;
    if (voltarPara && voltarPara.isConnected) voltarPara.focus();
  }

  function botoes() {
    const topo = document.getElementById('nv-acoes');
    if (topo) {
      const b = el('button', 'ql-abrir', 'QUALIDADE');
      b.title = 'Como a Sexta-Feira está indo';
      b.addEventListener('click', abrir);
      topo.append(b);
    }
    const conf = document.getElementById('settingsPanel');
    if (conf) {
      const b = el('button', 'sbtn', '◔ PAINEL DE QUALIDADE');
      b.addEventListener('click', () => { conf.classList.remove('show'); abrir(); });
      conf.append(b);
    }
  }

  window.addEventListener('keydown', teclas, true);
  window.JarvisQualidade = { abrir, fechar };
  if (document.readyState === 'complete') botoes();
  else document.addEventListener('DOMContentLoaded', botoes);
  import('/static/v6/events.js')
    .then((m) => {
      m.on('ui', (msg) => {
        if (msg.type === 'qualidade.abrir') abrir();
        else if (msg.type === 'qualidade.prova') abrir(true);
      });
      m.start();
    })
    .catch(() => { /* sem a v6 na tela: ficam os botões */ });
})();
