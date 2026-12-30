"""Banco de perguntas e correcao por regra: a nota sai daqui, nunca do modelo."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from services.lembretes import _norm_txt

ARQUIVO = Path(__file__).with_name("perguntas.json")
PENA_ERRO = 3
_NEGA = re.compile(r"\b(?:nao|nunca|jamais|nem|sem|not|never|don t|without)\b[^.]{0,18}$")


class Correcao(NamedTuple):
    nota: int
    acertos: list[int]           # indices dos pontos
    faltas: list[int]
    erros: list[tuple[str, str]]  # (correcao em portugues, em ingles)


def norm(t: str) -> str:
    return re.sub(r"[\W_]+", " ", _norm_txt(t)).strip()


@lru_cache(maxsize=1)
def banco() -> dict:
    b = json.loads(ARQUIVO.read_text(encoding="utf-8"))
    for p in b["perguntas"]:
        p["_rx"] = [re.compile(rf"\b(?:{x[2]})") for x in p["pontos"]]
        p["_erros"] = [(re.compile(rf"\b(?:{rx})"), (pt, en)) for rx, pt, en in p["erros"]]
    b["por_id"] = {p["id"]: p for p in b["perguntas"]}
    b["_temas"] = {k: re.compile(rf"\b(?:{t['palavras']})\b") for k, t in b["temas"].items()}
    return b


def pergunta(pid: str) -> dict:
    return banco()["por_id"][pid]


def temas_em(t: str) -> list[str]:
    """Os temas citados num texto ja normalizado."""
    return [k for k, rx in banco()["_temas"].items() if rx.search(t)]


def corrigir(p: dict, resposta: str, dicas: int = 0) -> Correcao:
    """Pontos dados como dica (os primeiros `dicas`) nao contam na nota."""
    t = norm(resposta)
    acertos = [i for i, rx in enumerate(p["_rx"]) if rx.search(t)]
    erros = [c for rx, c in p["_erros"] if (m := rx.search(t)) and not _NEGA.search(t[:m.start()])]
    valem = sum(i >= dicas for i in acertos)
    nota = round(10 * valem / len(p["_rx"])) - (PENA_ERRO if erros else 0)
    return Correcao(max(0, nota), acertos, [i for i in range(len(p["_rx"])) if i not in acertos], erros)
