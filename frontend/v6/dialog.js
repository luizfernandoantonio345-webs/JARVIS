// Dialogo modal da v6. Botao com disabled:true so libera quando a caixa
// [data-ack] ("entendi o que sera feito") estiver marcada. Esc fecha so o dialogo.
import { esc } from './api.js';

export function dialog(title, html, actions) {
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
