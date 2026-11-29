// A regra do programa fica aqui, em funções pequenas exportadas. Troque pelo que foi pedido.

export function processar(texto) {
  const limpo = String(texto ?? "").trim();
  if (!limpo) {
    throw new Error("o texto está vazio");
  }
  return limpo.toUpperCase();
}
