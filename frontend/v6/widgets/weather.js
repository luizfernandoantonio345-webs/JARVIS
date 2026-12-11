// Widget de clima do Inicio (FEATURE_ACTIONS), no estilo dos paineis da v5.
// Dados via backend (/api/actions/weather, Open-Meteo), nunca direto do navegador.
// Grafico: temperatura (linha) e chance de chuva (barras) em dois graficos
// empilhados com o mesmo eixo de horas: escalas diferentes, nunca eixo duplo.
import { api, esc } from '../api.js';

const W = 240; const HT = 54; const HR = 26; const PAD = 4;
let box; let timer; let data;

function chart(horas) {
  if (!horas || horas.length < 2) return '';
  const temps = horas.map((h) => h.temp).filter((t) => t != null);
  const lo = Math.floor(Math.min(...temps)) - 1; const hi = Math.ceil(Math.max(...temps)) + 1;
  const x = (i) => PAD + (i * (W - 2 * PAD)) / (horas.length - 1);
  const y = (t) => PAD + ((hi - t) * (HT - 2 * PAD)) / Math.max(1, hi - lo);
  const line = horas.map((h, i) => (h.temp == null ? '' : `${i && horas[i - 1].temp != null ? 'L' : 'M'}${x(i).toFixed(1)},${y(h.temp).toFixed(1)}`)).join('');
  const bw = Math.max(2, (W - 2 * PAD) / horas.length - 2); // 2px de folga entre barras
  const bars = horas.map((h, i) => {
    const v = h.chuva_pct || 0; const hgt = Math.max(v ? 1 : 0, (v / 100) * (HR - 2));
    return `<rect x="${(x(i) - bw / 2).toFixed(1)}" y="${(HR - hgt).toFixed(1)}" width="${bw.toFixed(1)}" height="${hgt.toFixed(1)}" rx="1" fill="#4f8cff" opacity=".8"/>`;
  }).join('');
  const ticks = horas.map((h, i) => (i % 6 === 0 ? `<text x="${x(i).toFixed(1)}" y="10" text-anchor="middle">${esc(h.hora)}</text>` : '')).join('');
  return `<div class="v6w-cap">Temperatura nas próximas 24 h (°C) · ${lo + 1}° a ${hi - 1}°</div>
    <svg class="v6w-svg" viewBox="0 0 ${W} ${HT}" role="img" aria-label="Temperatura por hora">
      <line x1="0" x2="${W}" y1="${HT - 0.5}" y2="${HT - 0.5}" class="v6w-axis"/>
      <path d="${line}" fill="none" stroke="#00e5ff" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
      <line class="v6w-cross" x1="0" x2="0" y1="0" y2="${HT}" style="display:none"/>
      <circle class="v6w-dot" r="4" fill="#00e5ff" stroke="#020c12" stroke-width="2" style="display:none"/></svg>
    <div class="v6w-cap">Chance de chuva (%)</div>
    <svg class="v6w-svg" viewBox="0 0 ${W} ${HR}" role="img" aria-label="Chance de chuva por hora">${bars}
      <line x1="0" x2="${W}" y1="${HR - 0.5}" y2="${HR - 0.5}" class="v6w-axis"/>
      <line class="v6w-cross" x1="0" x2="0" y1="0" y2="${HR}" style="display:none"/></svg>
    <svg class="v6w-svg v6w-ticks" viewBox="0 0 ${W} 12" aria-hidden="true">${ticks}</svg>
    <div class="v6w-tip" style="display:none"></div>
    <table class="v6-sr-only"><caption>Previsão por hora</caption><tr><th>Hora</th><th>°C</th><th>Chuva %</th></tr>
      ${horas.map((h) => `<tr><td>${esc(h.hora)}</td><td>${h.temp ?? '—'}</td><td>${h.chuva_pct ?? '—'}</td></tr>`).join('')}</table>`;
}

function bindHover(horas) {
  const plot = box.querySelector('.v6w-plot'); if (!plot || !horas?.length) return;
  const temps = horas.map((h) => h.temp).filter((t) => t != null);
  const lo = Math.floor(Math.min(...temps)) - 1; const hi = Math.ceil(Math.max(...temps)) + 1;
  const tip = plot.querySelector('.v6w-tip');
  const move = (e) => {
    const r = plot.querySelector('.v6w-svg').getBoundingClientRect();
    const i = Math.max(0, Math.min(horas.length - 1, Math.round(((e.clientX - r.left) / r.width * W - PAD) / ((W - 2 * PAD) / (horas.length - 1)))));
    const h = horas[i]; const xv = PAD + (i * (W - 2 * PAD)) / (horas.length - 1);
    plot.querySelectorAll('.v6w-cross').forEach((l) => { l.setAttribute('x1', xv); l.setAttribute('x2', xv); l.style.display = ''; });
    const dot = plot.querySelector('.v6w-dot');
    if (h.temp != null) { dot.setAttribute('cx', xv); dot.setAttribute('cy', PAD + ((hi - h.temp) * (HT - 2 * PAD)) / Math.max(1, hi - lo)); dot.style.display = ''; }
    tip.innerHTML = `<b>${esc(h.hora)}</b> · ${h.temp != null ? Math.round(h.temp) + '°C' : '—'} · chuva ${h.chuva_pct ?? '—'}%`;
    tip.style.display = '';
    tip.style.left = `${Math.min(r.width - 110, Math.max(0, (xv / W) * r.width - 55))}px`;
  };
  const leave = () => { plot.querySelectorAll('.v6w-cross,.v6w-dot,.v6w-tip').forEach((n) => { n.style.display = 'none'; }); };
  plot.addEventListener('pointermove', move);
  plot.addEventListener('pointerleave', leave);
}

function render() {
  const d = data || {};
  let body;
  if (!d.status) body = '<p class="v6w-muted">Carregando…</p>';
  else if (d.status === 'sem_cidade') body = '<p class="v6w-muted">Qual cidade mostrar?</p>';
  else if (d.status === 'indisponivel') body = '<p class="v6w-muted">Open-Meteo indisponível agora.</p>';
  else {
    body = `<div class="v6w-now"><span class="v6w-temp">${Math.round(d.temperatura_c)}°</span>
      <span><b>${esc(d.condicao)}</b><br>sensação ${Math.round(d.sensacao_c)}°</span></div>
      <div class="v6w-kv"><span>umidade <b>${d.umidade}%</b></span><span>vento <b>${Math.round(d.vento_kmh)} km/h</b></span>
      ${d.status === 'stale' ? '<span title="a fonte não respondeu; mostrando o último dado">desatualizado</span>' : ''}</div>
      <div class="v6w-plot">${chart(d.horas)}</div>`;
  }
  const titulo = d.cidade ? `CLIMA: ${esc(d.cidade.nome.toUpperCase())}` : 'CLIMA';
  box.innerHTML = `<div class="wh"><span class="wt">${titulo}</span>
      <div class="wc"><div class="wbtn" data-city title="Trocar cidade">✎</div><div class="wdot"></div></div></div>
    <div class="wb v6w-body">${body}
      <form class="v6w-form" style="display:${d.status === 'sem_cidade' ? 'flex' : 'none'}">
        <input class="v6-input" name="c" placeholder="Ex.: Recife" aria-label="Cidade" maxlength="80"><button class="v6-btn small">OK</button></form></div>`;
  box.querySelector('[data-city]').addEventListener('click', () => {
    const f = box.querySelector('.v6w-form'); f.style.display = f.style.display === 'none' ? 'flex' : 'none'; f.c.focus();
  });
  box.querySelector('.v6w-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const nomeC = e.target.c.value.trim(); if (!nomeC) return;
    try { data = await api('/api/actions/weather/city', { method: 'PUT', body: { nome: nomeC } }); render(); } catch (err) {
      e.target.c.value = ''; e.target.c.placeholder = err.message;
    }
  });
  bindHover(d.horas);
}

async function refresh() {
  if (document.hidden) return;
  try { data = await api('/api/actions/weather'); } catch { data = { status: 'indisponivel' }; }
  render();
}

export function mount() {
  if (box) return;
  box = document.createElement('div');
  box.className = 'w lbr show';
  box.id = 'v6-weather';
  box.setAttribute('aria-label', 'Clima');
  document.body.appendChild(box);
  render();
  refresh();
  timer = setInterval(refresh, 10 * 60 * 1000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
}

export function unmount() { clearInterval(timer); box?.remove(); box = null; }
