// Configuracoes da v6: estado das feature flags e preferencias locais.
import { esc } from '../api.js';

const FLAG_INFO = {
  orb: ['FEATURE_ORB', 'Orb 3D reativo + menu e busca global'],
  productivity: ['FEATURE_PRODUCTIVITY', 'Tarefas, lembretes, hábitos, timers, copiados, rotinas, gravar tela'],
  pc_health: ['FEATURE_PC_HEALTH', 'Meu PC: saúde, limpeza e processos'],
  globe: ['FEATURE_GLOBE', 'Globo com camadas de dados públicos'],
  office3d: ['FEATURE_OFFICE3D', 'Escritório 3D dos agentes'],
  connectors: ['FEATURE_CONNECTORS', 'Conexões: e-mail, GitHub, Notion, WhatsApp, MCP…'],
  actions: ['FEATURE_ACTIONS', 'Atalhos físicos (Stream Deck, hotkeys) e widget de clima'],
};

export function mount(el, ctx) {
  const rows = Object.entries(FLAG_INFO).map(([k, [env, desc]]) => `
    <tr><td><code>${env}</code></td><td>${esc(desc)}</td>
    <td>${ctx.flags[k] ? '<span class="v6-badge v6-ok">ligada</span>' : '<span class="v6-badge v6-muted">desligada</span>'}</td></tr>`).join('');
  const perm = 'Notification' in window ? Notification.permission : 'indisponível';
  el.innerHTML = `
    <div class="v6-grid" style="grid-template-columns:1fr">
      <section class="v6-card">
        <h2>Feature flags</h2>
        <p class="v6-muted" style="margin-bottom:8px">Definidas no <code>.env</code> (aceita também o prefixo <code>JARVIS_</code>). Reinicie o backend depois de mudar.</p>
        <table class="v6-table"><thead><tr><th>Variável</th><th>Recurso</th><th>Estado</th></tr></thead><tbody>${rows}</tbody></table>
      </section>
      <section class="v6-card">
        <h2>Preferências deste navegador</h2>
        <div class="v6-row"><label for="v6-city">Cidade do clima</label>
          <input id="v6-city" class="v6-input" value="${esc(localStorage.getItem('v6_weather_city') || '')}" placeholder="ex.: São Paulo">
          <button class="v6-btn" id="v6-city-save" type="button">Salvar</button></div>
        <div class="v6-row"><span>Notificações nativas: <b id="v6-perm">${esc(perm)}</b></span>
          <button class="v6-btn" id="v6-perm-btn" type="button" ${perm === 'granted' || perm === 'indisponível' ? 'disabled' : ''}>Permitir</button></div>
      </section>
      <section class="v6-card">
        <h2>Sexta-Feira (v5)</h2>
        <div class="v6-row"><button class="v6-btn" id="v6-open-v5" type="button">Abrir painel de configurações</button></div>
      </section>
    </div>`;
  el.querySelector('#v6-city-save').addEventListener('click', () => {
    localStorage.setItem('v6_weather_city', el.querySelector('#v6-city').value.trim());
    window.dispatchEvent(new Event('v6:weather-city'));
    window.showToast && window.showToast('Cidade salva', 'ok');
  });
  el.querySelector('#v6-perm-btn').addEventListener('click', async () => {
    const p = await Notification.requestPermission();
    el.querySelector('#v6-perm').textContent = p;
  });
  el.querySelector('#v6-open-v5').addEventListener('click', () => {
    location.hash = '#/home';
    window.toggleSettings && window.toggleSettings();
  });
}
