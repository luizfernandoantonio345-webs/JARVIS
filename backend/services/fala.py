"""O jeito de falar, sem mudar o pedido.

"Mano, pode abrir o canva rapidinho aí?" e "abre o canva" sao o mesmo pedido. As
regras (services/command_agent) conhecem o pedido; aqui sai o que e so jeito de falar:
o nome curto dela ("Sexta, ..."), a muleta do comeco, o "voce pode..." e o "aí" do fim.
Os casos estao em avaliacao/frases.json.
"""
from __future__ import annotations

import re

from core.identidade import _DATA, chamado

_CHAMAR = r"(?:ei|hey|oi|ol[aá]|ok|opa|[oôó]h?|e a[ií]|fala)"
_SEXTA_NO_INICIO = re.compile(rf"^\W*(?:({_CHAMAR})\W+sexta\b(?![ -]?feira)|sexta\s*,)\W*(?=(.+)$)", re.I | re.S)
_SEXTA_NO_FIM = re.compile(r",\s*sexta(?:[ -]?feira)?(?=\W*$)", re.I)
# com outro dia na frase, a sexta do fim e o nome: "me lembra amanha as 10 de ligar, Sexta"
_OUTRO_DIA = re.compile(r"\b(?:hoje|amanh[aã]|daqui|agora|tod[oa]s?|dia \d+|(?:segunda|ter[cç]a|quarta|quinta|s[aá]bado|domingo))\b", re.I)
_PEDE_DIA = re.compile(r"\b(?:lembr|marc|remarc|agend|adia|tenho|tem|prazo|entreg|prova|reuni|quando)\w*", re.I)
_LISTA_DE_DIAS = re.compile(r"(?:\b(?:segunda|ter[cç]a|quarta|quinta|s[aá]bado|domingo)(?:-feira)?|\b(?:n[aã]o|ou|ali[aá]s|digo|quer dizer))\W*$", re.I)


def nome_curto(texto: str) -> str:
    """"Sexta, abre o github" -> "Friday, abre o github". So na conversa, onde a frase ja e
    com ela; na escuta, "sexta" sozinho acordaria a assistente a toa."""
    if not texto or not re.search("sexta|friday", texto, re.I):
        return texto
    m = _SEXTA_NO_INICIO.match(texto)
    if m and not re.match(_DATA, m.group(2), re.I):
        texto = "Friday, " + texto[m.end():]
    m = _SEXTA_NO_FIM.search(texto)
    if m:
        antes = texto[:m.start()]
        if not _LISTA_DE_DIAS.search(antes) and len(antes.split()) > 1 and (_OUTRO_DIA.search(antes) or not _PEDE_DIA.search(antes)):
            texto = antes + ", Friday" + texto[m.end():]
    # as regras procuram o nome no comeco: "a Ana pagou 750, Friday"
    return _CHAMADO_NO_FIM.sub(r"Friday, \1\2", texto) if not _NOME.match(texto) else _CHAMADO_NO_FIM.sub(r"\1\2", texto)


_CHAMADO_NO_FIM = re.compile(r"^(.*\w.*?)\s*,\s*Friday(\W*)$", re.S)
_NOME = re.compile(r"^(\W*(?:(?:ei|hey|ok|oi)\W+)?(?:friday|jarvis)\b\W*)(?=\w)", re.I)
_VERBO = (r"(?:me )?(?:abr[aei]r?|toc(?:a|ar)|toque|colo(?:ca|que|car)|bot[ae]r?|p[oõô][er]|ponha|paus[ae]r?|par[ae]r?|continu[ae]r?|volt[ae]r?|pul[ae]r?|"
          r"pass[ae]r?|aument[ae]r?|abaix[ae]r?|baix[ae]r?|diminu\w+|sob[ei]r?|subir|mut[ae]r?|tir[ae]r?|deix[ae]r?|desfaz\w*|desfa[cç]a|lembr[ae]r?|avis[ae]r?|"
          r"acord[ae]r?|cham[ae]r?|mostr[ae]r?|diz(?:er)?|diga|fal[ae]r?|cancel[ae]r?|apag[ae]r?|apague|desmar\w+|solt[ae]r?|inici[ae]r?)")
_MULETA = re.compile(r"^\W*(?:(?:mano|cara|v[eé]i|velho|tipo assim|tipo|ent[aã]o|olha|escuta|por favor|por gentileza|rapidinho|ah|opa|ô|oh)\b[\s,.!]+)+(?=\w)", re.I)
_PEDINDO = re.compile(rf"^\W*(?:(?:voc[eê]|vc) (?:pode|poderia)|pode(?:ria)?|"
                      rf"(?:eu )?(?:quero|queria|preciso)(?: que (?:voc[eê]|vc))?|bora|vamos)\s+(?={_VERBO}\b)", re.I)
# "dá pra abrir o maps?" e pedido; "dá pra colocar um componente dentro do outro?" e pergunta
_DA_PRA = re.compile(r"^\W*(?:d[aá] pra|tem como)(?: (?:voc[eê]|vc))?\s+(?=(?:me )?(?:abrir|tocar|pausar|aumentar|abaixar|diminuir|mutar|pular|desfazer|lembrar|avisar)\b)", re.I)
_ENCHE = r"(?:a[ií]|pra mim|para mim|pra gente|rapidinho|rapid[aã]o|por favor|por gentileza|beleza|viu|n[eé]|t[aá] bom|fazendo o favor)"
_NO_FIM = re.compile(rf"(?:[\s,]+{_ENCHE})+(?=\W*$)", re.I)
_NO_MEIO = re.compile(rf"^(\W*(?:me )?(?:abr[aei]|coloca|bota|p[oõ]e|toca|solta|manda|mete|mostra))(?:\s+{_ENCHE})+(?=\s+\w)", re.I)
_ME = re.compile(r"^(\W*)me (?=(?:abr[aei]|mostra|coloca|bota|p[oõ]e|toca|solta)\b)", re.I)
_NOME_FIM = re.compile(r"[\s,]+(?:friday|jarvis)(?=\W*$)", re.I)


def comeco(texto: str) -> str:
    """Sem a muleta e o "voce pode" do comeco."""
    t = _NOME.sub("", chamado(texto or ""), count=1)
    t = _NOME_FIM.sub("", t, count=1)
    t = _MULETA.sub("", t, count=1)
    return _PEDINDO.sub("", _DA_PRA.sub("", t, count=1), count=1) or texto


def enxuta(texto: str) -> str:
    """So o pedido: tambem sem "aí", "pra mim" e "rapidinho"."""
    t = _ME.sub(r"\1", comeco(texto), count=1)
    t = _NO_MEIO.sub(r"\1", t, count=1)
    return _NO_FIM.sub("", t) or texto
