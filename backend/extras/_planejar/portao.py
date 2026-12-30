"""Quando um pedido vira plano. So regra: roda em toda mensagem, e pedido
simples ("me lembra do remedio as 8h e toca um jazz") tem que continuar rapido."""
from __future__ import annotations

import re

from services import agir, ferramentas as fx

MIN, MAX = 25, 3000                 # acima disso o pedido nao cabe no contexto do modelo com as ferramentas


def _formas(*radicais: str) -> str:
    """Imperativo e infinitivo: "marc" -> marca, marque nao (vai por extenso), marcar."""
    return "|".join(rf"{r}(?:a|e|ar)" for r in radicais)


_TIPOS = {
    "lembrete": _formas("lembr", "avis", "agend", "program") + "|marca|marque|marcar",
    "nota": _formas("anot", "adicion", "registr", "guard", "salv", "cri") + "|coloca|coloque|colocar|inclui|inclua|incluir",
    "arquivo": _formas("separ", "procur", "ach", "encontr", "localiz") + "|busca|busque|buscar|le|leia|ler",
    "consulta": _formas("pesquis", "consult") + "|ve|veja|confere|confira|conferir|resume|resuma|resumir",
    "envio": _formas("mand", "envi") + "|responde|responda|responder",
    "cancela": _formas("cancel", "remov") + "|apaga|apague|apagar",
    "rapido": _formas("paus", "aument", "diminu", "baix", "abaix") + "|toca|toque|tocar|abre|abra|abrir|fecha|feche|fechar",
}
_ENTRADA = r"(?:(?:e|tambem|depois|ai|entao|por favor|ja|me|pode|voce|quero que (?:voce|vc)|preciso que (?:voce|vc)) )*"
_VERBO = {k: re.compile(rf"^{_ENTRADA}(?:{v})\b") for k, v in _TIPOS.items()}
_QUALQUER = "|".join(_TIPOS.values())
_CORTE = re.compile(rf"[;,\n]|[:.!?](?=\s|$)|\be (?=(?:(?:tambem|depois|ai|me) )*(?:{_QUALQUER})\b)|\b(?:depois|entao) ")
_INFINITIVO = re.compile(rf"^{_ENTRADA}\w+[aei]r\b")
_PEDE_A_ELA = re.compile(r"^(?:voce )?(?:pode|poderia|consegue|da pra|da para)\b")

_ORGANIZA = re.compile(
    r"^(?:(?:me ajuda a|pode|poderia|consegue|quero que voce|preciso que voce|por favor|voce) )*"
    r"(?:organiz(?:a|e|ar)|planej(?:a|e|ar)|prepar(?:a|e|ar)|mont(?:a|e|ar)|arrum(?:a|e|ar)|estrutur(?:a|e|ar)) (?:\w+ ){0,3}?"
    r"(?:semana|dia|mes|rotina|estudos?|agenda|entrevista|viagem|prova|reuniao|apresentacao|mudanca|aula|evento|festa|amanha)\b")
_EM_ETAPAS = re.compile(r"\b(?:em|por) etapas\b|\bfa(?:z|ca) um plano e (?:execut|segu|fa[zc])\w*|\bplanej(?:a|e) e (?:execut|fa[zc])\w*")
# Site, app e codigo tem dono (construtor e modo programador): um "cria um site,
# coloca os precos e adiciona o WhatsApp" nao pode cair aqui.
_PROGRAMAR = re.compile(r"\b(?:cri|fa[zc]|mont|ger|desenvolv|constru|program|implement|corrig|refator)\w* (?:\S+ ){0,4}?"
                        r"(?:sites?|apps?|aplicativos?|sistema|codigo|funcao|script|classe|pagina|landing|api|bug|jogo|testes)\b")
_DIA = re.compile(rf"{agir._DIA_DITO.pattern}|\b(?:tod[oa]s?|cada) ")


def texto(mensagem: str) -> str:
    return agir._sem_nome(fx._norm(mensagem))


def pedacos(mensagem: str) -> list[str]:
    """A frase em partes, sem acento: "marca x, separa y e anota z" -> 3."""
    t = agir._sem_nome("\n".join(fx._norm(li) for li in mensagem.split("\n")))
    return [p for p in (x.strip(" -*•)") for x in _CORTE.split(t)) if len(p) > 1]


def tipo(pedaco: str) -> str:
    return next((k for k, rx in _VERBO.items() if rx.match(pedaco)), "")


def acoes(mensagem: str) -> list[tuple[str, str]]:
    """[(tipo, pedaco)] das partes que mandam fazer algo. "preciso marcar o
    dentista e procurar emprego" e conversa: infinitivo so com "voce pode...?"."""
    ped = bool(_PEDE_A_ELA.match(texto(mensagem)))
    achadas = ((tipo(p), p) for p in pedacos(mensagem))
    return [(k, p) for k, p in achadas if k and (ped or not _INFINITIVO.match(p))]


def organiza(mensagem: str) -> bool:
    return bool(_ORGANIZA.match(texto(mensagem)))


_DO_EVENTO = re.compile(r"\b(?:entrevista|viagem|prova|reuniao|apresentacao|mudanca|aula|evento|festa) (?:d[aeo]|n[ao]|para|pra|que e)\b")


def sem_cabecalho(mensagem: str) -> str:
    """"Prepara minha entrevista de sexta: marca revisao amanha as 19h": a sexta
    e da entrevista, e misturada ao "amanha" tirava o dia da revisao."""
    inicio = re.split(r"[:,;\n]", mensagem, maxsplit=1)
    if len(inicio) < 2 or not organiza(mensagem) or agir._HORA_DITA.search(fx._norm(inicio[0])):
        return mensagem
    return inicio[1] if _DO_EVENTO.search(fx._norm(inicio[0])) else mensagem


def grande(mensagem: str) -> bool:
    """Vale montar um plano? Precisa de trabalho de verdade E dos dados dele."""
    if not MIN <= len(mensagem) <= MAX or "```" in mensagem:
        return False
    t = texto(mensagem)
    if agir._CONCEITO.match(t) or _PROGRAMAR.search(t):
        return False
    if agir._CRIA_TEXTO.search(t) and not agir._FALA_LEMBRETE.search(t):
        return False
    trabalho = [(k, p) for k, p in acoes(mensagem) if k != "rapido"]
    if organiza(mensagem):
        datados = sum(bool(_DIA.search(p) or agir._HORA_DITA.search(p)) and not tipo(p) for p in pedacos(mensagem)[1:])
        return len(trabalho) + datados >= 2
    if _EM_ETAPAS.search(t):
        return len(trabalho) >= 2
    return len(trabalho) >= 3 and len({k for k, _ in trabalho}) >= 2
