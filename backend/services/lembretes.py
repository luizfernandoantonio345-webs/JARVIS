"""Lembretes e timers por voz.

    "me lembra em 20 minutos de tirar o bolo"
    "timer de 5 minutos"
    "me lembra as 15h30 de ligar para o Joao"
    "me lembra amanha as 9 da reunião"
    "me lembra de estudar ingles todo dia as 15h"          (repete)
    "me lembra da academia de segunda a sexta as 19h"      (repete)
    "qual a minha rotina hoje" / "o que eu tenho hoje"
    "quais sao meus lembretes" / "cancela o lembrete do bolo" / "cancela todos os lembretes"

Guardados em SQLite (sobrevivem a reinicio do PC). Um laco em segundo plano
dispara na hora: notificacao na area de trabalho + a interface fala.
Lembrete que venceu com o PC desligado dispara ao ligar, avisando o atraso.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

from utils.texto import normal

log = logging.getLogger("jarvis.lembretes")

DB = Path(os.getenv("JARVIS_LEMBRETES_DB") or Path(__file__).resolve().parents[1] / "data" / "lembretes.db")


def _conn() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB)
    c.execute("""CREATE TABLE IF NOT EXISTS lembretes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        texto TEXT NOT NULL,
        quando REAL NOT NULL,
        criado REAL NOT NULL,
        feito INTEGER NOT NULL DEFAULT 0)""")
    # dias da semana em que repete (0=segunda ... 6=domingo); '' = uma vez so
    if "dias" not in {r[1] for r in c.execute("PRAGMA table_info(lembretes)")}:
        c.execute("ALTER TABLE lembretes ADD COLUMN dias TEXT NOT NULL DEFAULT ''")
    # o que o Senhor respondeu quando o lembrete tocou: feito | adiado | pulado
    c.execute("""CREATE TABLE IF NOT EXISTS historico (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        texto TEXT NOT NULL,
        estado TEXT NOT NULL)""")
    return c


# ── Numeros e horarios falados ────────────────────────────────────────────────

_NUM = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7,
    "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14, "catorze": 14,
    "quinze": 15, "dezesseis": 16, "dezessete": 17, "dezoito": 18, "dezenove": 19, "vinte": 20,
    "vinte e cinco": 25, "trinta": 30, "quarenta": 40, "quarenta e cinco": 45, "cinquenta": 50,
    "sessenta": 60, "noventa": 90, "meia": 0.5,
}
_MINUTO = r"(?:vinte e cinco|quarenta e cinco|cinquenta|quarenta|trinta|vinte|quinze|dez|cinco|\d{1,2})"
_N = r"(\d+(?:[.,]\d+)?|" + "|".join(sorted(map(re.escape, _NUM), key=len, reverse=True)) + r")"


def _valor(x: str) -> float:
    x = x.strip()
    return float(x.replace(",", ".")) if x[0].isdigit() else float(_NUM[x])


def _duracao(t: str) -> tuple[float, int, int] | None:
    """'20 minutos', 'uma hora e meia', '1h30', 'meia hora' -> (segundos, ini, fim)."""
    m = re.search(rf"\b(?:em|daqui a|daqui|dentro de|de|por|tipo)\s+(?:uns |umas )?({_N}\s*(?:horas?|h|minut(?:o|inho)s?|min|segundos?|seg|s)\b"
                  rf"(?:\s*(?:e\s+)?(?:{_N}\s*(?:minutos?|min)|meia))?|meia hora|uma hora e meia)", t)
    if not m:
        return None
    exp = m.group(1)
    if exp == "meia hora":
        return 1800, m.start(), m.end()
    if exp == "uma hora e meia":
        return 5400, m.start(), m.end()
    total = 0.0
    for num, unid in re.findall(rf"{_N}\s*(horas?|h|minut(?:o|inho)s?|min|segundos?|seg|s)\b", exp):
        v = _valor(num)
        total += v * (3600 if unid.startswith("h") else 60 if unid.startswith("m") else 1)
    if re.search(r"\be\s+meia\b", exp):
        total += 1800 if re.search(r"hora|\bh\b", exp) else 30
    return (total, m.start(), m.end()) if total > 0 else None


_H = (rf"(?P<h>meio[- ]dia|meia[- ]noite|{_N})(?:\s*(?:h|:|horas?)\s*(?P<m1>\d{{1,2}})?\b)?"
      rf"(?:\s*e\s+(?P<m2>meia|{_MINUTO})\b)?(?:\s*(?:da|de|a)\s+(?P<per>manha|tarde|noite|madrugada)\b)?")
_FALTAM = re.compile(rf"\b(?:(?:as|a|ao)\s+)?(?P<menos>{_MINUTO})\s+(?:minutos?\s+)?(?:pras|pra as|para as|pro|pra)\s+(?P<h>meio[- ]dia|meia[- ]noite|{_N})\b(?!\s*(?:pessoas?|reais))"
                     r"(?:\s*(?:da|de)\s+(?P<per>manha|tarde|noite|madrugada)\b)?")
_AS_TANTAS = re.compile(rf"\b(?:la\s+)?(?:as|a|ao|pras|pra as|pelas|por volta d[ae]s?)\s+{_H}")
# Sem "as": so o que nao deixa duvida ("meio-dia", "8 da noite", "17h", "amanha 7 e meia").
_SOLTO = re.compile(rf"\b{_H}")
_DE_ATE = re.compile(rf"\b(?:das|de|da)\s+(?P<h>meio[- ]dia|{_N})(?:\s*(?:h|:|horas?)\s*(?P<m1>\d{{1,2}})?)?(?P<per>)\s+(?:as|ate as|ate|a)\s+(?:meio[- ]dia|{_N})(?:\s*(?:h|:|horas?)\s*(?:\d{{1,2}})?\b|\b(?! \w+ em))")
_HOJE_E = r"(?:\b(?:amanha|hoje|cedo|manha|tarde|noite)|\s{3})[\s,]*"


def _horario_dito(t: str) -> re.Match | None:
    """Onde a frase diz a hora. "as 9" vale sempre; sem o "as", so quando nao ha duvida."""
    m = _FALTAM.search(t) or _AS_TANTAS.search(t)
    if m:
        return m
    for m in _SOLTO.finditer(t):
        if m["h"].startswith(("meio", "meia-", "meia ")) or m["per"] or re.fullmatch(r"\d{1,2}(?:h(?:\d{2})?|:\d{2})", m.group().strip()):
            return m
        if m["h"] != "meia" and re.search(_HOJE_E + "$", t[:m.start()]) and re.match(r"\s*(?:$|,|(?:me|de|pra|para|do|da|que|nao)\b|\s{2})", t[m.end():]):
            return m
    return None


def _horario(t: str, agora: datetime, literal: bool = False) -> tuple[datetime, int, int] | None:
    """'as 15h30', 'as 9 da manha', 'amanha as 8', 'meio-dia', 'quinze pras cinco' -> (datetime, ini, fim).
    literal: "as 7" e 7h (lembrete que repete), sem virar 19h por ja ter passado."""
    amanha = bool(re.search(r"\bamanha\b", t))
    m = _DE_ATE.search(t)                         # "das 14h as 16h": avisa no comeco
    depois = m.end() if m else 0
    m = m or _horario_dito(t)
    if not m:
        return None
    g, ini, fim = m.groupdict(), m.start(), m.end()
    periodo = g["per"]
    if not periodo:                               # "hoje de noite, la pras 10", "quinta de manha as 7"
        p = re.search(r"\b(?:(?:de|da|a) (?P<p>manha|tarde|noite|madrugada)|(?P<c>cedo))[\s,]*$", t[:ini])
        d = None if p else re.match(r"[\s,]*de (?P<p>manha|tarde|noite|madrugada)\b", t[fim:])
        if p:
            periodo, ini = p["p"] or "manha", p.start()
        elif d:
            periodo, fim = d["p"], fim + d.end()
    if g["h"].startswith("meio"):
        h, mi = 12, 0
    elif g["h"] == "meia":
        return None
    elif g["h"].startswith("meia"):
        h, mi = 0, 0
    else:
        h, mi = int(_valor(g["h"])), int(g.get("m1") or 0)
        if periodo in ("tarde", "noite") and h < 12:
            h += 12
    if (e := g.get("m2")):
        mi = 30 if e == "meia" else int(_valor(e))
    if not (0 <= h < 24 and 0 <= mi < 60):
        return None
    alvo = agora.replace(hour=h, minute=mi, second=0, microsecond=0)
    if g.get("menos"):
        alvo -= timedelta(minutes=int(_valor(g["menos"])))
        if alvo.date() < agora.date():
            alvo += timedelta(days=1)
    if amanha:
        alvo += timedelta(days=1)
    elif alvo <= agora:
        # "as 3" de tarde, se ja passou das 3 da manha e nao disse periodo
        if not literal and not periodo and h < 12 and alvo + timedelta(hours=12) > agora:
            alvo += timedelta(hours=12)
        else:
            alvo += timedelta(days=1)
    return alvo, ini, max(fim, depois)


_DIA = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
_D = r"(segunda|terca|quarta|quinta|sexta|sabado|domingo)s?(?:[- ]feiras?)?"
_NOMES = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


_MESES = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
# "segunda parcela", "quarta dose": sem "-feira", so e dia antes do horario, de "que vem", de uma ligacao ou no fim.
_ANTES_DO_DIA = r"(?:(?:n[ao]|n?est[ae]|para|pra|pro|a|o|proxim[ao]) )*"
_DIA_SO = (r"(?:(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)[- ]feira|(?:sabado|domingo)|"
           r"(?:segunda|terca|quarta|quinta|sexta)(?=\s*(?:$|[,;]|(?:as?|ao|de|do|pra|para|que|eu|no|na|proxim[ao]|ate|tenho|tem|vou|vai|temos)\b|da (?:manha|tarde|noite))))")
_DATA = re.compile(rf"\b{_ANTES_DO_DIA}(?:(?P<sem>{_DIA_SO})(?: que vem| proxim[ao])?|"
                   rf"dia (?P<d>\d{{1,2}})(?:/(?P<m>\d{{1,2}})(?:/\d{{2,4}})?| de (?P<mes>{'|'.join(_MESES)}))?|"
                   rf"(?P<dd>\d{{1,2}})/(?P<mm>\d{{1,2}})(?:/\d{{2,4}})?|(?P<depois>depois de amanha)|"
                   rf"daqui (?:a |uns )?(?P<em>{_N}) (?P<un>dias?|semanas?))(?![\w/])")


def _data(t: str, agora: datetime) -> tuple[datetime, bool, int, int] | None:
    """O dia dito sozinho: "na sexta-feira", "dia 5", "10/01", "depois de amanha" ->
    (meia-noite desse dia, pode ser na semana que vem, ini, fim). Dois dias na frase, ou
    "hoje"/"amanha" junto ("amanha, da prova de sexta"): o assunto e outro."""
    achadas = [m for m in _DATA.finditer(t)]
    if len(achadas) != 1 or re.search(r"\bhoje\b|(?<!depois de )\bamanha\b", t):
        return None
    m, base = achadas[0], agora.replace(hour=0, minute=0, second=0, microsecond=0)
    if m["depois"]:
        return base + timedelta(days=2), False, m.start(), m.end()
    if m["em"]:
        return base + timedelta(days=int(_valor(m["em"]) * (7 if m["un"].startswith("semana") else 1))), False, m.start(), m.end()
    if m["sem"]:
        dias = (_DIA[re.match(r"[a-z]+", m["sem"]).group()] - agora.weekday()) % 7
        if not dias and re.search(r"\bque vem\b|\bproxim[ao]\b", m.group()):
            dias = 7                              # "quinta que vem", dito numa quinta: nao e hoje
        return base + timedelta(days=dias), True, m.start(), m.end()
    d = int(m["d"] or m["dd"])
    mes = int(m["m"] or m["mm"] or 0) or (_MESES.index(m["mes"]) + 1 if m["mes"] else 0)
    for i in range(13):                          # o proximo que ainda vem
        ano, me = divmod(agora.year * 12 + agora.month - 1 + i, 12)
        if mes and me + 1 != mes:
            continue
        try:
            dt = datetime(ano, me + 1, d)
        except ValueError:
            continue
        if dt >= base:
            return dt, False, m.start(), m.end()
    return None


def _repeticao(t: str) -> tuple[str, int, int] | None:
    """'todo dia', 'de segunda a sexta', 'toda terca e quinta', 'fim de semana'
    -> (dias da semana '0123456', ini, fim)."""
    m = re.search(r"\b(?:(?:todos? os dias|todo (?:santo )?dia)(?! (?:uteis|util|de semana)\b)|diariamente)\b", t)
    if m:
        return "0123456", m.start(), m.end()
    m = re.search(r"\b(?:tod[oa]s? (?:os )?|nos |em )?(?:dias? (?:uteis|util)|dias? de semana|durante a semana)\b", t)
    if m:
        return "01234", m.start(), m.end()
    m = re.search(r"\b(?:nos |todo |todos os |aos )?(?:fi(?:m|ns) de semana|finais de semana|final de semana)\b", t)
    if m:
        return "56", m.start(), m.end()
    m = re.search(rf"\b(?:de |das? |dos? )?{_D} (?:a|ate) (?:a |o )?{_D}", t)
    if m:
        a, b = _DIA[m.group(1)], _DIA[m.group(2)]
        return "".join(str((a + i) % 7) for i in range((b - a) % 7 + 1)), m.start(), m.end()
    # "toda segunda", "todas as tercas e quintas", "segunda, quarta e sexta"
    m = re.search(rf"\b(?:(?:todas? as |todos? os |toda |todo |nas |aos )({_D})|({_D}))((?:(?:\s*,\s*|\s+(?:e\s+)?){_D})+)?", t)
    if m and (m.group(1) or m.group(3)):
        dias = sorted({_DIA[d] for d in re.findall(r"segunda|terca|quarta|quinta|sexta|sabado|domingo", m.group(0))})
        if m.group(1) or len(dias) > 1:   # "segunda" sozinho e data, nao repeticao
            return "".join(map(str, dias)), m.start(), m.end()
    return None


def _falar_dias(dias: str) -> str:
    if dias == MENSAL:
        return "todo mês"
    if dias == "0123456":
        return "todo dia"
    if dias == "01234":
        return "de segunda a sexta"
    if dias == "56":
        return "nos fins de semana"
    nomes = [_NOMES[int(d)] for d in dias]
    todo = "todo " if dias[0] in "56" else "toda "   # o sabado, o domingo
    return todo + (nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1])


MENSAL = "M"   # em `dias`: todo mes, no mesmo dia (a pagina da v6 oferece "todo mês")


def _mes_seguinte(dt: datetime, dia: int) -> datetime:
    import calendar
    ano, mes = (dt.year + 1, 1) if dt.month == 12 else (dt.year, dt.month + 1)
    return dt.replace(year=ano, month=mes, day=min(dia, calendar.monthrange(ano, mes)[1]))


def _proxima(quando: float, dias: str, depois_de: float) -> float:
    """Mesmo horario, no proximo dia da lista que seja depois de `depois_de`."""
    dt = datetime.fromtimestamp(quando)
    if dias == MENSAL:
        dia = dt.day
        for _ in range(1200):
            if dt.timestamp() > depois_de:
                return dt.timestamp()
            dt = _mes_seguinte(dt, dia)
        return dt.timestamp()
    for _ in range(400):
        if dt.timestamp() > depois_de and str(dt.weekday()) in dias:
            return dt.timestamp()
        dt += timedelta(days=1)
    return dt.timestamp()


# O que chama um lembrete. _CHAMA_JUNTO so vale com hora: "me chama de Luiz" nao e lembrete.
_CHAMA_SO = (r"(?:me )?(?:lembr(?:a|e|ar)|avis(?:a|e|ar))(?:-me)?\b|nao (?:me )?deix[ae]r? (?:eu )?esquecer\b|nao (?:me )?deix[ae]r? que eu esqueca\b|"
             r"\b(?:lembrete|timer|alarme|cronometro|temporizador)\b")
_CHAMA_JUNTO = r"\bme (?:acord(?:a|e|ar)|cham(?:a|e|ar)|despert(?:a|e|ar)|cutuca|da um (?:toque|alo|grito))\b"
_CHAMA = re.compile(rf"(?:\b(?:cri[ae]r?|coloca|poe|bota|faz|marca|programa|liga|agenda)\s+)?(?:(?:um|o|uma)\s+)?(?:{_CHAMA_SO}|{_CHAMA_JUNTO})")


_ANTES = re.compile(rf"\b(?:(?P<meia>meia hora)|{_N}\s*(?P<un>horas?|h|minut(?:o|inho)s?|min|dias?))\s+antes\b")
_TODO_MES = re.compile(r"\b(?:todo (?:santo )?dia (?P<a>\d{1,2})(?!\s*(?:h|:|horas?|min))(?: d[eo] (?:todo|cada) mes)?|todo mes,?(?: no)? dia (?P<b>\d{1,2}))\b")


def _aparar(x: str) -> str:
    x = re.sub(r"\s+", " ", re.sub(r"\b(?:amanha|hoje)\b", " ", x)).strip(" ,.")
    x = re.sub(r"^(?:que )?(?:eu )?(?:tenho|vou ter|vai ter|tem)\s+(?:(?:que|de|um|uma)\s+)?(?=\w)", "", x)   # "lembrar de tenho prova"
    x = re.sub(r"^(?:(?:de|que|para|pra|pro|do|da|sobre)(?:\s+eu)?(?:\s+|$))+", "", x)     # "para amanha" sobrava "para"
    return re.sub(r"\s+(?:de|que|para|pra|do|da|sobre|e)$", "", x).strip(" ,.")


def _texto(t: str, ini: int, fim: int) -> str:
    """O assunto: o que vem depois do chamado; se nada vem, o que veio antes
    ("reuniao com o Joao as 15h, me avisa")."""
    resto = t[:ini] + " " + t[fim:]
    m = _CHAMA.search(resto)
    if not m:
        return _aparar(resto)
    depois = _aparar(re.sub(r"^\s*(?:(?:um|o)\s+)?(?:lembrete|timer|alarme)\b", " ", resto[m.end():]))
    antes = re.sub(r"^(?:daqui a pouco|tipo)$", "", _aparar(resto[:m.start()]))
    return re.sub(r"\s+daqui a pouco$|^quando (?:der|forem?|for)$", "", depois) or antes


# ── Entender ──────────────────────────────────────────────────────────────────

def _no_dia(dia: datetime, semana: bool, hora: datetime, agora: datetime) -> datetime | None:
    """Junta o dia dito com a hora dita. None = esse horario ja passou."""
    alvo = dia.replace(hour=hora.hour, minute=hora.minute)
    if alvo <= agora and semana:
        alvo += timedelta(days=7)
    return alvo if alvo > agora else None


def quando_de(t: str, agora: datetime | None = None, data: str = "") -> float | None:
    """So o horario/duracao de uma resposta a "quando?". Sem "em/daqui a", um
    numero de horas e horario: "18 horas" = as 18h, nao daqui a 18 horas."""
    agora = agora or datetime.now()
    t = t.strip()
    achado = _data(t, agora)                      # "sexta as 9h", "dia 5 as 10h"
    if not achado and data and not re.search(r"\b(?:amanha|hoje|daqui|em \d)", t):
        achado = (datetime.fromisoformat(data), False, 0, 0)       # o dia ja tinha sido dito no pedido
    if achado:
        dia, semana, a, b = achado
        resto = re.sub(r"\s+", " ", t[:a] + " " + t[b:]).strip(" ,.")
        h = _horario(" " + resto if re.match(r"(as|a|ao)\b", resto) else " as " + resto, agora, literal=True)
        alvo = _no_dia(dia, semana, h[0], agora) if h else None
        return alvo.timestamp() if alvo else None
    so_minutos = re.search(r"\b(minutos?|min|segundos?|seg)\b", t) and not re.search(r"\b(horas?|h)\b", t)
    if re.match(r"(em|daqui|dentro|por)\b", t) or re.match(r"(meia hora|uma hora e meia)$", t) or so_minutos:
        d = _duracao(" " + t if t.startswith(("em", "daqui", "dentro", "por")) else " em " + t)
        return (agora + timedelta(seconds=d[0])).timestamp() if d else None
    h = _horario(" " + t if re.match(r"(as|a|ao|amanha)\b", t) else " as " + t, agora)
    if h:
        return h[0].timestamp()
    d = _duracao(" em " + t)
    return (agora + timedelta(seconds=d[0])).timestamp() if d else None


def _com_acento(texto: str, t: str, original: str | None) -> str:
    """As palavras do lembrete como estao na frase ORIGINAL (com acento): "comprar pao"
    falado pela voz saia "comprar pau". `original` e `t` tem as mesmas posicoes; a hora
    pode estar no meio ("ligar amanha as 10 pro dentista"), entao vale palavra por palavra."""
    if not original or len(original) != len(t) or not texto:
        return texto
    onde, quer = list(re.finditer(r"\S+", t)), texto.split()
    melhor: list[int] = []
    for i, p in enumerate(onde):
        if p.group().strip(",.") != quer[0].strip(",."):
            continue
        achei, j = [i], i + 1
        for q in quer[1:]:
            while j < len(onde) and onde[j].group().strip(",.") != q.strip(",."):
                j += 1
            if j == len(onde):
                break
            achei.append(j)
            j += 1
        if len(achei) == len(quer) and (not melhor or achei[-1] - achei[0] < melhor[-1] - melhor[0]):
            melhor = achei
    return " ".join(original[onde[i].start():onde[i].end()] for i in melhor).strip(" ,.") if melhor else texto


# "minha mae me lembra muito a minha vo", "isso me lembra...": alguem lembra, ninguem pede
_DE_PASSAGEM = re.compile(r"^(?!nao\b)(?:(?:isso|isto|ela|ele|voce|esse|essa|este|esta|aquel[ae]|[oa]s?|meu|minha|um|uma|seu|sua)\b.*?)\bme lembr(?:a|am|ou|ava)\b(?! de \w+[aei]r\b)")


def entender(t: str, agora: datetime | None = None, original: str | None = None) -> dict | None:
    """t normalizado (minusculo, sem acento); original: a mesma frase com acento."""
    agora = agora or datetime.now()
    r = resposta_ao_disparo(t) or pergunta_do_historico(t)
    if r:
        return r
    if re.search(r"\b(?:quais|quantos|que|lista|listar|mostra|tenho|tem algum|tem|fala|diz|ver)\b(?: \w+){0,4} (?:lembretes|timers|alarmes)\b|"
                 r"\b(?:quais|quantos|lista|listar|mostra|tenho|tem algum)\b.*\b(?:lembretes?|timers?|alarmes?)\b|"
                 r"\bo que (?:foi que )?eu (?:te )?pedi (?:pra|para) (?:voce |vc )?me lembrar\b", t) and not re.search(
                 r"\b(?:cancel|apag|remov|tir|deslig|desmarc)\w*\b", t):
        return {"intent": "lembrete_listar"}
    pr = pergunta_da_rotina(t)
    if pr:
        return pr
    m = re.search(r"\bnao precisa (?:mais )?(?:me )?(?:lembrar|avisar)(?: mais)?(?: (?:de|do|da|sobre) (.+))?$", t)
    if m:
        return {"intent": "lembrete_cancelar", "sobre": (m.group(1) or "").strip() or None, "todos": False}
    m = re.search(r"\b(?:cancela|cancelar|apaga|apagar|remove|tira|tirar|desliga|desmarca|desmarcar)\s+(?:o |os |a |as |todos os |todos )?"
                  r"(?:lembretes?|timers?|alarmes?|cronometros?)(?:\s+(?:de|do|da|para|pra)\s+(.+))?", t)
    if m:
        tudo = bool(re.search(r"\btodos\b", t))
        return {"intent": "lembrete_cancelar", "sobre": None if tudo else (m.group(1) or "").strip() or None,
                "todos": tudo}
    junto = re.search(_CHAMA_JUNTO, t)
    if re.search(r"\bde (?:\w+ em \w+ horas?|hora em hora|\w+ em \w+ minutos?)\b|\ba cada \w+ (?:horas?|minutos?)\b", t):
        return None                              # nao ha repeticao por hora: marcar uma vez so enganaria
    if re.match(r"avis[ae] (?:pr)?(?:o|a|os|as|ao) \w+ (?:que|de|do|da)\b", t) or re.fullmatch(r"lembra(?: de)? (?:mim|nos)", t):
        return None                              # recado para outra pessoa; "lembra de mim?"
    if not junto and not re.search(r"\b(lembra|lembre|lembrar|lembrete|timer|alarme|cronometro|temporizador|me avisa|me avise|avisa)\b|"
                                   r"\bnao (?:me )?deix[ae]r? (?:eu |que eu )?esque", t):
        return None
    # "lembra que meu time e o Cruzeiro": e para guardar, nao para avisar
    if re.match(r"(?:se )?lembr[ae](?:-se)?\s+(?:de |disso )?(?:que\b|:)", t) and not _horario_dito(t) and not _duracao(t):
        return None
    # pergunta sobre o assunto ("o que e um lembrete?") nao e pedido
    if re.match(r"^\s*(o que|como|qual|quais|por que|porque|pra que|para que)\b", t):
        return None
    antes = _ANTES.search(t)                      # "prova as 19h, me lembra uma hora antes"
    if antes:
        t = t[:antes.start()] + " " * (antes.end() - antes.start()) + t[antes.end():]
    mes = _TODO_MES.search(t)
    if mes:                                      # "todo dia 5" e todo mes, nao todo dia
        d5 = f"dia {mes['a'] or mes['b']}"
        t = t[:mes.start()] + d5.ljust(mes.end() - mes.start()) + t[mes.end():]
    rep = None if mes else _repeticao(t)
    dias = ""
    if rep:
        # tira a repeticao da frase sem mudar as posicoes (_com_acento)
        dias, r0, r1 = rep
        t = t[:r0] + " " * (r1 - r0) + t[r1:]
    d = None if dias else _duracao(t)
    data = None if dias or d else _data(t, agora)
    if data:
        dia, semana, d0, d1 = data
        if not re.search(r"\b(?:de|da|do) $", t[:d0]):   # "da prova de sexta": o dia tambem e assunto
            t = t[:d0] + " " * (d1 - d0) + t[d1:]
    if d:
        seg, ini, fim = d
        quando = agora + timedelta(seconds=seg)
    else:
        h = _horario(t, agora, literal=bool(dias or data or junto and "acord" in junto.group()))
        if not h:
            # "me lembra de comprar pao": falta QUANDO -> pergunta e guarda o texto
            texto = _com_acento(_texto(t, 0, 0), t, original)
            if junto or _DE_PASSAGEM.match(t):
                return None
            return {"intent": "perguntar_quando", "texto": texto or "o lembrete que o senhor pediu",
                    "sem_texto": not texto, "amanha": bool(re.search(r"\bamanha\b", t)), "dias": dias,
                    **({"data": dia.strftime("%Y-%m-%d")} if data else {})}
        quando, ini, fim = h
        if data and not (quando := _no_dia(dia, semana, quando, agora)):      # "hoje, dia 31, as 9h" as 14h
            texto = _com_acento(_texto(t, ini, fim), t, original)
            return {"intent": "perguntar_quando", "texto": texto or "o lembrete que o senhor pediu",
                    "sem_texto": not texto, "amanha": False, "dias": ""}
    if antes:
        n = 0.5 if antes["meia"] else _valor(antes.group(2))
        quando -= timedelta(**{"days" if (antes["un"] or "h").startswith("d") else "minutes" if (antes["un"] or "h").startswith("m") else "hours": n})
        if quando <= agora:
            return None
    if mes:
        dias = MENSAL
    texto = _com_acento(_texto(t, ini, fim), t, original) or ("acordar" if junto and "acord" in junto.group() else "")
    eh_timer = bool(re.search(r"\b(timer|cronometro|temporizador)\b", t)) and not texto
    return {"intent": "lembrete_criar", "quando": quando.timestamp(),
            "texto": texto or ("o tempo acabou" if eh_timer else "o lembrete que o senhor pediu"),
            "timer": eh_timer, "dias": dias}


# ── Executar ──────────────────────────────────────────────────────────────────

def _hm(h: int, m: int) -> str:
    return f"{h}h{m:02d}" if m else f"{h}h"


def _hora(ts: float) -> str:
    dt = datetime.fromtimestamp(ts)
    return _hm(dt.hour, dt.minute)


def _falar_quando(ts: float, agora: float | None = None, dias: str = "") -> str:
    if dias == MENSAL:
        return f"todo dia {datetime.fromtimestamp(ts).day} às {_hora(ts)}"
    if dias:
        return f"{_falar_dias(dias)} às {_hora(ts)}"
    agora = agora or time.time()
    dt, hoje = datetime.fromtimestamp(ts), datetime.fromtimestamp(agora)
    falta = ts - agora
    hora = _hora(ts)
    if falta < 3600:
        mins = max(1, round(falta / 60))
        return f"em {mins} minuto{'s' if mins > 1 else ''}, às {hora}"
    if dt.date() == hoje.date():
        return f"hoje às {hora}"
    if dt.date() == (hoje + timedelta(days=1)).date():
        return f"amanhã às {hora}"
    if dt - hoje < timedelta(days=7):
        return f"{_NOMES[dt.weekday()]}, dia {dt.day}, às {hora}"
    return f"dia {dt.day} às {hora}" if dt.month == hoje.month and dt.year == hoje.year else f"dia {dt:%d/%m} às {hora}"


ultimo_id: int | None = None  # para o "desfazer"


def criar(texto: str, quando: float, timer: bool = False, dias: str = "") -> str:
    """dias: '0123456' etc. -> repete nesses dias da semana, no mesmo horario."""
    global ultimo_id
    dias = MENSAL if dias == MENSAL else "".join(sorted(set(d for d in (dias or "") if d in "0123456")))
    if dias:
        quando = _proxima(quando, dias, time.time())
    with _conn() as c:
        cur = c.execute("INSERT INTO lembretes (texto, quando, criado, dias) VALUES (?, ?, ?, ?)",
                        (texto, quando, time.time(), dias))
        ultimo_id = cur.lastrowid
    if timer:
        return f"Timer marcado: aviso {_falar_quando(quando)}, senhor."
    if texto == "o lembrete que o senhor pediu":   # pediu sem dizer de que
        return f"Certo. Vou lembrar o senhor {_falar_quando(quando, dias=dias)}."
    return f"Certo. Vou lembrar o senhor de {texto} {_falar_quando(quando, dias=dias)}."


def desfazer_ultimo() -> str | None:
    """Cancela o ultimo lembrete criado (se ainda pendente)."""
    global ultimo_id
    if ultimo_id is None:
        return None
    with _conn() as c:
        r = c.execute("SELECT texto FROM lembretes WHERE id=? AND feito=0", (ultimo_id,)).fetchone()
        if not r:
            return None
        c.execute("UPDATE lembretes SET feito=2 WHERE id=?", (ultimo_id,))
    ultimo_id = None
    return f"Desfeito: cancelei o lembrete de {r[0]}."


def listar() -> str:
    with _conn() as c:
        rows = c.execute("SELECT texto, quando, dias FROM lembretes WHERE feito=0 ORDER BY quando").fetchall()
    if not rows:
        return "O senhor não tem lembretes marcados."
    partes = [(f"um sem descrição {_falar_quando(q, dias=d)}" if t == "o lembrete que o senhor pediu"
               else f"{t} {_falar_quando(q, dias=d)}") for t, q, d in rows[:5]]
    mais = f" E mais {len(rows) - 5}." if len(rows) > 5 else ""
    return f"O senhor tem {len(rows)} lembrete{'s' if len(rows) > 1 else ''}: " + "; ".join(partes) + "." + mais


def cancelar(sobre: str | None, todos: bool = False) -> str:
    with _conn() as c:
        rows = c.execute("SELECT id, texto, quando FROM lembretes WHERE feito=0 ORDER BY quando").fetchall()
        if not rows:
            return "Não há lembretes para cancelar, senhor."
        hoje_ = datetime.now().date()
        dia = {"amanha": hoje_ + timedelta(days=1), "hoje": hoje_}.get(normal(sobre or "").strip())
        if todos:
            alvo = rows
        elif dia:
            # "cancela o lembrete de amanha": pela data, nao pelo texto
            alvo = [r for r in rows if datetime.fromtimestamp(r[2]).date() == dia]
        elif sobre:
            alvo = [r for r in rows if normal(sobre) in normal(r[1])]
        else:
            alvo = rows[:1] if len(rows) == 1 else []
        if not alvo:
            if not sobre:
                return f"O senhor tem {len(rows)} lembretes. Qual deles devo cancelar?"
            return f"Não achei lembrete sobre {sobre}, senhor."
        c.executemany("UPDATE lembretes SET feito=2 WHERE id=?", [(r[0],) for r in alvo])
    if len(alvo) == 1:
        if alvo[0][1] == "o lembrete que o senhor pediu":
            return f"Cancelei o lembrete {_falar_quando(alvo[0][2])}."
        return f"Cancelei o lembrete de {alvo[0][1]}."
    return f"Cancelei {len(alvo)} lembretes."


def hoje() -> list[str]:
    """Textos dos lembretes de hoje (para a rotina de bom dia)."""
    fim = datetime.now().replace(hour=23, minute=59, second=59).timestamp()
    with _conn() as c:
        rows = c.execute("SELECT texto, quando FROM lembretes WHERE feito=0 AND quando<=? ORDER BY quando",
                         (fim,)).fetchall()
    return [f"{t} {_falar_quando(q)}" for t, q in rows]


_CRIAR = re.compile(r"\b(?:cri[ae]r?|mont[ae]r?|fa(?:z|ca|zer) uma|adiciona|muda|mudar|ajusta|planej|sugir|sugere|organiz|"
                    r"melhor|monta|lembra|lembre|lembrar|coloc|bot[ae]|marca|marque|anot)\w*")


def pergunta_da_rotina(t: str) -> dict | None:
    """'qual a minha rotina de segunda a sexta', 'o que eu tenho amanha',
    'minha agenda de terca' -> {'intent': 'lembrete_hoje', 'dias': ...}.
    Pedido de criar/mudar a rotina nao e pergunta (segue para o resto)."""
    t = t.strip()
    sobre_rotina = re.search(r"\b(?:minhas? (?:rotinas?|agendas?|programacao|compromissos)|meus compromissos|"
                             r"(?:rotina|agenda|programacao) (?:de|pra|para|da|do) (?:hoje|amanha|semana|essa semana))\b", t)
    o_que_tenho = re.search(r"\bo que (?:eu )?(?:tenho|vou fazer|eu faco|faco)\b(?: (?:pra|para|que|de) \w+)?"
                            r"(?: (?:hoje|amanha|essa semana|esta semana|na semana|(?:na |no |de |nas )?"
                            r"(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)\w*))", t)
    estudo = re.search(r"\bo que (?:eu )?(?:vou|tenho (?:que|de|pra|para)|preciso|devo) estudar\b|\bqual (?:e )?(?:o )?(?:meu )?estudo (?:de )?(?:hoje|amanha)\b", t)
    livre = re.search(r"\b(?:tenho|tem) (?:alguma coisa|algo|algum compromisso|compromisso|coisa)(?: marcad\w+| pendente)? ?(?:pra|para|de)?\s*(?:hoje|amanha|essa semana|segunda|terca|quarta|quinta|sexta|sabado|domingo)\b|"
                      r"\bo que (?:(?:ainda )?falta|sobrou) (?:pra |para )?(?:eu )?fazer(?: (?:hoje|amanha))$|\beu (?:to|tou|estou|vou estar|fico) livre\b|\b(?:to|tou|estou) livre (?:hoje|amanha)\b|"
                      r"\b(?:resumo|agenda|programacao) d[oe] (?:meu )?dia\b", t)
    if not (sobre_rotina or o_que_tenho or estudo or livre) or _CRIAR.search(t) and not livre:
        return None
    if re.search(r"\bamanha\b", t):
        return {"intent": "lembrete_hoje", "dia": "amanha"}
    rep = _repeticao(t)
    if rep or re.search(r"\bsemana\b", t):
        i = {"intent": "lembrete_hoje", "dia": "semana", "dias": rep[0] if rep else "0123456"}
        return i if re.search(r"\brotina", t) else {**i, "com_datas": True}
    m = re.search(r"\b(segunda|terca|quarta|quinta|sexta|sabado|domingo)", t)
    if m:
        return {"intent": "lembrete_hoje", "dia": str(_DIA[m.group(1)])}
    return {"intent": "lembrete_hoje"}


def _do_dia(dia: datetime, rows: list) -> list[tuple[datetime, str]]:
    ini = dia.replace(hour=0, minute=0, second=0, microsecond=0)
    fim = ini + timedelta(days=1)
    itens = []
    for t, q, d in rows:
        dt = datetime.fromtimestamp(q)
        if d == MENSAL:
            if dt.day == ini.day:
                itens.append((ini.replace(hour=dt.hour, minute=dt.minute), t))
        elif d:
            if str(ini.weekday()) in d:
                itens.append((ini.replace(hour=dt.hour, minute=dt.minute), t))
        elif ini <= dt < fim:
            itens.append((dt, t))
    return sorted(itens)


def _ativos() -> list:
    with _conn() as c:
        return c.execute("SELECT texto, quando, dias FROM lembretes WHERE feito IN (0, 1)").fetchall()


def rotina_do_dia(dia: datetime | None = None, agora: datetime | None = None) -> str:
    """Os lembretes de um dia (os que repetem nele e os de uma vez so), por hora."""
    agora = agora or datetime.now()
    dia = dia or agora
    delta = (dia.date() - agora.date()).days
    nome = "Hoje" if delta == 0 else "Amanhã" if delta == 1 else (
        f"{'No' if dia.weekday() >= 5 else 'Na'} {_NOMES[dia.weekday()]}")
    itens = _do_dia(dia, _ativos())
    if not itens:
        return (f"{nome} não há nada marcado, senhor. Para marcar, diga por exemplo: "
                "me lembra de estudar inglês todo dia às 15h.")
    partes = [f"{t} às {_hora(dt.timestamp())}{' (já passou)' if dt < agora else ''}" for dt, t in itens[:10]]
    return f"{nome} o senhor tem: " + "; ".join(partes) + "."


def rotina_de_hoje(agora: datetime | None = None) -> str:
    return rotina_do_dia(agora, agora)


def _datados(dias: str, agora: datetime) -> str:
    """Os de data marcada (que nao repetem) dos proximos 7 dias, por dia."""
    rows = [r for r in _ativos() if not r[2]]
    partes = []
    for n in range(7):
        dia = agora + timedelta(days=n)
        itens = [(dt, t) for dt, t in _do_dia(dia, rows) if dt >= agora]
        if str(dia.weekday()) in dias and itens:
            nome = "hoje" if n == 0 else "amanhã" if n == 1 else f"{_NOMES[dia.weekday()]}, dia {dia.day}"
            partes.append(f"{nome}: " + "; ".join(f"{t} às {_hora(dt.timestamp())}" for dt, t in itens))
    return "Com data marcada, " + ". ".join(partes) + "." if partes else ""


def rotina_da_semana(dias: str = "0123456", agora: datetime | None = None, com_datas: bool = False) -> str:
    """Os que repetem, agrupados pelos dias em que valem ('De segunda a sexta: ...')."""
    agora = agora or datetime.now()
    grupos: dict[str, list[tuple[int, int, str]]] = {}
    for t, q, d in _ativos():
        if d and set(d) & set(dias):
            dt = datetime.fromtimestamp(q)
            grupos.setdefault(d, []).append((dt.hour, dt.minute, t))
    datados = _datados(dias, agora)
    if not grupos and datados:
        return datados
    if not grupos:
        return ("O senhor ainda não tem rotina marcada nesses dias. Para marcar, diga por exemplo: "
                "me lembra da academia de segunda a sexta às 19h.")
    # um por dia, mesma hora e mesmo comeco ("estudar X: tema"): uma frase so
    #   "As 9h, estudar X: segunda, SQL; terca, APIs; ..."
    juntos: dict[tuple[int, int, str], list[tuple[str, str]]] = {}
    for d in [d for d in grupos if len(d) == 1]:
        for h, m, t in grupos[d]:
            if ": " in t:
                juntos.setdefault((h, m, t.split(": ", 1)[0]), []).append((d, t.split(": ", 1)[1]))
    juntos = {k: v for k, v in juntos.items() if len(v) > 1}
    frases = []
    for (h, m, cabeca), lista in sorted(juntos.items()):
        dias_ = "; ".join(f"{_NOMES[int(d)]}, {tema}" for d, tema in sorted(lista))
        frases.append(f"Às {_hm(h, m)}, {cabeca}: {dias_}.")
    for d in sorted(grupos, key=lambda d: (-len(d), d)):
        resto = [(h, m, t) for h, m, t in grupos[d]
                 if not (len(d) == 1 and ": " in t and (h, m, t.split(": ", 1)[0]) in juntos)]
        if resto:
            itens = "; ".join(f"{t} às {_hm(h, m)}" for h, m, t in sorted(resto))
            quando = _falar_dias(d)
            frases.append(f"{quando[0].upper()}{quando[1:]}: {itens}.")
    return " ".join(frases + ([datados] if datados and com_datas else []))


# ── Disparo ───────────────────────────────────────────────────────────────────

def _notificar(titulo: str, corpo: str) -> None:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return
    icone = Path(__file__).resolve().parents[2] / "deploy" / "linux" / "jarvis.svg"
    try:
        subprocess.Popen(["notify-send", "-u", "critical", "-i", str(icone), titulo, corpo],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


ATRASO_MAX_REPETE = 3600   # repete e passou disso (PC desligado): pula, nao avisa atrasado


def vencidos(agora: float | None = None) -> list[tuple[int, str, float]]:
    """Os que venceram. Os que repetem vao para o proximo dia da lista."""
    agora = agora or time.time()
    with _conn() as c:
        rows = c.execute("SELECT id, texto, quando, dias FROM lembretes WHERE feito=0 AND quando<=? ORDER BY quando",
                         (agora,)).fetchall()
        c.executemany("UPDATE lembretes SET feito=1 WHERE id=?", [(r[0],) for r in rows if not r[3]])
        c.executemany("UPDATE lembretes SET quando=? WHERE id=?",
                      [(_proxima(r[2], r[3], agora), r[0]) for r in rows if r[3]])
    return [(i, t, q) for i, t, q, d in rows if not d or agora - q <= ATRASO_MAX_REPETE]


def mensagem_de_disparo(texto: str, quando: float, agora: float | None = None) -> str:
    atraso = (agora or time.time()) - quando
    if texto == "o tempo acabou":
        return "Senhor, o tempo do timer acabou."
    if atraso > 300:
        return f"Senhor, lembrete atrasado (era {_falar_quando(quando, quando - 1).split('às ')[-1]}): {texto}."
    if "revis" in normal(texto):
        return f"Senhor, lembrete: {texto}. Quando quiser, diga: começar revisão."
    return f"Senhor, lembrete: {texto}."


# ── Resposta ao lembrete que acabou de tocar ─────────────────────────────────
# "feito" / "adia 15 minutos" / "hoje nao" ate meia hora depois do aviso.
JANELA_RESPOSTA_S = 1800
ADIAR_PADRAO_S = 600
_disparado: dict = {}

_FIM = r"(?:\s+(?:(?:friday|jarvis)|senhor|obrigado|valeu))*"
_FEITO = re.compile(r"(?:ja\s+)?(?:feito|fiz|ja fiz|fui|ja fui|terminei|conclui|concluido|pronto|to indo|estou indo|"
                    r"indo|ja estou indo|ja to indo|ok feito|feito ja|cumprido)" + _FIM)
_PULAR = re.compile(r"(?:hoje nao|hoje nao vai dar|nao vou(?: hoje)?|pula(?:r)?(?: hoje| essa| esse| esta)?|"
                    r"cancela(?:r)? (?:so )?(?:hoje|essa|esse))" + _FIM)
_ADIAR = re.compile(r"(?:adia|adiar|adie|soneca|me lembra (?:de novo|depois|mais tarde|daqui a pouco)|"
                    r"lembra (?:de novo|depois|mais tarde)|depois|mais tarde|daqui a pouco)\b(.*)")


def marcar_disparo(texto: str, agora: float | None = None) -> None:
    if texto != "o tempo acabou":
        _disparado.update(texto=texto, ts=agora or time.time())


def _ativo_disparo() -> dict | None:
    if _disparado and time.time() - _disparado["ts"] <= JANELA_RESPOSTA_S:
        return _disparado
    return None


def resposta_ao_disparo(t: str) -> dict | None:
    if not _ativo_disparo():
        return None
    t = re.sub(r"^(?:(?:ei|ok|oi)\s+)?(?:friday|jarvis)\b\W*", "", t.strip()).strip(" .!,")
    if _FEITO.fullmatch(t):
        return {"intent": "lembrete_feito"}
    if _PULAR.fullmatch(t):
        return {"intent": "lembrete_pulado"}
    m = _ADIAR.fullmatch(t)
    if m:
        resto = m.group(1)
        if re.search(r"\bamanha\b|\bas \d", resto):     # "depois de amanha as 16h me lembra de...": e outro lembrete
            return None
        n = re.search(rf"{_N}\s*(horas?|h|minutos?|min)\b", resto)
        if re.search(r"\bmeia hora\b", resto):
            seg = 1800
        elif n:
            seg = _valor(n.group(1)) * (3600 if n.group(2).startswith("h") else 60)
        elif re.fullmatch(r"\s*(?:por favor|ai|pra mim)?\s*", resto):
            seg = ADIAR_PADRAO_S
        else:
            return None        # "depois eu vejo isso": nao e adiar
        return {"intent": "lembrete_adiar", "segundos": int(seg)}
    return None


def _registrar(texto: str, estado: str, agora: float | None = None) -> None:
    with _conn() as c:
        c.execute("INSERT INTO historico (ts, texto, estado) VALUES (?, ?, ?)", (agora or time.time(), texto, estado))


def responder_disparo(intent: dict, agora: float | None = None) -> str:
    d = _ativo_disparo()
    if not d:
        return "Não há lembrete recente para responder, senhor."
    texto = d["texto"]
    agora = agora or time.time()
    if intent["intent"] == "lembrete_feito":
        _registrar(texto, "feito", agora)
        _disparado.clear()
        n = _contar_semana("feito", "estud", agora) if "estud" in normal(texto) else 0
        extra = f" É o {n}º estudo da semana." if n else ""
        return f"Registrado, senhor: {texto}, feito.{extra}"
    if intent["intent"] == "lembrete_pulado":
        _registrar(texto, "pulado", agora)
        _disparado.clear()
        return f"Tudo bem, senhor. Anotei que hoje ficou sem {texto}."
    seg = intent.get("segundos") or ADIAR_PADRAO_S
    _registrar(texto, "adiado", agora)
    _disparado.clear()
    criar(texto, agora + seg)
    minutos = round(seg / 60)
    return f"Adiado, senhor. Lembro de novo em {minutos} minuto{'s' if minutos != 1 else ''}: {texto}."


def _contar_semana(estado: str, contem: str, agora: float) -> int:
    with _conn() as c:
        rows = c.execute("SELECT texto FROM historico WHERE estado = ? AND ts >= ?", (estado, agora - 7 * 86400)).fetchall()
    return sum(1 for (t,) in rows if contem in normal(t))


_HISTORICO = re.compile(r"\b(?:o que (?:eu )?(?:estudei|fiz|cumpri)|quanto (?:eu )?estudei|quantas vezes (?:eu )?"
                        r"(?:fui|estudei|treinei|fiz)|como foi (?:minha|a minha) (?:semana|rotina)|"
                        r"meu (?:historico|desempenho|progresso))\b")


def pergunta_do_historico(t: str) -> dict | None:
    return {"intent": "lembrete_historico"} if _HISTORICO.search(t) else None


def historico_da_semana(agora: float | None = None) -> str:
    agora = agora or time.time()
    with _conn() as c:
        rows = c.execute("SELECT texto, estado FROM historico WHERE ts >= ? ORDER BY ts", (agora - 7 * 86400,)).fetchall()
    if not rows:
        return ("Ainda não há registro desta semana, senhor. Quando um lembrete tocar, responda "
                "\"feito\", \"adia 10 minutos\" ou \"hoje não\" que eu anoto.")
    feitos: dict[str, int] = {}
    pulados: list[str] = []
    estudos: list[str] = []
    for texto, estado in rows:
        if estado == "feito":
            feitos[texto] = feitos.get(texto, 0) + 1
            if "estud" in normal(texto) and ":" in texto:
                estudos.append(texto.split(":", 1)[1].strip())
        elif estado == "pulado":
            pulados.append(texto)
    partes = []
    if estudos:
        partes.append(f"Estudou {len(estudos)} vez{'es' if len(estudos) != 1 else ''}: " + "; ".join(estudos) + ".")
    outros = [f"{t} {n} vez{'es' if n != 1 else ''}" for t, n in feitos.items() if "estud" not in normal(t)]
    if outros:
        partes.append("Cumpriu: " + "; ".join(outros) + ".")
    if pulados:
        partes.append("Ficou sem: " + "; ".join(sorted(set(pulados))) + ".")
    return "Nos últimos 7 dias, senhor. " + " ".join(partes or ["Nada concluído ainda."])


async def laco(falar) -> None:
    """Confere a cada 5 s; `falar(msg)` manda a interface falar."""
    while True:
        try:
            for _id, texto, quando in vencidos():
                marcar_disparo(texto)
                msg = mensagem_de_disparo(texto, quando)
                log.info("[LEMBRETE] %s", msg)
                _notificar("Sexta-Feira — lembrete", msg)
                await falar(msg)
        except Exception as e:
            log.warning("[LEMBRETE] falha no disparo: %s", e)
        await asyncio.sleep(5)
