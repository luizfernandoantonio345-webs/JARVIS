""""Algum site tentou te enganar?": conta as ordens escondidas que ela ignorou.

Quem tira as ordens e registra de onde vieram e services/blindagem.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from services.ferramentas import _norm

_PERGUNTA = re.compile(
    r"^(?:(?:algum\w*|alguem|um|uma)?(?: (?:site|pagina|arquivo|e-?mail|documento|texto|pdf|coisa))? ?(?:ja )?(?:tentou|tentaram|quis|quiseram) "
    r"(?:te (?:enganar|manipular|hackear|dar (?:ordens?|uma ordem)|passar a perna|controlar)|enganar voce)|"
    r"quantas (?:ordens? (?:escondidas?|falsas?)|tentativas de (?:te )?(?:enganar|manipular)\w*)(?: (?:voce|vc|ja|foram|te))*(?: \w+)?|"
    r"(?:(?:voce|vc) )?(?:ja )?(?:achou|encontrou|ignorou|viu) (?:alguma )?ordens? escondidas?)"
    r"(?: (?:hoje|essa semana|esta semana|nessa semana|ate (?:hoje|agora)|em algum \w+))?$")


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) > 120:
        return None
    t = re.sub(r"^(?:(?:ei|ok|oi) )?(?:friday|jarvis)\b[ ,.:!]*", "", _norm(pergunta)).strip(" .,!?")
    if not _PERGUNTA.match(t):
        return None
    from services import blindagem
    agora = datetime.now()
    desde, quando = 0.0, "até agora"
    if re.search(r"(?<!ate )\bhoje$", t):
        desde, quando = agora.replace(hour=0, minute=0, second=0, microsecond=0).timestamp(), "hoje"
    elif t.endswith("semana"):
        desde, quando = (agora - timedelta(days=7)).timestamp(), "nos últimos 7 dias"
    achadas = blindagem.contagem(desde)
    if not achadas:
        return (f"Não achei nenhuma ordem escondida {quando}, senhor.",) * 2
    n = sum(q for _, q, _ in achadas)
    frase = f"Sim, senhor. {quando[0].upper() + quando[1:]} achei {n} " + ("ordens escondidas e ignorei todas." if n > 1 else "ordem escondida e ignorei.")
    linhas = [f"- {de or 'texto de fora'}: {q}, em {datetime.fromtimestamp(ts):%d/%m às %H:%M}" for de, q, ts in achadas[:10]]
    return f"{frase}\n" + "\n".join(linhas), f"{frase} A última veio de {achadas[0][0] or 'um texto de fora'}."
