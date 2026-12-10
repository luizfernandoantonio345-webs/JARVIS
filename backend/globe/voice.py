"""
Comandos de voz do globo. Abrem a pagina com a camada pedida e respondem com
um resumo falado. Sem a palavra "alerta" (o app.js da v5 a captura antes).
"""
from __future__ import annotations

import asyncio
import re
from typing import Any

from features.commands import Resposta, comando, original

from . import cache, layers, sources

_MOSTRA = (r"(?:(?:me )?mostr(?:a|ar|e)|exib(?:e|ir)|abr(?:e|ir)|liga(?:r)?) (?:a |o |as |os )?"
           r"(?:camada (?:de |dos |das )?)?")
_NUM = r"(\d+(?:[.,]\d+)?)"


def _run(coro, timeout: float = 7.0) -> Any:
    """Roda no loop do servidor (o cache vive la); em teste, num loop proprio."""
    from features.hub import hub
    loop = getattr(hub, "_loop", None)
    if loop is not None and loop.is_running():
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)
    return asyncio.run(coro)


def _ui(layer: str, params: dict | None = None, focus: dict | None = None) -> dict:
    return {"type": "navigate", "page": "globe", "layers": {layer: params or {}}, "focus": focus}


def _status_fala(res: dict) -> str | None:
    if res["status"] == "needs_key":
        return f"A camada {res['nome'].lower()} precisa de uma chave: {res['message']}."
    if res["status"] == "loading":
        return f"Abrindo o globo; os dados de {res['fonte']} ainda estão chegando."
    if res["status"] == "unavailable":
        return f"{res['fonte']} está indisponível agora, senhor."
    return None


def _num(txt: str) -> float:
    return float(txt.replace(",", "."))


@comando("globo_terremotos", "globe",
         [_MOSTRA + r"(?:terremotos|sismos|tremores)(?: (?:acima|maiores|mais fortes) de (?:magnitude )?" + _NUM + r")?"
          r"(?: (?:da|na|nesta) (ultima )?semana)?"],
         ["mostra terremotos acima de 5", "mostrar terremotos da semana"])
def _terremotos(m: re.Match, frase: str) -> Resposta:
    params = {"min_mag": str(_num(m.group(1))) if m.group(1) else "2.5",
              "period": "week" if "semana" in frase else "day"}
    res = _run(layers.load("earthquakes", params))
    ui = _ui("earthquakes", params)
    falha = _status_fala(res)
    if falha:
        return Resposta(falha, ui)
    quando = "na última semana" if params["period"] == "week" else "nas últimas 24 horas"
    mag = float(params["min_mag"])
    if not res["items"]:
        return Resposta(f"Nenhum terremoto de magnitude {mag:g} ou mais {quando}.", ui)
    top = res["items"][0]
    ui["focus"] = {"lat": top["lat"], "lon": top["lon"]}
    n = res["count"]
    return Resposta(f"{n} terremoto{'s' if n > 1 else ''} de magnitude {mag:g} ou mais {quando}. "
                    f"O maior foi de {str(round(top['value'], 1)).replace('.', ',')}, "
                    f"{top['info']['local'] or 'local não informado'}.", ui)


_SIMPLES = {
    "fires": (r"(?:incendios|queimadas|focos de incendio|fogo)", "focos de incêndio agregados", "mostrar queimadas"),
    "disasters": (r"(?:desastres|catastrofes|desastres naturais)", "eventos de desastre ativos", "mostrar desastres"),
    "flights": (r"(?:voos|avioes|trafego aereo)", "aviões no ar agora", "mostrar os voos"),
    "satellites": (r"(?:satelites|estacao espacial|iss)", "satélites", "mostrar satélites"),
    "weather": (r"(?:clima|tempo) (?:no|do|pelo) (?:mundo|globo)", "capitais com o tempo agora",
                "mostrar o clima no mundo"),
    "radio": (r"(?:radios|estacoes de radio)(?: do mundo)?", "rádios no mapa", "mostrar rádios do mundo"),
}


def _simples(layer: str, descricao: str):
    def handler(m: re.Match, frase: str) -> Resposta:
        res = _run(layers.load(layer))
        falha = _status_fala(res)
        if falha:
            return Resposta(falha, _ui(layer))
        return Resposta(f"Mostrando {res['count']} {descricao}.", _ui(layer))
    return handler


for _layer, (_pad, _desc, _exemplo) in _SIMPLES.items():
    comando(f"globo_{_layer}", "globe", [_MOSTRA + _pad + r"(?: no globo)?"], [_exemplo])(_simples(_layer, _desc))


@comando("globo_abrir", "globe", [r"(?:abr(?:e|ir)|mostr(?:a|ar)) o globo"], ["abrir o globo"])
def _abrir(m: re.Match, frase: str) -> Resposta:
    return Resposta("Abrindo o globo.", {"type": "navigate", "page": "globe"})


@comando("globo_lugar", "globe",
         [r"(?:me )?mostr(?:a|ar|e) no globo (.+)", r"(?:voa|voar|vai|ir) (?:para|pra|ate) (.+) no globo",
          r"onde fica (.+) no (?:globo|mapa)"],
         ["mostrar no globo Lisboa", "onde fica Petra no globo"])
def _lugar(m: re.Match, frase: str) -> Resposta:
    alvo = original(m, 1).strip()
    try:
        items, _ts, _st = _run(cache.swr(f"geo?{alvo.lower()}", 86400, lambda t: sources.geocode(t, alvo)))
    except Exception:
        return Resposta("A busca de lugares está indisponível agora, senhor.")
    if not items:
        return Resposta(f"Não encontrei {alvo}, senhor.")
    top = items[0]
    nome = top["label"].split(",")[0]
    foco = {"lat": top["lat"], "lon": top["lon"], "label": nome}
    return Resposta(f"{nome}: {top['label']}.", {"type": "navigate", "page": "globe", "focus": foco})


@comando("globo_cep", "globe", [r"(?:mostr(?:a|ar) (?:no globo )?)?(?:o )?cep (\d{5}-?\d{3})"],
         ["mostrar cep 01001-000"])
def _cep(m: re.Match, frase: str) -> Resposta:
    try:
        data, _ts, _st = _run(cache.swr(f"cep?{m.group(1)}", 86400, lambda t: sources.cep(t, m.group(1))))
    except Exception:
        return Resposta("Não encontrei esse CEP, senhor.")
    loc = data.get("local")
    ui = {"type": "navigate", "page": "globe",
          "focus": {"lat": loc["lat"], "lon": loc["lon"], "label": data["endereco"]} if loc else None}
    return Resposta(f"CEP {data['cep']}: {data['endereco']}.", ui)
