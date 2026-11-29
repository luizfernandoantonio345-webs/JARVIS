"""Esqueletos testados para o programador (item 2 do plano).

Modelo pequeno erra mais em estrutura (como chamar o main num modulo ES, como
o teste importa o codigo, como testar uma API) do que na regra do programa.
Partindo de um esqueleto que JA passa na verificacao, ele so troca o exemplo
pela funcionalidade pedida.

Cada pasta aqui e um projeto completo e testado (backend/tests/test_programador.py
confere que todos passam em programador.verificar).
"""
from __future__ import annotations

import re
from pathlib import Path

PASTA = Path(__file__).resolve().parent

_API = re.compile(r"\b(api|rest|endpoint|endpoints|crud|backend|servidor|server|rotas?)\b")
# interativos e com servico externo: o esqueleto de terminal atrapalharia
_SEM_MOLDE = re.compile(r"\b(jogo|joguinho|bot|robo|telegram|discord|whatsapp|interface grafica|tkinter|pygame|"
                        r"janela|scraper|raspador)\b")


def disponiveis() -> list[str]:
    return sorted(p.name for p in PASTA.iterdir() if p.is_dir() and not p.name.startswith(("_", ".")))


def escolher(t: str, linguagem: str) -> str | None:
    """t normalizado (sem acento, minusculo)."""
    if _SEM_MOLDE.search(t):
        return None
    tipo = "api" if _API.search(t) else "cli"
    nome = f"{'node' if linguagem == 'node' else 'python'}-{tipo}"
    return nome if (PASTA / nome).is_dir() else None


def arquivos(nome: str) -> dict[str, str]:
    p = PASTA / nome
    return {f.relative_to(p).as_posix(): f.read_text() for f in sorted(p.rglob("*"))
            if f.is_file() and "__pycache__" not in f.parts and not f.name.startswith(".")}
