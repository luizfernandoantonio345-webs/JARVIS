"""Falar a resposta ate o fim, sem janela aberta (com janela: _ttsStream no app.js, mesma regra).

Resposta muito longa para num fim de frase e pergunta se continua; "continua" segue
dali, sem chamar o modelo de novo.
"""
from __future__ import annotations

import re
import time

MAX_CHARS = 900          # ~1 min de voz
FOLGA = 400              # falta pouco: termina em vez de perguntar
MAX_PEDACO = 420         # a sintese le ate 500 letras por vez
VALE_S = 600.0
INTERROMPIDA_S = 120.0   # depois disso, "continua" e a musica
PERGUNTA = "Quer que eu continue, senhor?"

_SEGUE = re.compile(r"(?:pode )?(?:continu(?:a|e|ar)|seguir|segue|prosseguir|prossiga|termin(?:a|e|ar))"
                    r"(?: (?:falando|a falar|lendo|a ler|a resposta|de onde parou))?|(?:fala|le|diz) o resto|e o resto")
_SIM = re.compile(r"sim|quero|quero sim|pode|pode sim|claro|isso|vai|manda|por favor|uhum|aham|ok|beleza")
_NAO = re.compile(r"nao|nao precisa|nao quero|agora nao|ta bom|chega|deixa|deixa pra la|ja basta|e so isso|so isso")

_parada: tuple[float, bool, list[str]] | None = None      # (ate quando vale, perguntou, o que falta)


def limpar(texto: str) -> str:
    t = re.sub(r"```[\s\S]*?(?:```|\Z)", " O código está na conversa. ", texto or "")
    t = re.sub(r"https?://\S+", " link ", re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", t, flags=re.M))
    return re.sub(r"[*_`#>|~]", "", t).strip()


def pedacos(texto: str) -> list[str]:
    saida: list[str] = []
    for f in re.split(r"(?<=[.!?…])\s+|\n+", limpar(texto)):
        f = f.strip()
        while len(f) > MAX_PEDACO:
            i = max(f.rfind(x, 0, MAX_PEDACO) for x in ("; ", ", ", ": "))
            i = i + 1 if i > MAX_PEDACO // 3 else f.rfind(" ", 0, MAX_PEDACO)
            i = i if i > 0 else MAX_PEDACO
            saida.append(f[:i].strip())
            f = f[i:].strip()
        if re.search(r"\w", f):
            saida.append(f)
    return saida


def dividir(ps: list[str]) -> list[str]:
    """O que falar agora; o que falta fica guardado para o "continua"."""
    global _parada
    _parada, total, n = None, 0, 0
    for n, p in enumerate(ps):
        if total and total + len(p) > MAX_CHARS:
            break
        total += len(p)
    else:
        return ps
    resto = ps[n:]
    if sum(map(len, resto)) <= FOLGA or resto[-1].endswith("?"):
        return ps
    _parada = (time.time() + VALE_S, True, resto)
    return [*ps[:n], PERGUNTA]


def parou(resto: list[str]) -> None:
    """"Sexta-Feira, para": guarda o que faltava."""
    global _parada
    _parada = (time.time() + INTERROMPIDA_S, False, resto) if resto else None


def guardado() -> list[str]:
    return list(_parada[2]) if _parada else []


def continuar(cmd: str) -> list[str] | None:
    """"Continua", "sim" ou "não" depois de uma fala parada; None = e outro pedido."""
    global _parada
    from services.ferramentas import _norm
    if not _parada or time.time() > _parada[0]:
        return None
    t = re.sub(r"\s+", " ", re.sub(r"[.!?,;:]+", " ", _norm(cmd))).strip()
    _, perguntou, resto = _parada
    if _SEGUE.fullmatch(t) or perguntou and _SIM.fullmatch(t):
        return dividir(resto)
    _parada = None
    return ["Certo, senhor."] if perguntou and _NAO.fullmatch(t) else None
