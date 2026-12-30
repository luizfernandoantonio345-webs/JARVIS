/*
 * Tarefas em segundo plano (backend/extras/segundo_plano.py): uma ficha pequena
 * com o progresso e o botão de cancelar. Terminou: o resultado completo abre com
 * um toque. Tudo que vem do servidor entra com textContent.
 */
(function () {
  'use strict';
  const RAPIDO = 2500, PARADO = 15000;
  const GUARDA = 'friday_sp_fechadas';
  // quem abre pelo aviso do iPhone precisa achar o resultado; o que ele fechou não volta
  const fechadas = new Set(lidas()), fichas = new Map();
  let caixa = null, lista = null, falado = null, timer = 0, vendo = false;

  function el(tag, cls, texto) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texto != null) e.textContent = texto;
    if (tag === 'button') e.type = 'button';
    return e;
  }

  function lidas() {
    try { return JSON.parse(localStorage.getItem(GUARDA)) || []; } catch (e) { return []; }
  }

  function montar() {
    caixa = el('section', 'sp-caixa');
    caixa.hidden = true;
    caixa.setAttribute('aria-label', 'Tarefas em segundo plano');
    lista = el('ul', 'sp-lista');
    falado = el('p', 'sp-falado');
    falado.setAttribute('role', 'status');
    caixa.append(lista);
    document.body.append(caixa, falado);
  }

  function nova(t) {
    const li = el('li', 'sp-ficha');
    const f = { li, titulo: el('b', 'sp-titulo'), passo: el('p', 'sp-passo'), barra: el('div', 'sp-barra'),
      cheio: el('i'), ver: el('button', 'sp-ver', 'Ver resultado'), sair: el('button', 'sp-sair', '✕'),
      card: el('div', 'sp-card'), estado: '' };
    f.barra.setAttribute('role', 'progressbar');
    f.barra.setAttribute('aria-valuemin', '0');
    f.barra.setAttribute('aria-valuemax', '100');
    f.barra.append(f.cheio);
    f.card.id = 'sp-card-' + t.id;
    f.card.hidden = true;
    f.card.tabIndex = 0;
    f.ver.setAttribute('aria-controls', f.card.id);
    f.ver.setAttribute('aria-expanded', 'false');
    f.ver.addEventListener('click', () => {
      f.card.hidden = !f.card.hidden;
      f.ver.setAttribute('aria-expanded', String(!f.card.hidden));
      f.ver.textContent = f.card.hidden ? 'Ver resultado' : 'Esconder';
    });
    f.sair.addEventListener('click', () => (f.ativa ? cancelar(t.id, f) : fechar(t.id)));
    li.append(f.titulo, f.sair, f.passo, f.barra, f.ver, f.card);
    lista.append(li);
    fichas.set(t.id, f);
    return f;
  }

  function pintar(t) {
    const f = fichas.get(t.id) || nova(t);
    const ativa = t.estado === 'fila' || t.estado === 'rodando';
    const nome = t.titulo.charAt(0).toUpperCase() + t.titulo.slice(1);
    f.ativa = ativa;
    f.titulo.textContent = nome;
    f.passo.textContent = t.estado === 'fila' ? 'Na fila' : t.estado === 'pronta' ? 'Pronto'
      : t.estado === 'falhou' ? 'Não deu: ' + t.erro : [t.pct + '%', t.texto, t.falta].filter(Boolean).join(' · ');
    f.li.classList.toggle('sp-ruim', t.estado === 'falhou');
    f.li.classList.toggle('sp-pronta', t.estado === 'pronta');
    f.barra.hidden = !ativa;
    f.barra.setAttribute('aria-label', 'Progresso: ' + nome);
    f.barra.setAttribute('aria-valuenow', String(t.pct));
    f.cheio.style.width = Math.max(2, Math.min(100, Number(t.pct) || 0)) + '%';
    f.sair.disabled = false;
    f.sair.setAttribute('aria-label', (ativa ? 'Cancelar: ' : 'Fechar: ') + nome);
    f.sair.title = ativa ? 'Cancelar' : 'Fechar';
    f.ver.hidden = !(t.estado === 'pronta' && t.card);
    if (f.card.textContent !== t.card) f.card.textContent = t.card;
    if (f.estado && f.estado !== t.estado && !ativa) {
      falado.textContent = nome + (t.estado === 'pronta' ? ': pronto.' : ': não deu certo.');
    }
    f.estado = t.estado;
  }

  function tirar(id) {
    const f = fichas.get(id);
    if (!f) return;
    if (f.li.contains(document.activeElement)) document.activeElement.blur();
    f.li.remove();
    fichas.delete(id);
  }

  function fechar(id) {
    fechadas.add(id);
    try { localStorage.setItem(GUARDA, JSON.stringify([...fechadas].slice(-50))); } catch (e) { /* só nesta página */ }
    tirar(id);
    caixa.hidden = !fichas.size;
  }

  async function cancelar(id, f) {
    f.sair.disabled = true;
    f.passo.textContent = 'Cancelando';
    try {
      const r = await fetch('/x/segundo_plano/cancelar/' + encodeURIComponent(id),
        { method: 'POST', signal: AbortSignal.timeout(10000) });
      if (!r.ok && r.status !== 404) throw new Error('HTTP ' + r.status);
      if (r.ok) falado.textContent = 'Tarefa cancelada.';
    } catch (e) {
      f.passo.textContent = 'Não consegui cancelar. Tente de novo.';
      f.sair.disabled = false;
      return;
    }
    olhar();
  }

  async function olhar() {
    clearTimeout(timer);
    if (vendo) return;
    vendo = true;
    let espera = PARADO;
    try {
      const r = await fetch('/x/segundo_plano/estado', { signal: AbortSignal.timeout(8000) });
      if (r.ok) {
        const tarefas = (await r.json()).tarefas || [];
        const ativa = (t) => t.estado === 'fila' || t.estado === 'rodando';
        const mostra = tarefas.filter((t) => !fechadas.has(t.id));
        const ids = new Set(mostra.map((t) => t.id));
        [...fichas.keys()].filter((id) => !ids.has(id)).forEach(tirar);
        mostra.forEach(pintar);
        caixa.hidden = !mostra.length;
        if (mostra.some(ativa)) espera = RAPIDO;
      }
    } catch (e) { /* sem conexão: a próxima volta tenta de novo */ }
    vendo = false;
    if (!document.hidden) timer = setTimeout(olhar, espera);
  }

  function iniciar() {
    montar();
    olhar();
    document.addEventListener('visibilitychange', () => { if (!document.hidden) olhar(); });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();
})();
