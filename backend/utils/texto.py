"""Texto sem acento, num lugar so. Cada um tem um uso:

    sem_acento("Ação")         "Acao"          tira os acentos e mais nada
    normal("  Ação  Boa ")     "acao boa"      para comparar: minusculo, sem acento, um espaco so
    plano("É às 9h")           "e as 9h"       minusculo e sem acento com as MESMAS posicoes:
                                               o que a regra achar em `plano` se recorta do original
"""
import re
import unicodedata


def sem_acento(x: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", x) if not unicodedata.combining(c))


def normal(x: str | None) -> str:
    return re.sub(r"\s+", " ", sem_acento((x or "").lower())).strip()


def plano(x: str) -> str:
    return "".join(unicodedata.normalize("NFKD", c)[:1].lower()[:1] or c for c in x)
