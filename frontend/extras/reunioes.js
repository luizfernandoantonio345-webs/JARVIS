// Gravacao de aula ou reuniao: o aviso fica na tela o tempo todo, com o botao de parar.
(function () {
  'use strict';
  const RAPIDO = 2000, LENTO = 4000;
  let caixa, estado = null, recebido = 0, semContato = false, parando = false, espera = null;

  const el = (tag, classe, texto) => {
    const e = document.createElement(tag);
    if (classe) e.className = classe;
    if (texto) e.textContent = texto;
    return e;
  };
  const relogio = s => {
    s = Math.max(0, Math.floor(s));
    const h = Math.floor(s / 3600), d = n => String(n).padStart(2, '0');
    return (h ? h + ':' : '') + d(Math.floor(s % 3600 / 60)) + ':' + d(s % 60);
  };

  function montar() {
    caixa = el('div');
    caixa.id = 'x-reunioes';
    caixa.hidden = true;
    const grava = el('div', 'xr-grava');
    grava.append(el('i', 'xr-ponto'), el('span', 'xr-nome'), el('b', 'xr-tempo'));
    const botao = el('button', 'xr-parar', 'Parar');
    botao.type = 'button';
    botao.addEventListener('click', parar);
    grava.append(botao);
    const anda = el('div', 'xr-anda');
    const aviso = el('div', 'xr-voz');           // o leitor de tela ouve o inicio e o fim, nao cada segundo
    aviso.setAttribute('role', 'status');
    caixa.append(grava, anda, aviso);
    document.body.append(caixa);
  }

  function desenhar() {
    const g = estado && estado.gravando, fila = (estado && estado.trabalhos) || [];
    caixa.hidden = !g && !fila.length;
    caixa.querySelector('.xr-grava').hidden = !g;
    if (g) {
      const que = g.titulo || (g.fonte === 'computador' ? 'som do computador' : g.tipo === 'aula' ? 'aula' : 'reunião');
      caixa.querySelector('.xr-nome').textContent = semContato ? 'Sem contato com o PC; pode estar gravando' : 'Gravando: ' + que;
      caixa.querySelector('.xr-tempo').textContent =
        relogio(Math.min(g.limite, g.segundos + (semContato ? 0 : (Date.now() - recebido) / 1000)));
      const b = caixa.querySelector('.xr-parar');
      b.disabled = parando;
      b.textContent = parando ? 'Parando' : 'Parar';
    }
    const anda = caixa.querySelector('.xr-anda');
    anda.hidden = !fila.length;
    anda.textContent = fila.map(t => t.etapa + (t.titulo ? ' “' + t.titulo + '”' : '') + ': ' + t.porcento + '%').join(' · ');
    const voz = caixa.querySelector('.xr-voz'), diz = g ? 'Gravação em andamento' : '';
    if (voz.textContent !== diz) voz.textContent = diz;
  }

  async function buscar() {
    clearTimeout(espera);
    if (!document.hidden) {
      try {
        const r = await fetch('/x/reunioes/estado', {cache: 'no-store'});
        if (!r.ok) throw new Error(r.status);
        estado = await r.json();
        recebido = Date.now();
        semContato = false;
      } catch (_) { semContato = true; }
      desenhar();
    }
    espera = setTimeout(buscar, estado && estado.gravando ? RAPIDO : LENTO);
  }

  async function parar() {
    parando = true;
    desenhar();
    try {
      const r = await fetch('/x/reunioes/parar', {method: 'POST'});
      if (!r.ok) throw new Error(r.status);
      const d = await r.json();
      if (typeof showToast === 'function') showToast(d.fala, 'info', 5000);
    } catch (_) {
      if (typeof showToast === 'function') showToast('Não consegui parar a gravação. Tente de novo.', 'error', 5000);
    }
    parando = false;
    buscar();
  }

  montar();
  buscar();
  setInterval(() => { if (estado && estado.gravando && !document.hidden) desenhar(); }, 1000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) buscar(); });
})();
