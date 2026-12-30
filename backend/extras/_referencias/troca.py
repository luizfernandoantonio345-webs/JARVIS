"""O mesmo pedido com um pedaco trocado: "o mesmo as 10h", "e amanha?", "e no projeto X?"."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime

from extras._referencias.memoria import _NAO_E_PESSOA, _NOME
from services import agir, base_pessoal as bp, info_tempo_real as info, lembretes as lb

_SOBRAS = re.compile(r"\b(?:e|o|a|os|as|de|do|da|em|no|na|nos|nas|para|pra|pro|por|favor|tambem|agora|so|que|mas|porem|com|projeto|horario|"
                     r"senhor|friday|jarvis|entao)\b|[\s,.;:!?-]")
_PLATAFORMA = re.compile(r"\b(?:n[oa] |pel[oa] )?(spotify|youtube)\b")
_AGENDA = re.compile(r"\b(?:lembr\w+|agenda|rotina|compromissos?|tenho|reuniao|reunioes|clima|tempo|chov\w+|chuva|temperatura|previsao|"
                     r"frio|calor|jogos?)\b")
_DURACAO = re.compile(r"(?:em|daqui|dentro)\b")
_PARA = re.compile(r"(?:pr[oa]|para|ao)\b", re.I)
_NOVO_PROJETO = re.compile(r"\bprojeto (?:d[aeo]s? )?([\w][\w\- ]*)$")


def alinhar(texto: str) -> str:
    """Minusculo e sem acento, com o MESMO tamanho: a posicao vale nos dois."""
    def um(c: str) -> str:
        b = "".join(x for x in unicodedata.normalize("NFKD", c.lower()) if not unicodedata.combining(x))
        return b if len(b) == 1 else c
    return "".join(um(c) for c in texto)


@dataclass
class Mudanca:
    hora: str = ""
    dia: str = ""
    projeto: str = ""
    plataforma: str = ""
    cidade: str = ""
    moeda: str = ""
    pessoa: str = ""


def _hora(t: str) -> tuple[int, int] | None:
    h, d = lb._horario(t, datetime.now()), lb._duracao(t)
    if d and _DURACAO.match(t[d[1]:]):           # antes do horario: "daqui a 20 minutos" nao e "as 20"
        ini, fim = d[1], d[2]
    elif h and re.match(r"(?:as|ao|a) (?:\d|mei[ao])|as ", t[h[1]:h[2]]):
        ini, fim = h[1], h[2]
    elif (m := agir._HORA_DITA.search(t)):
        ini, fim = m.span()
    else:
        return None
    return ini, ini + len(t[ini:fim].rstrip())


def ler(resto: str, base: str) -> Mudanca | None:
    """O que muda; None se sobrar qualquer palavra que nao seja uma troca ("e amanha eu tenho prova")."""
    t, b, m = alinhar(resto), alinhar(base), Mudanca()

    def tirar(ini: int, fim: int) -> str:
        nonlocal t
        t = t[:ini] + " " * (fim - ini) + t[fim:]
        return resto[ini:fim].strip()
    if (h := _hora(t)):
        m.hora = tirar(*h)
        if m.hora[0].isdigit():
            m.hora = "às " + m.hora
    if (d := agir._DIA_DITO.search(t)):
        m.dia = tirar(*d.span())
    if (p := _PLATAFORMA.search(t)) and re.search(r"\b(?:toc|coloc|bot|spotify|youtube)", b):
        tirar(*p.span())
        m.plataforma = p.group(1)
    if bp._DO_PROJETO.search(b):
        if (p := _NOVO_PROJETO.search(t.rstrip(" ,.?!"))):
            m.projeto = tirar(*p.span(1))
        elif (p := re.search(r"\b(?:n|d)[oa] ([\w][\w\- ]*)$", t.rstrip(" ,.?!"))) and (achado := bp.achar_projeto(p.group(1))):
            tirar(*p.span(1))
            m.projeto = achado["nome"]
    i = info.entender(re.sub(r"[?!.,]", " ", b).strip()) or {}
    if i.get("intent") == "cotacao" and (c := re.search(r"\b(?:" + "|".join(info._MOEDAS) + r")\b", t)):
        m.moeda = tirar(*c.span())
    if i.get("intent") == "clima" and (c := re.search(r"\b(?:em|no|na|para|pra) ([a-z][a-z'\-]+(?: [a-z'\-]+){0,3})\s*[?.!]*\s*$", t)):
        m.cidade = tirar(*c.span(1))
    if (p := _NOME.fullmatch(re.sub(r"(?i)\b(?:tamb[eé]m|agora)\b|[?.!]", "", resto).strip())) and _pessoa(base, p.group(0)):
        m.pessoa, t = p.group(0), ""
    return m if m != Mudanca() and not _SOBRAS.sub("", t) else None


def _pessoa(base: str, nova: str) -> tuple[int, int] | None:
    """Onde esta a UNICA pessoa do pedido, no mesmo papel da nova ("pro Pedro" nao troca "reuniao com o Joao")."""
    ps = [p for p in _NOME.finditer(base) if alinhar(p.group(1).split()[0]) not in _NAO_E_PESSOA]
    mesmo_papel = len(ps) == 1 and (bool(_PARA.match(ps[0].group(0))) == bool(_PARA.match(nova)))
    return ps[0].span() if mesmo_papel else None


def _por(base: str, vao: tuple[int, int] | None, novo: str) -> str:
    if vao:
        return base[:vao[0]] + novo + base[vao[1]:]
    corpo = base.rstrip(" ?!.")
    return f"{corpo} {novo}{base[len(corpo):]}"


def trocar(base: str, m: Mudanca, acao: bool) -> str | None:
    """O pedido `base` com a troca, ou None se ela nao cabe nele."""
    novo = base
    if m.projeto:
        novo = _por(novo, bp._DO_PROJETO.search(alinhar(novo)).span(1), m.projeto)
    if m.dia:
        a = alinhar(novo)
        d, r = agir._DIA_DITO.search(a), lb._repeticao(a)
        vao = (r[1], r[1] + len(a[r[1]:r[2]].rstrip())) if r else d.span() if d else None
        if not vao and not _AGENDA.search(a):
            return None
        dia = re.sub(r"^n[oa] ", "", m.dia) if vao and re.search(r"\b(?:de|da|do|para|pra) $", a[:vao[0]]) else m.dia
        novo = _por(novo, vao, dia)
    if m.hora:
        a = alinhar(novo)
        vao = _hora(a)
        if not vao and not (acao and agir._FALA_LEMBRETE.search(a)):
            return None
        novo = _por(novo, vao, m.hora)
        dia = agir._DIA_DITO.search(alinhar(novo))
        if _DURACAO.match(alinhar(m.hora)) and dia:      # "na sexta daqui a 20 minutos" nao existe
            novo = re.sub(r"\s+", " ", novo[:dia.start()] + novo[dia.end():])
    if m.pessoa:
        novo = _por(novo, _pessoa(novo, m.pessoa), m.pessoa)
    if m.plataforma:
        p = _PLATAFORMA.search(alinhar(novo))
        novo = _por(novo, p.span() if p else None, f"no {m.plataforma}")
    if m.moeda:
        c = re.search(r"\b(?:" + "|".join(info._MOEDAS) + r")\b", alinhar(novo))
        novo = _por(novo, c.span() if c else None, m.moeda)
    if m.cidade:
        a = alinhar(novo)
        cidade = (info.entender(re.sub(r"[?!.,]", " ", a).strip()) or {}).get("cidade")
        i = a.rfind(cidade) if cidade else -1
        novo = _por(novo, (i, i + len(cidade)), m.cidade) if i >= 0 else _por(novo, None, f"em {m.cidade}")
    return novo if novo != base else None
