import test from "node:test";
import assert from "node:assert/strict";
import { processar } from "./lib.js";
import { main } from "./index.js";

test("processa texto normal", () => {
  assert.equal(processar("olá mundo"), "OLÁ MUNDO");
});

test("tira espaços das pontas", () => {
  assert.equal(processar("  oi  "), "OI");
});

test("texto vazio é erro", () => {
  assert.throws(() => processar("   "), /vazio/);
});

test("main mostra o resultado", (t) => {
  const log = t.mock.method(console, "log", () => {});
  assert.equal(main(["abc"]), 0);
  assert.equal(log.mock.calls[0].arguments[0], "ABC");
});

test("main sem argumentos devolve 1", (t) => {
  t.mock.method(console, "error", () => {});
  assert.equal(main([]), 1);
});
