"""Informacao em tempo real para a Sexta-Feira: clima, cotacoes e noticias.

So servicos gratuitos, sem chave e sem conta:
  - clima:    Open-Meteo (geocoding + previsao)      https://open-meteo.com
  - cotacoes: AwesomeAPI (dolar, euro, bitcoin...)   https://docs.awesomeapi.com.br
  - noticias: RSS do g1                              https://g1.globo.com/rss/g1/

O modelo local nao tem internet e respondia "nao tenho informacao em tempo
real". Agora essas perguntas viram dados reais, formatados para a voz.
Cidade padrao do clima: JARVIS_CIDADE no .env.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta
import time
import xml.etree.ElementTree as ET

import httpx

log = logging.getLogger("jarvis.info")
_UA = {"User-Agent": "JARVIS/1.0 (assistente pessoal)"}
_cache: dict[str, tuple[float, object]] = {}


def _get(url: str, ttl: float, **params):
    """GET com cache curto (cotacao muda, mas nao a cada segundo)."""
    chave = url + repr(sorted(params.items()))
    hit = _cache.get(chave)
    if hit and hit[0] > time.time():
        return hit[1]
    r = httpx.get(url, params=params or None, headers=_UA, timeout=8, follow_redirects=True)
    r.raise_for_status()
    dado = r.json() if "json" in r.headers.get("content-type", "") else r.text
    _cache[chave] = (time.time() + ttl, dado)
    return dado


def _num(v: float, casas: int = 2) -> str:
    """5.4321 -> '5,43' ; 612345.6 -> '612.346'"""
    if v >= 1000:
        return f"{v:,.0f}".replace(",", ".")
    return f"{v:.{casas}f}".replace(".", ",")


# ── Clima ─────────────────────────────────────────────────────────────────────

_CODIGOS = {
    0: "céu limpo", 1: "predomínio de sol", 2: "parcialmente nublado", 3: "nublado",
    45: "neblina", 48: "neblina", 51: "garoa fraca", 53: "garoa", 55: "garoa forte",
    61: "chuva fraca", 63: "chuva", 65: "chuva forte", 66: "chuva congelante", 67: "chuva congelante",
    71: "neve fraca", 73: "neve", 75: "neve forte", 80: "pancadas de chuva fracas",
    81: "pancadas de chuva", 82: "pancadas de chuva fortes", 95: "trovoadas",
    96: "trovoadas com granizo", 99: "trovoadas com granizo",
}


def _local(cidade: str) -> dict | None:
    d = _get("https://geocoding-api.open-meteo.com/v1/search", 86400, name=cidade, count=1, language="pt")
    res = (d or {}).get("results") or []
    return res[0] if res else None


def clima(cidade: str | None = None, dia: int = 0) -> str:
    """dia: 0 = hoje (agora + maxima/minima), 1 = amanha, ate 6."""
    cidade = (cidade or os.getenv("JARVIS_CIDADE", "")).strip()
    if not cidade:
        return ("Não sei a sua cidade, senhor. Diga, por exemplo, 'clima em Campinas', "
                "ou configure JARVIS_CIDADE no .env.")
    loc = _local(cidade)
    if not loc:
        return f"Não encontrei a cidade {cidade}, senhor."
    d = _get("https://api.open-meteo.com/v1/forecast", 600,
             latitude=loc["latitude"], longitude=loc["longitude"], timezone="auto", forecast_days=7,
             current="temperature_2m,apparent_temperature,weather_code,precipitation",
             daily="temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code")
    nome = loc["name"]
    dd = d["daily"]
    tmax, tmin = round(dd["temperature_2m_max"][dia]), round(dd["temperature_2m_min"][dia])
    chuva = dd["precipitation_probability_max"][dia] or 0
    desc = _CODIGOS.get(dd["weather_code"][dia], "tempo variável")
    if dia == 0:
        c = d["current"]
        agora = _CODIGOS.get(c["weather_code"], "tempo variável")
        return (f"Em {nome}, agora faz {round(c['temperature_2m'])} graus, {agora}. "
                f"Hoje a máxima é {tmax} e a mínima {tmin}, com {chuva}% de chance de chuva.")
    quando = "Amanhã" if dia == 1 else _DIAS_SEMANA[(datetime.now() + timedelta(days=dia)).weekday()]
    return (f"{quando} em {nome}: {desc}, máxima de {tmax} e mínima de {tmin} graus, "
            f"com {chuva}% de chance de chuva.")


# ── Cotacoes ──────────────────────────────────────────────────────────────────

_MOEDAS = {
    "dolar": ("USD-BRL", "O dólar"), "euro": ("EUR-BRL", "O euro"), "libra": ("GBP-BRL", "A libra"),
    "bitcoin": ("BTC-BRL", "O bitcoin"), "ethereum": ("ETH-BRL", "O ethereum"),
    "peso argentino": ("ARS-BRL", "O peso argentino"), "iene": ("JPY-BRL", "O iene"),
}


def cotacao(moedas: list[str]) -> str:
    moedas = [m for m in moedas if m in _MOEDAS] or ["dolar"]
    pares = ",".join(_MOEDAS[m][0] for m in moedas)
    d = _get(f"https://economia.awesomeapi.com.br/json/last/{pares}", 60)
    partes = []
    for m in moedas:
        par, nome = _MOEDAS[m]
        q = d.get(par.replace("-", ""))
        if not q:
            continue
        valor, var = float(q["bid"]), float(q.get("pctChange") or 0)
        sentido = "subindo" if var > 0.05 else "caindo" if var < -0.05 else "estável"
        casas = 2 if valor >= 0.1 else 4
        partes.append(f"{nome} está em {_num(valor, casas)} reais, {sentido} "
                      f"{_num(abs(var), 1)}% hoje" if sentido != "estável" else
                      f"{nome} está em {_num(valor, casas)} reais, estável hoje")
    return (". ".join(partes) + ".") if partes else "Não consegui a cotação agora, senhor."


# ── Noticias ──────────────────────────────────────────────────────────────────

_FEEDS = {
    "": "https://g1.globo.com/rss/g1/",
    "tecnologia": "https://g1.globo.com/rss/g1/tecnologia/",
    "economia": "https://g1.globo.com/rss/g1/economia/",
    "esporte": "https://ge.globo.com/rss/ge/",
    "esportes": "https://ge.globo.com/rss/ge/",
    "politica": "https://g1.globo.com/rss/g1/politica/",
    "mundo": "https://g1.globo.com/rss/g1/mundo/",
    "ciencia": "https://g1.globo.com/rss/g1/ciencia-e-saude/",
    "saude": "https://g1.globo.com/rss/g1/ciencia-e-saude/",
}


def manchetes(tema: str = "", n: int = 3) -> tuple[str, list[dict]]:
    """(texto para falar, [{titulo, link}]) das ultimas manchetes."""
    url = _FEEDS.get(tema, _FEEDS[""])
    xml = _get(url, 600)
    itens = []
    for it in ET.fromstring(xml.encode() if isinstance(xml, str) else xml).iter("item"):
        titulo = (it.findtext("title") or "").strip()
        # chamada de video/transmissao nao e noticia ("AO VIVO: Assista ao GR2")
        if titulo and not re.match(r"(?i)\s*(ao vivo|assista|v[ií]deos?|podcast|ouça|ouca)\b", titulo):
            itens.append({"titulo": titulo, "link": (it.findtext("link") or "").strip()})
        if len(itens) >= n:
            break
    if not itens:
        return "Não consegui as notícias agora, senhor.", []
    sobre = f" de {tema}" if tema else ""
    ordem = ["Primeira", "Segunda", "Terceira", "Quarta", "Quinta"]
    falado = f"As principais notícias{sobre}. " + " ".join(
        f"{ordem[i]}: {x['titulo'].rstrip('.')}." for i, x in enumerate(itens))
    return falado, itens


# ── Entendimento ──────────────────────────────────────────────────────────────

_SEMANA = ("segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo")
_DIAS_SEMANA = ("Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo")


def entender(t: str) -> dict | None:
    """t ja normalizado (minusculo, sem acento). None se nao for pedido de info."""
    if re.fullmatch(r"(?:sera que )?(?:(?:ta|esta|vai (?:estar|ficar|fazer)) )(?:muito )?(?:quente|frio|calor|sol|abafado)(?: (?:la fora|na rua|hoje|agora|ai fora|amanha))+", t):
        return {"intent": "clima", "cidade": None, "dia": 1 if "amanha" in t else 0}
    if re.search(r"\b(clima|tempo|previsao|temperatura|vai chover|chovendo|chuva|frio|calor|graus)\b", t) \
            and not re.search(r"\b(quanto tempo|tempo de|em tempo|tempo real|ao mesmo tempo|perda de tempo)\b", t):
        dia = 1 if re.search(r"\bamanha\b", t) else 0
        m = re.search(r"\b(?:em|de|no|na|para|pra)\s+([a-z][a-z .'-]{2,40}?)\s*(?:hoje|amanha|agora)?$", t)
        cidade = None
        if m and m.group(1).strip() not in ("hoje", "amanha", "agora", "casa", "rua"):
            cidade = m.group(1).strip()
        d = re.search(r"\b(segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:[- ]feira)?\b", t)
        if d:                                    # "a previsao pra sabado": e o dia, nao a cidade
            dia = (_SEMANA.index(d.group(1)) - datetime.now().weekday()) % 7
        if cidade and (d and d.group(1) in cidade or re.match(r"(?:o |a )?(?:fim de semana|semana|noite|tarde|manha|dia)\b", cidade)):
            cidade = None
        return {"intent": "clima", "cidade": cidade, "dia": dia}
    moedas = [m for m in _MOEDAS if re.search(rf"\b{m}\b", t)]
    if moedas or re.search(r"\bcotac", t):
        return {"intent": "cotacao", "moedas": moedas}
    m = re.search(r"\b(noticias|noticia|manchetes|novidades|o que (?:esta|ta) (?:acontecendo|rolando)(?= (?:no|pelo) (?:mundo|brasil)| hoje|$)|novidade)\b"
                  r"(?:.*?\b(?:de|sobre|do|da|dos|das)\s+(?:(?:o|a|os|as)\s+)?(\w+))?", t)
    if m:
        tema = (m.group(2) or "").strip()
        if tema in ("hoje", "agora", "hj", "ontem", "dia", "semana", "brasil", "mundo"):
            tema = ""
        if tema and tema not in _FEEDS:
            # assunto especifico ("noticias sobre carros eletricos"): o feed
            # geral responderia outra coisa; segue para a pesquisa na internet
            return None
        return {"intent": "noticias", "tema": tema}
    return None
