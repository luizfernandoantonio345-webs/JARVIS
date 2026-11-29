import test from "node:test";
import assert from "node:assert/strict";
import { criarApp } from "./app.js";

// cada teste sobe a API numa porta livre e fecha no fim
async function comApi(t) {
  const servidor = criarApp();
  await new Promise((ok) => servidor.listen(0, "127.0.0.1", ok));
  t.after(() => servidor.close());
  return `http://127.0.0.1:${servidor.address().port}`;
}

test("começa vazia", async (t) => {
  const base = await comApi(t);
  assert.deepEqual(await (await fetch(`${base}/notas`)).json(), []);
});

test("cria e obtém", async (t) => {
  const base = await comApi(t);
  const r = await fetch(`${base}/notas`, { method: "POST", body: JSON.stringify({ texto: "comprar pão" }) });
  assert.equal(r.status, 201);
  const nota = await r.json();
  assert.deepEqual(nota, { id: 1, texto: "comprar pão" });
  assert.deepEqual(await (await fetch(`${base}/notas/1`)).json(), nota);
});

test("texto vazio é recusado", async (t) => {
  const base = await comApi(t);
  const r = await fetch(`${base}/notas`, { method: "POST", body: JSON.stringify({ texto: " " }) });
  assert.equal(r.status, 422);
});

test("apaga e depois não acha", async (t) => {
  const base = await comApi(t);
  await fetch(`${base}/notas`, { method: "POST", body: JSON.stringify({ texto: "x" }) });
  assert.equal((await fetch(`${base}/notas/1`, { method: "DELETE" })).status, 204);
  assert.equal((await fetch(`${base}/notas/1`)).status, 404);
});
