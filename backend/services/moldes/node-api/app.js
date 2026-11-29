// Exemplo: API de anotações em memória, só com módulos nativos. Troque pelo que foi pedido.
import http from "node:http";

export function criarApp() {
  const notas = new Map();
  let proximo = 1;

  function responder(res, status, corpo) {
    res.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
    res.end(corpo === undefined ? "" : JSON.stringify(corpo));
  }

  async function lerJson(req) {
    let texto = "";
    for await (const parte of req) texto += parte;
    try {
      return JSON.parse(texto || "{}");
    } catch {
      return null;
    }
  }

  return http.createServer(async (req, res) => {
    const url = new URL(req.url, "http://localhost");
    const m = url.pathname.match(/^\/notas\/(\d+)$/);
    if (url.pathname === "/notas" && req.method === "GET") {
      return responder(res, 200, [...notas.values()]);
    }
    if (url.pathname === "/notas" && req.method === "POST") {
      const dados = await lerJson(req);
      if (!dados || typeof dados.texto !== "string" || !dados.texto.trim()) {
        return responder(res, 422, { erro: "texto obrigatório" });
      }
      const nota = { id: proximo++, texto: dados.texto.trim() };
      notas.set(nota.id, nota);
      return responder(res, 201, nota);
    }
    if (m && req.method === "GET") {
      const nota = notas.get(Number(m[1]));
      return nota ? responder(res, 200, nota) : responder(res, 404, { erro: "nota não encontrada" });
    }
    if (m && req.method === "DELETE") {
      return notas.delete(Number(m[1])) ? responder(res, 204) : responder(res, 404, { erro: "nota não encontrada" });
    }
    return responder(res, 404, { erro: "rota não encontrada" });
  });
}
