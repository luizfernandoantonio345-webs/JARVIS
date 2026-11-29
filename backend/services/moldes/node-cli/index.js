import { fileURLToPath } from "node:url";
import { processar } from "./lib.js";

// Lê os argumentos, chama as funções e mostra o resultado. Devolve o código de saída.
export function main(argv) {
  if (argv.length < 1) {
    console.error("Uso: node index.js <texto>");
    return 1;
  }
  try {
    console.log(processar(argv.join(" ")));
    return 0;
  } catch (erro) {
    console.error(`Erro: ${erro.message}`);
    return 1;
  }
}

// só roda quando o arquivo é executado direto (node index.js ...), não quando os testes importam
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  process.exitCode = main(process.argv.slice(2));
}
