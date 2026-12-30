"""Datas ditas em portugues, sem hora (dia civil do computador)."""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta

from services.ferramentas import _MES

from .dinheiro import SEQ, por_extenso

_SEMANA = ("segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo")
_M = "|".join(_MES)
DATA = (rf"(?:\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b(?:n?o )?(?:dia )?\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?(?![\d/])|"
        rf"\b(?:n?o )?(?:dia )?(?:\d{{1,2}}|primeiro|{SEQ})o? de (?:{_M})(?: de \d{{4}})?\b|"
        rf"\b(?:n?o )?dia (?:\d{{1,2}}|primeiro|{SEQ})\b(?: do mes que vem)?|\bdepois de amanha\b|\bhoje\b|\bamanha\b|\bontem\b|\banteontem\b|"
        rf"\b(?:n?[ao] |proxim[ao] |est[ae] )*(?:{'|'.join(_SEMANA)})\b(?:[- ]feira)?(?: que vem)?(?! parcela)|"
        rf"\b(?:em|daqui a|daqui) (?:\d{{1,3}}|{SEQ}) (?:dias?|semanas?|mes|meses)\b(?: uteis)?|\b(?:n?o )?(?:fim|final) do mes(?: que vem)?\b)")


class DataInvalida(ValueError):
    """A mensagem diz por que."""


def agora() -> datetime:
    return datetime.now()


def hoje() -> date:
    return agora().date()


def br(d: date) -> str:
    return f"{d:%d/%m/%Y}"


def de_br(t: str) -> date:
    return datetime.strptime(t, "%d/%m/%Y").date()


def mais_meses(d: date, n: int, dia: int = 0) -> date:
    a, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(a, m + 1, min(dia or d.day, calendar.monthrange(a, m + 1)[1]))


def _n(x: str) -> int:
    v = 1 if x == "primeiro" else int(x) if x.isdigit() else por_extenso(x)
    if v is None:
        raise DataInvalida(f"não entendi o dia “{x}”")
    return v


def quantidade(t: str) -> tuple[int, str] | None:
    """'5 dias' / 'uma semana' -> (5, 'dia')."""
    m = re.search(rf"\b(\d{{1,3}}|{SEQ}) (dia|semana|mes)", t)
    return (_n(m.group(1)), m.group(2)) if m else None


def somar(d: date, q: tuple[int, str]) -> date:
    return mais_meses(d, q[0]) if q[1] == "mes" else d + timedelta(days=q[0] * (7 if q[1] == "semana" else 1))


def ler(t: str, base: date, passado: bool = False, perto: date | None = None) -> date:
    """Data no futuro (ou, com `passado`, a mais recente que ja foi). `perto`: a entrega
    atual, para "muda pro dia 25" ficar no mesmo mes dela."""
    t = re.sub(r"^(?:(?:no|na|o|a) )+", "", t.strip())
    fixas = {"hoje": 0, "amanha": 1, "depois de amanha": 2, "ontem": -1, "anteontem": -2}
    if t in fixas:
        d = base + timedelta(days=fixas[t])
        if (d > base) if passado else (d < base):
            raise DataInvalida("essa data ainda não chegou" if passado else "essa data já passou")
        return d
    if "uteis" in t:
        raise DataInvalida("não conto dias úteis; me diga a data")
    if re.match(r"(?:em|daqui)", t):
        return somar(base, quantidade(t))
    if re.match(r"(?:fim|final) do mes", t):
        m = mais_meses(base, 1 if "vem" in t else 0, 1)
        return m.replace(day=calendar.monthrange(m.year, m.month)[1])
    if (m := re.search("|".join(_SEMANA), t)):
        n = _SEMANA.index(m.group())
        return base - timedelta(days=(base.weekday() - n) % 7) if passado else base + timedelta(days=(n - base.weekday()) % 7 or 7 * ("vem" in t))
    try:
        if (m := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", t)):
            return _sentido(date(*map(int, m.groups())), base, passado)
        m = re.fullmatch(r"(?:dia )?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t)
        if m:
            dia, mes, ano = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        elif (m := re.fullmatch(rf"(?:dia )?(.+?)(?:(?<=\d)o)? de ({_M})(?: de (\d{{4}}))?", t)):
            dia, mes, ano = _n(m.group(1)), _MES[m.group(2)], int(m.group(3) or 0)
        else:
            m = re.fullmatch(r"dia (.+?)( do mes que vem)?", t)
            if not m:
                raise DataInvalida(f"não entendi a data “{t}”")
            return _so_dia(_n(m.group(1)), base, passado, perto, bool(m.group(2)))
        if ano:
            return _sentido(date(ano + 2000 if ano < 100 else ano, mes, dia), base, passado)
        if not (1 <= mes <= 12 and 1 <= dia <= calendar.monthrange(2028, mes)[1]):
            raise ValueError
        for k in range(5):                       # 29/02 pode estar a 4 anos
            a = base.year - k if passado else base.year + k
            if dia <= calendar.monthrange(a, mes)[1]:
                d = date(a, mes, dia)
                if (d <= base) if passado else (d >= base):
                    return d
        raise ValueError
    except DataInvalida:
        raise
    except ValueError:
        raise DataInvalida("essa data não existe") from None


def _sentido(d: date, base: date, passado: bool) -> date:
    if passado and d > base:
        raise DataInvalida("essa data ainda não chegou")
    if not passado and d < base:
        raise DataInvalida("essa data já passou")
    return d


def _so_dia(dia: int, base: date, passado: bool, perto: date | None, mes_que_vem: bool) -> date:
    if not 1 <= dia <= 31:
        raise DataInvalida("essa data não existe")
    inicio = mais_meses(base, 1, 1) if mes_que_vem else base
    if perto and perto > base and not mes_que_vem and dia <= calendar.monthrange(perto.year, perto.month)[1] and perto.replace(day=dia) >= base:
        return perto.replace(day=dia)
    for k in range(3):
        m = mais_meses(inicio, -k if passado else k, 1)
        if dia <= calendar.monthrange(m.year, m.month)[1]:
            d = m.replace(day=dia)
            if (d <= base) if passado else (d >= inicio):
                return d
    raise DataInvalida("essa data não existe")
