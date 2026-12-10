// Conexao com /ws/v6: assinatura de topicos e reconexao com backoff.
import { wsUrl } from './api.js';

const handlers = new Map();          // topico -> Set(fn)
const wanted = new Set(['ui']);
let ws = null;
let retry = 0;

function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
}

function connect() {
  ws = new WebSocket(wsUrl('/ws/v6'));
  ws.onopen = () => { retry = 0; send({ op: 'sub', topics: [...wanted] }); };
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    for (const fn of handlers.get(msg.topic) || []) {
      try { fn(msg); } catch (e) { console.warn('[v6] handler falhou', e); }
    }
  };
  ws.onclose = () => {
    const wait = Math.min(30000, 500 * 2 ** retry++);
    setTimeout(connect, wait);
  };
  ws.onerror = () => { try { ws.close(); } catch { /* fecha e reconecta */ } };
}

export function start() { if (!ws) connect(); }

// Assina um topico; devolve a funcao que cancela.
export function on(topic, fn) {
  if (!handlers.has(topic)) handlers.set(topic, new Set());
  handlers.get(topic).add(fn);
  if (!wanted.has(topic)) { wanted.add(topic); send({ op: 'sub', topics: [topic] }); }
  return () => {
    const set = handlers.get(topic);
    set.delete(fn);
    if (!set.size && topic !== 'ui') {
      wanted.delete(topic);
      send({ op: 'unsub', topics: [topic] });
    }
  };
}
