// Cliente da API para os modulos da v6.
// Usa o mesmo token do app.js (localStorage 'jarvis_token') e a mesma origem.

const token = () => localStorage.getItem('jarvis_token') || '';

// confirm: true marca uma acao no SO ja confirmada pelo usuario na tela
// (o backend exige o cabecalho, que outro site nao consegue enviar).
export async function api(path, { method = 'GET', body, timeout = 15000, confirm = false } = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (confirm) headers['X-Jarvis-Confirm'] = '1';
  const t = token();
  if (t) headers.Authorization = 'Bearer ' + t;
  const resp = await fetch(path, {
    method, headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(timeout),
  });
  let data = null;
  const text = await resp.text();
  try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
  if (!resp.ok) {
    const msg = (data && (data.detail || data.error)) || `HTTP ${resp.status}`;
    const err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

export function wsUrl(path) {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const t = token();
  return `${proto}://${location.host}${path}${t ? '?auth=' + encodeURIComponent(t) : ''}`;
}

// Escapa texto para innerHTML. Todo dado vindo de API externa passa por aqui.
export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function toast(msg, type = 'info') {
  if (typeof window.showToast === 'function') window.showToast(msg, type);
}

export function fmtBytes(n) {
  if (n == null) return '—';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0; let v = Number(n);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${u[i]}`;
}

export function fmtTime(ts) {
  if (!ts) return '—';
  const d = new Date(typeof ts === 'number' ? ts * 1000 : ts);
  return d.toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
}
