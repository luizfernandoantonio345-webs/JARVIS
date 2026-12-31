"""Calendario por URL iCal secreta (JARVIS_ICAL_URL), so leitura.

O calendario e baixado em segundo plano e aberto em ocorrencias: a pergunta
"o que eu tenho amanha?" so consulta a lista, sem esperar a rede. A URL da
acesso ao calendario inteiro: nunca vai para log nem resposta.
"""
from __future__ import annotations

import calendar
import logging
import os
import re
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Iterator

from services.ferramentas import sem_ordens

from .correio import limpo

log = logging.getLogger("jarvis.agenda")

INTERVALO_S = 900
MAX_BYTES = 8_000_000
DIAS_A_FRENTE = 62
MAX_PASSOS = 20_000
_SIGLA = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _fuso(nome: str = "America/Sao_Paulo") -> tzinfo:
    from zoneinfo import ZoneInfo
    for n in (nome, "America/Sao_Paulo"):
        try:
            return ZoneInfo(n)
        except Exception:                        # Windows sem tzdata, ou "E. South America Standard Time"
            continue
    return timezone(timedelta(hours=-3))


@dataclass(frozen=True)
class Item:
    dia: date
    hora: datetime | None                        # None = dia inteiro
    titulo: str
    local: str = ""


# ── Ler o formato ────────────────────────────────────────────────────────────

def _eventos(texto: str) -> Iterator[dict]:
    """Cada VEVENT como {PROP: [(parametros, valor)]}, sem o que esta em VALARM."""
    linhas = re.sub(r"\r?\n[ \t]", "", texto).splitlines()
    ev: dict | None = None
    dentro = 0
    for li in linhas:
        cab, sep, valor = li.partition(":")
        while sep and cab.count('"') % 2:        # ":" dentro de parametro entre aspas
            mais, sep, valor = valor.partition(":")
            cab += ":" + mais
        nome, *params = cab.upper().split(";")
        if nome == "BEGIN":
            if ev is not None:
                dentro += 1
            elif valor.strip().upper() == "VEVENT":
                ev, dentro = {}, 0
        elif nome == "END" and ev is not None:
            if dentro:
                dentro -= 1
            else:
                yield ev
                ev = None
        elif ev is not None and not dentro and sep:
            # o TZID tem maiuscula e minuscula: vem do original
            orig = dict(p.partition("=")[::2] for p in cab.split(";")[1:])
            ev.setdefault(nome, []).append(({k.upper(): v.strip('"') for k, v in orig.items()}, valor))


def _momento(params: dict, valor: str) -> datetime | date:
    v = valor.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", v):
        return datetime.strptime(v[:8], "%Y%m%d").date()
    dt = datetime.strptime(v.rstrip("Z")[:15], "%Y%m%dT%H%M%S")
    return dt.replace(tzinfo=timezone.utc if v.endswith("Z") else _fuso(params.get("TZID", "America/Sao_Paulo")))


def _texto(ev: dict, campo: str) -> str:
    v = ev.get(campo, [({}, "")])[0][1]
    v = re.sub(r"\\([nN,;\\])", lambda m: " " if m.group(1) in "nN" else m.group(1), v)
    return sem_ordens(limpo(v))[:150]


def _duracao(valor: str) -> timedelta:
    m = re.fullmatch(r"\+?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", valor.strip())
    if not m:
        return timedelta(0)
    s, d, h, mi, se = (int(x or 0) for x in m.groups())
    return timedelta(weeks=s, days=d, hours=h, minutes=mi, seconds=se)


# ── Repeticao ────────────────────────────────────────────────────────────────

def _dias_do_mes(ano: int, mes: int, regra: dict, padrao: int) -> list[date]:
    ultimo = calendar.monthrange(ano, mes)[1]
    todos = [date(ano, mes, d) for d in range(1, ultimo + 1)]
    if regra.get("BYMONTHDAY"):
        ns = {int(x) for x in regra["BYMONTHDAY"].split(",")}
        return [d for d in todos if d.day in ns or d.day - ultimo - 1 in ns]
    if regra.get("BYDAY"):
        saida = []
        for x in regra["BYDAY"].split(","):
            m = re.fullmatch(r"([+-]?\d+)?([A-Z]{2})", x.strip())
            if not m or m.group(2) not in _SIGLA:
                continue
            iguais = [d for d in todos if d.weekday() == _SIGLA[m.group(2)]]
            n = int(m.group(1) or 0)
            saida += iguais if not n else iguais[n - 1:n] if n > 0 else iguais[n:][:1] if -n <= len(iguais) else []
        saida = sorted(set(saida))
        if regra.get("BYSETPOS"):
            pos = [int(x) for x in regra["BYSETPOS"].split(",")]
            saida = sorted({saida[p - 1 if p > 0 else p] for p in pos if p and abs(p) <= len(saida)})
        return saida
    return [todos[padrao - 1]] if padrao <= ultimo else []      # dia 31 em mes de 30: pula, como manda o padrao


def _datas(inicio: date, regra: dict, de: date, ate: date) -> Iterator[date]:
    """Datas em que o evento cai, a partir do inicio. Sem COUNT, pula direto para a janela."""
    freq, passo = regra.get("FREQ", ""), max(1, int(regra.get("INTERVAL") or 1))
    pular = "COUNT" not in regra and de > inicio
    if freq == "DAILY":
        base, tamanho = inicio, 1
    elif freq == "WEEKLY":
        base, tamanho = inicio - timedelta(days=inicio.weekday()), 7
    else:
        base, tamanho = inicio, 0
    semana = sorted({_SIGLA[x.strip()[-2:]] for x in regra.get("BYDAY", "").split(",") if x.strip()[-2:] in _SIGLA})
    k = max(0, (de - base).days // (tamanho * passo) - 1) if pular and tamanho else 0
    if pular and not tamanho:
        meses = (de.year - inicio.year) * 12 + de.month - inicio.month
        k = max(0, meses // (passo * (12 if freq == "YEARLY" else 1)) - 1)
    for n in range(k, k + MAX_PASSOS):
        if freq == "DAILY":
            d = base + timedelta(days=n * passo)
            lista = [d] if not semana or d.weekday() in semana else []
            comeco = d
        elif freq == "WEEKLY":
            comeco = base + timedelta(days=7 * n * passo)
            lista = [comeco + timedelta(days=x) for x in (semana or [inicio.weekday()])]
        elif freq in ("MONTHLY", "YEARLY"):
            m = inicio.year * 12 + inicio.month - 1 + n * passo * (12 if freq == "YEARLY" else 1)
            comeco = date(m // 12, m % 12 + 1, 1)
            lista = _dias_do_mes(comeco.year, comeco.month, regra, inicio.day)
        else:
            yield inicio
            return
        if comeco > ate:
            return
        yield from (d for d in lista if d >= inicio)


def _ocorrencias(ev: dict, de: date, ate: date) -> Iterator[datetime | date]:
    inicio = _momento(*ev["DTSTART"][0])
    if "RRULE" not in ev:
        yield inicio
        return
    regra = dict(p.partition("=")[::2] for p in ev["RRULE"][0][1].strip().upper().split(";"))
    dia0 = inicio.date() if isinstance(inicio, datetime) else inicio
    limite = _momento({}, regra["UNTIL"]) if regra.get("UNTIL") else None
    maximo = int(regra["COUNT"]) if regra.get("COUNT") else None
    for n, d in enumerate(_datas(dia0, regra, de - timedelta(days=1), ate + timedelta(days=1))):
        if maximo is not None and n >= maximo:
            return
        o = datetime.combine(d, inicio.timetz()) if isinstance(inicio, datetime) else d
        if limite is not None:
            passou = o > limite if isinstance(o, datetime) and isinstance(limite, datetime) else d > (
                limite.date() if isinstance(limite, datetime) else limite)
            if passou:
                return
        yield o


def _chave(m: datetime | date) -> str:
    return m.astimezone(timezone.utc).isoformat() if isinstance(m, datetime) else m.isoformat()


def abrir(texto: str, de: date, ate: date) -> list[Item]:
    """Todas as ocorrencias entre os dois dias, no horario de Sao Paulo."""
    evs = [e for e in _eventos(texto) if "DTSTART" in e]
    uid = lambda e: e.get("UID", [({}, "")])[0][1]
    trocadas = {(uid(e), _chave(_momento(*e["RECURRENCE-ID"][0]))) for e in evs if "RECURRENCE-ID" in e}
    casa = _fuso()
    itens: set[Item] = set()
    for e in evs:
        if e.get("STATUS", [({}, "")])[0][1].strip().upper() == "CANCELLED":
            continue
        try:
            fora = {_chave(_momento(p, x)) for p, v in e.get("EXDATE", []) for x in v.split(",") if x.strip()}
            if "RECURRENCE-ID" not in e:
                fora |= {k for u, k in trocadas if u == uid(e)}
            ini = _momento(*e["DTSTART"][0])
            dura = timedelta(0)
            if "DTEND" in e:
                fim = _momento(*e["DTEND"][0])
                dura = fim - ini if isinstance(fim, datetime) == isinstance(ini, datetime) else timedelta(0)
            elif "DURATION" in e:
                dura = _duracao(e["DURATION"][0][1])
            titulo, local = _texto(e, "SUMMARY") or "compromisso sem título", _texto(e, "LOCATION")
            antes = de - timedelta(days=min(dura.days, 60))        # viagem que comecou antes da janela
            for o in _ocorrencias(e, antes, ate):
                if _chave(o) in fora:
                    continue
                if isinstance(o, datetime):
                    h = o.astimezone(casa).replace(tzinfo=None)
                    if de <= h.date() <= ate:
                        itens.add(Item(h.date(), h, titulo, local))
                    continue
                for n in range(max(1, min(dura.days, 366))):
                    d = o + timedelta(days=n)
                    if de <= d <= ate:
                        itens.add(Item(d, None, titulo, local))
        except (ValueError, KeyError, OverflowError, TypeError) as erro:
            log.info("[AGENDA] evento ignorado: %s", type(erro).__name__)
    return sorted(itens, key=lambda i: (i.dia, i.hora or datetime.min, i.titulo))


# ── Baixar ───────────────────────────────────────────────────────────────────

_trava = threading.Lock()
_estado: dict = {"itens": [], "lido": 0.0, "tentou": 0.0, "falha": ""}


def url() -> str:
    return re.sub(r"^webcals?://", "https://", os.getenv("JARVIS_ICAL_URL", "").strip())


def ligada() -> bool:
    return bool(url())


class _SoHttps(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise ValueError("redirecionou para fora do https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _baixar(endereco: str) -> str:
    if not endereco.lower().startswith("https://"):
        raise ValueError("a URL precisa ser https")
    with urllib.request.build_opener(_SoHttps).open(endereco, timeout=15) as r:
        dados = r.read(MAX_BYTES + 1)
    if len(dados) > MAX_BYTES:
        raise ValueError("calendário grande demais")
    texto = dados.decode("utf-8-sig", "replace")
    if "BEGIN:VCALENDAR" not in texto[:2000]:
        raise ValueError("a resposta não é um calendário")
    return texto


def atualizar() -> bool:
    """Baixa e abre o calendario. False = nao deu (o que ja tinha continua valendo)."""
    if not _trava.acquire(blocking=False):
        with _trava:                             # outra thread esta baixando: espera a dela
            return not _estado["falha"]
    try:
        _estado["tentou"] = time.time()
        hoje = date.today()
        try:
            itens = abrir(_baixar(url()), hoje - timedelta(days=1), hoje + timedelta(days=DIAS_A_FRENTE))
        except Exception as e:                   # so o tipo: a mensagem pode trazer a URL secreta
            _estado["falha"] = type(e).__name__
            log.warning("[AGENDA] nao li o calendario: %s", type(e).__name__)
            return False
        _estado.update(itens=itens, lido=time.time(), falha="")
        return True
    finally:
        _trava.release()


def em_dia() -> bool:
    return time.time() - _estado["lido"] < INTERVALO_S


def renovar_depois() -> None:
    """Se esta velho, atualiza em segundo plano (no maximo uma tentativa por minuto)."""
    if not em_dia() and time.time() - _estado["tentou"] > 60:
        _estado["tentou"] = time.time()
        threading.Thread(target=atualizar, name="agenda-ical", daemon=True).start()


def itens_de(de: date, ate: date) -> list[Item]:
    return [i for i in _estado["itens"] if de <= i.dia <= ate]


def ressalva() -> str:
    """O que falta saber para nao dar a agenda como completa."""
    if not _estado["lido"]:
        return ("Não consegui ler o calendário, só os lembretes." if _estado["falha"] else
                "Ainda estou lendo o calendário; pergunte de novo em instantes.")
    if _estado["falha"] and not em_dia():
        return f"O calendário não respondeu agora; usei a leitura das {datetime.fromtimestamp(_estado['lido']):%Hh%M de %d/%m}."
    return ""
