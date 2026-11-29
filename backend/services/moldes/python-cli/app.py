"""Exemplo: deixa um texto em maiusculas. Troque pela funcionalidade pedida."""
from __future__ import annotations

import argparse
import sys


def processar(texto: str) -> str:
    """A regra do programa fica aqui (e em outras funções pequenas), nunca no main()."""
    texto = texto.strip()
    if not texto:
        raise ValueError("o texto está vazio")
    return texto.upper()


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deixa um texto em maiúsculas.")
    parser.add_argument("texto", help="texto a processar")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Lê os argumentos, chama as funções e mostra o resultado. Devolve o código de saída."""
    args = criar_parser().parse_args(argv)
    try:
        print(processar(args.texto))
    except ValueError as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
