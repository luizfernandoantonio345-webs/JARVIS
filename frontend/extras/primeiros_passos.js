/*
 * Guia da primeira abertura (backend/extras/primeiros_passos.py). Só no PC, só em
 * instalação nova; some quando concluído ou dispensado. Depois, continua no botão
 * das configurações. Tudo que vem do servidor entra com textContent.
 */
(function () {
  'use strict';
  if (!['localhost', '127.0.0.1', '::1', '[::1]'].includes(location.hostname)) return;
  let cartao = null, corpo = null;

  function el(tag, cls, texto) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texto != null) e.textContent = texto;
    if (tag === 'button') e.type = 'button';
    return e;
  }

  async function api(caminho, opcoes) {
    const r = await fetch('/x/primeiros_passos' + caminho, { signal: AbortSignal.timeout(20000), ...opcoes });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }

  function passo(pronto, nome, texto, comando) {
    const li = el('li', 'pp-passo' + (pronto ? ' pp-ok' : ''));
    li.append(el('b', '', nome), el('span', 'pp-estado', pronto ? 'Pronto' : 'Falta'));
    if (!pronto && texto) li.append(el('p', '', texto.charAt(0).toUpperCase() + texto.slice(1) + '.'));
    if (!pronto && comando) li.append(el('code', '', comando));
    return li;
  }

  async function conferir() {
    corpo.setAttribute('aria-busy', 'true');
    try {
      const d = await api('');
      const base = d.recursos.filter((x) => x.essencial), extra = d.recursos.filter((x) => !x.essencial);
      const lista = el('ol', 'pp-lista');
      base.forEach((x) => lista.append(passo(x.ligado, x.nome, x.passo, x.comando)));
      lista.append(passo(d.conversou, 'Primeira conversa', 'Diga ou digite: "que horas são?" ou "me lembra de beber água às 15h"'));
      const mais = el('details', 'pp-mais');
      mais.append(el('summary', '', `Recursos opcionais (${extra.filter((x) => x.ligado).length} de ${extra.length} ligados)`));
      const opc = el('ul', 'pp-lista');
      extra.forEach((x) => opc.append(passo(x.ligado, x.nome, x.passo, x.comando)));
      mais.append(opc);
      corpo.replaceChildren(lista, mais);
    } catch (_) {
      corpo.replaceChildren(el('p', '', 'Não consegui conferir agora. Tente de novo em instantes.'));
    } finally {
      corpo.removeAttribute('aria-busy');
    }
  }

  async function dispensar() {
    cartao.hidden = true;
    try { await api('/dispensar', { method: 'POST' }); } catch (_) { /* volta na próxima abertura */ }
  }

  function abrir() {
    if (!cartao) {
      cartao = el('section', 'pp-cartao');
      cartao.setAttribute('aria-labelledby', 'ppTitulo');
      const titulo = el('h2', '', 'Primeiros passos');
      titulo.id = 'ppTitulo';
      corpo = el('div', 'pp-corpo');
      corpo.setAttribute('aria-live', 'polite');
      corpo.append(el('p', '', 'Conferindo…'));
      const de_novo = el('button', '', 'Conferir de novo'), fechar = el('button', 'pp-fechar', 'Fechar o guia');
      de_novo.addEventListener('click', conferir);
      fechar.addEventListener('click', dispensar);
      const pe = el('footer', '');
      pe.append(de_novo, fechar);
      // Espaço e letras são atalhos da página: nos botões do guia valem para o guia
      cartao.addEventListener('keydown', (e) => { if (e.key !== 'Escape') e.stopPropagation(); else dispensar(); });
      cartao.append(titulo, corpo, pe);
      document.body.append(cartao);
    }
    cartao.hidden = false;
    conferir();
  }

  function iniciar() {
    const conf = document.getElementById('settingsPanel');
    if (conf) {
      const b = el('button', 'sbtn', '✓ PRIMEIROS PASSOS');
      b.addEventListener('click', () => { conf.classList.remove('show'); abrir(); });
      conf.append(b);
    }
    api('/guia').then((d) => { if (d.guia) abrir(); }).catch(() => { /* sem servidor: fica o botão */ });
  }

  if (document.readyState === 'complete') iniciar();
  else document.addEventListener('DOMContentLoaded', iniciar);
})();
