"""Dinheiro em centavos inteiros. As regex rodam sobre o texto liso (sem acento, minusculo)."""
from __future__ import annotations

import re
from decimal import Decimal
from typing import NamedTuple

_ATE_19 = ("um dois tres quatro cinco seis sete oito nove dez onze doze treze quatorze quinze dezesseis dezessete dezoito dezenove").split()
PALAVRAS = {w: i for i, w in enumerate(_ATE_19, 1)} | {"uma": 1, "duas": 2, "catorze": 14, "cem": 100, "cento": 100} | {
    w: i * 10 for i, w in enumerate("vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split(), 2)} | {
    w: i * 100 for i, w in enumerate("duzentos trezentos quatrocentos quinhentos seiscentos setecentos oitocentos novecentos".split(), 2)}
_W = r"\b(?:mil|" + "|".join(sorted(PALAVRAS, key=len, reverse=True)) + r")\b"
SEQ = rf"{_W}(?:(?: e | ){_W}){{0,7}}"       # o maior numero ate um milhao tem 8 palavras
# "1,500" fica de fora: pode ser 1,50 ou 1500, e com dinheiro nao se chuta
DIG = r"(?<![\d.,/])(?:\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?![\d/]|[.,]\d)"
_NAO_E_DINHEIRO = (r"(?! ?(?:%|x\b|por cento|vezes|parcelas?|centavos|milh|dias?\b|semanas?|mes\b|meses|anos?\b|horas?|h\b|paginas?|telas?|"
                   r"sites?|pessoas?|freelas?|projetos?))")
VALOR = (rf"(?:r\$ ?)?(?:{DIG}|{SEQ}){_NAO_E_DINHEIRO}(?: ?(?:mil|k)\b(?: e (?:{DIG}|{SEQ}){_NAO_E_DINHEIRO})?)?"
         rf"(?: (?:reais|real|contos?|pilas?|paus)\b)?(?: e (?:{SEQ}|\d{{1,2}}) centavos\b)?")
_VALOR = re.compile(VALOR)
_PARTES = re.compile(rf"(r\$ ?)?({DIG}|{SEQ})( ?(?:mil|k)\b)?(?: e ({DIG}|{SEQ})(?! centavos))?( (?:reais|real|contos?|pilas?|paus))?(?: e ({SEQ}|\d{{1,2}}) centavos)?")
MAXIMO = 10_000_000_00


class Valor(NamedTuple):
    centavos: int
    ini: int
    fim: int
    forte: bool                                  # tem marca de dinheiro (R$, reais, mil)


def por_extenso(seq: str) -> int | None:
    """'dois mil e trezentos' -> 2300; 'dois tres' -> None."""
    total, grupo, casa = 0, 0, 1000
    for w in seq.split():
        if w == "e":
            continue
        if w == "mil":
            if total:
                return None
            total, grupo, casa = (grupo or 1) * 1000, 0, 1000
            continue
        v = PALAVRAS[w]
        minha = 100 if v >= 100 else 10 if v >= 10 else 1
        if minha >= casa:
            return None
        grupo, casa = grupo + v, 1 if v < 20 else minha
    return total + grupo


def _numero(x: str) -> Decimal | None:
    if not x[0].isdigit():
        n = por_extenso(x)
        return None if n is None else Decimal(n)
    if "," in x or re.fullmatch(r"\d{1,3}(?:\.\d{3})+", x):
        x = x.replace(".", "").replace(",", ".")
    return Decimal(x)


def _ler(trecho: str) -> tuple[int, bool] | None:
    m = _PARTES.fullmatch(trecho)
    if not m:
        return None
    rs, n, mil, resto, moeda, cent = m.groups()
    v = _numero(n)
    if v is None or (resto and not mil):
        return None
    if mil:
        v *= 1000
        if resto:
            r = _numero(resto)
            if r is None or r >= 1000:
                return None
            v += r
    c = v * 100
    if cent:
        extra = int(cent) if cent.isdigit() else por_extenso(cent)
        if extra is None or extra > 99:
            return None
        c += extra
    if c != int(c) or not 0 < c <= MAXIMO:
        return None
    return int(c), bool(rs or mil or moeda or cent or (not n[0].isdigit() and v >= 100))


def achar(liso: str) -> Valor | None:
    """O valor da frase: primeiro o que tem marca de dinheiro; numero solto so com 3 digitos ou mais."""
    solto = None
    for m in _VALOR.finditer(liso):
        r = _ler(m.group())
        if r and r[1]:
            return Valor(r[0], m.start(), m.end(), True)
        if r and not solto and m.group()[0].isdigit() and r[0] >= 100_00:
            solto = Valor(r[0], m.start(), m.end(), False)
    return solto


def centavos(liso: str) -> int | None:
    """O texto inteiro e um valor."""
    r = _ler(liso.strip().lower())
    return r[0] if r else None


def forte(liso: str) -> bool:
    r = _ler(liso.strip())
    return bool(r and r[1])


def brl(c: int) -> str:
    return f"R$ {c // 100:,}".replace(",", ".") + f",{c % 100:02d}"


def falado(c: int) -> str:
    r, k = divmod(c, 100)
    partes = [f"{r} rea{'l' if r == 1 else 'is'}"] if r else []
    return " e ".join(partes + ([f"{k} centavo{'s' if k > 1 else ''}"] if k else [])) or "0 reais"
