"""So o que o Senhor disse: confere com a frase dele os dados que o modelo escolheu.

O modelo pequeno preenche o que falta: "me lembra da conta de luz" virou
"amanha as 8h", "marca reuniao com o Pedro" ganhou "segunda a sexta" (medido
com o qwen2.5:7b em 30/12). Usado por services/agir.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from services import ferramentas as fx

_norm = fx._norm
_HORARIO = re.compile(r"\b(?:as|a|ao) (?:\d{1,2}(?:[:h]\d{2}|h| horas?)?(?! (?:dias?|semanas?|meses|mes))|meio[- ]dia|meia[- ]noite)\b|\b\d{1,2}(?:h\d{0,2}|:\d{2})(?!\w)|"
                      r"\b(?:em|daqui a) \w+ (?:minutos?|horas?)\b")
_REPETE = re.compile(r"\b(?:tod[oa]s?|cada|diari\w*|semanal\w*|mensal\w*|sempre|uteis|util|rotina|"
                     r"(?:seg|ter|qua|qui|sex|sab|dom)|segundas?|tercas?|quartas?|quintas?|sextas?|sabados?|domingos?|"
                     r"fins? de semana|final de semana)\b")
_DIA_SEMANA = r"(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)"


_PEDE_LEMBRETE = re.compile(r"\b(?:lembr\w+|avis\w+|alarme|agend\w+|marc\w+|esquec\w+|rotina|compromissos?|horarios?|"
                            r"consulta|reuniao|programa\w*)\b")


def _numeros(t: str) -> set[int]:
    from services import lembretes as lb
    ns = {int(x) for x in re.findall(r"\d+", t)}
    ns |= {int(v) for k, v in lb._NUM.items() if v >= 1 and re.search(rf"\b{k}\b", t)}
    if re.search(r"\bmeio[- ]dia\b", t):
        ns.add(12)
    if re.search(r"\bmeia[- ]noite\b", t):
        ns |= {0, 24}
    return ns


def _horario_dito(quando: str, fonte: str) -> bool:
    """A hora (ou duracao) escolhida saiu da frase do Senhor?"""
    q = _norm(quando)
    m = re.search(r"\b(\d{1,2})(?::\d{2}|h)|\b(?:as|a) (\d{1,2})\b", q)
    if m:
        h = int(m.group(1) or m.group(2))
        return any(n < 25 and n % 12 == h % 12 for n in _numeros(fonte))
    if re.search(r"\bmei[ao]\b", q):
        return bool(re.search(r"\bmei[ao]\b", fonte)) or bool({0, 12} & _numeros(fonte))
    ns = _numeros(q)
    return not ns or bool(ns & _numeros(fonte))


# Com varios lembretes na frase, "amanha" de um ia parar no outro ("remedio as
# 22h e reuniao amanha as 10h" marcou os dois para amanha, 30/12). Cada horario
# dito recorta um trecho; o lembrete vale com o dia e a hora do SEU trecho.
_PERIODO = r"(?: (?:da|de) (?:manha|tarde|noite|madrugada))?"
_HORA_DITA = re.compile(rf"(?:{_HORARIO.pattern}){_PERIODO}")
_DIA_DITO = re.compile(
    r"\b(?:depois de amanha|amanha|hoje|anteontem|ontem|(?:dia )?\d{1,2}/\d{1,2}(?:/\d{2,4})?|dia \d{1,2}(?: de (?:janeiro|fevereiro|marco|abril|maio|"
    r"junho|julho|agosto|setembro|outubro|novembro|dezembro))?|(?:(?:proxim[ao]|n[ao]) )?"
    + _DIA_SEMANA + r"(?:[- ]feira)?(?: que vem)?)\b")
_SEM_ASSUNTO = set("lembra lembre lembrar lembrete lembretes avisa avise avisar marca marque marcar agenda agende agendar cria crie criar "
                   "para pra pro que por favor friday jarvis quero preciso tambem depois mais uma uns dos das nos nas com "
                   "hoje amanha segunda terca quarta quinta sexta sabado domingo feira seg ter qua qui sex sab dom todo toda todos todas "
                   "dia dias manha tarde noite madrugada minuto minutos hora horas util uteis semana minha rotina".split())


def _assunto(t: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]+|\d+", _norm(t)) if len(w) > 2 and w not in _SEM_ASSUNTO}


@dataclass
class Trecho:
    texto: str              # a parte da frase sobre este lembrete
    hora: str               # "as 22h", "em 20 minutos"
    dia: str                # dia dito nesse trecho ("" = nenhum)
    herdado: str            # dia dito antes, na mesma frase
    repete: bool            # ha repeticao neste trecho ou antes dele
    repeticao: str = ""     # a repeticao dita neste trecho: "terca e quinta"

    @property
    def assunto(self) -> set[str]:
        """Sem o cabecalho: em "semana de estudo de teste: segunda SQL", o que ha antes
        dos dois-pontos vale para todos, e "teste" puxava a quarta para a segunda."""
        cab, sep, resto = self.texto.partition(":")
        corpo = resto if sep and not _HORA_DITA.search(cab) and not cab[-1:].isdigit() else self.texto
        return _assunto(corpo)


_ABREVIADO = {"seg": "segunda", "ter": "terca", "qua": "quarta", "qui": "quinta", "sex": "sexta", "sab": "sabado", "dom": "domingo"}


def _repeticao_dita(parte: str) -> str:
    from services import lembretes as lb
    t = re.sub(r"\b(seg|ter|qua|qui|sex|sab|dom)\b\.?", lambda m: _ABREVIADO[m.group(1)], parte)
    t = re.sub(rf"\b({_DIA_SEMANA})\s*-\s*({_DIA_SEMANA})\b", r"\1 a \2", t)
    if (m := re.search(r"\b(?:todo mes|mensalmente|por mes)\b", t)):
        return "todo mês"
    r = lb._repeticao(t)
    return _bonito(t[r[1]:r[2]].strip()) if r else ""


def trechos_com_hora(mensagem: str) -> list[Trecho]:
    t = " ; ".join(x for x in (_norm(li) for li in mensagem.split("\n")) if x)
    t = re.sub(r"\b(das? \d[\w:]*) (?:as|a|ate(?: as)?) \d[\w:]*", r"\1", t)          # "das 9h as 10h30": vale o comeco
    horas = [m for m in _HORA_DITA.finditer(t)]

    def solta(m):                                 # "estudar 2h as 19h", "(1h)": duracao, nao horario
        return bool(re.fullmatch(r"\d{1,2}h", m.group(0)))
    limpas = []
    for i, m in enumerate(horas):
        if solta(m):
            if t[max(0, m.start() - 1):m.start()] == "(":
                continue
            viz = [n for n in horas[max(0, i - 1):i + 2] if n is not m and not solta(n)]
            if any(not re.search(r"[;,]| e ", t[min(m.end(), n.end()):max(m.start(), n.start())]) for n in viz):
                continue
        limpas.append(m)
    horas = limpas
    if not horas:
        return []
    antes = _assunto(_DIA_DITO.sub(" ", t[:horas[0].start()]))
    texto_primeiro = bool(antes)
    cortes = [0]
    for a, b in zip(horas, horas[1:]):
        meio = t[a.end():b.start()]
        achados = next((x for x in (list(re.finditer(p, meio)) for p in (r";", r",", r" e ")) if x), None)
        if achados:
            corte = a.end() + (achados[0] if texto_primeiro else achados[-1]).start()
        else:
            corte = a.end() if texto_primeiro else b.start()
        cortes.append(corte)
    cortes.append(len(t))
    saida, herdado, repete = [], "", False
    for h, ini, fim in zip(horas, cortes, cortes[1:]):
        parte = t[ini:fim]
        dias = _DIA_DITO.findall(parte)
        dia = dias[0] if len(dias) == 1 else ""
        aqui = bool(_REPETE.search(re.sub(_DIA_SEMANA, " ", parte))) or len(dias) > 1
        repete = aqui or (repete and not dia)
        semana = bool(re.search(_DIA_SEMANA, parte))
        hora = re.sub(r"^(?=\d)", "as ", h.group(0))
        saida.append(Trecho(parte, hora, dia, herdado, repete or semana, _repeticao_dita(parte)))
        herdado = dia or herdado
    return saida


def _bonito(q: str) -> str:
    q = re.sub(r"\bamanha\b", "amanhã", re.sub(r"\bas (?=\d)", "às ", q.strip()))
    q = re.sub(r"\bda manha\b", "da manhã", q)
    return re.sub(r"\bterca\b", "terça", re.sub(r"\bsabado\b", "sábado", q))


def _pelo_trecho(item: Any, n: int, total: int, partes: list[Trecho]) -> Any:
    if not isinstance(item, dict):
        return item
    item = dict(item)
    quem = _assunto(str(item.get("texto") or ""))
    notas = [len(quem & p.assunto) for p in partes]
    melhor = max(notas)
    empate = notas.count(melhor) > 1
    if melhor and not empate:
        p = partes[notas.index(melhor)]
    elif total == len(partes):
        p = partes[n]
    elif len(partes) == 1:
        p = partes[0]
    else:                                         # nao da para saber de qual e: so aceita hora que foi dita
        q = str(item.get("quando") or "")
        if not any(_horario_dito(q, x.hora) for x in partes):
            item["quando"] = ""
        return item
    if p.repeticao:                               # dita com todas as letras: vale a dele, nao a do modelo
        item["repetir"], item["quando"] = p.repeticao, _bonito(p.hora)
        return item
    if item.get("repetir") and p.repete:
        item["quando"] = _bonito(p.hora)
        return item
    item["repetir"] = ""
    dito = str(item.get("quando") or "")
    dia = p.dia
    if not dia and p.herdado and p.herdado in _norm(dito):
        dia = p.herdado                           # "amanha: remedio as 8h e reuniao as 10h"
    certo = _bonito(f"{dia} {p.hora}".strip())
    item["quando"] = certo
    return item


def _lembrete_fiel(item: Any, fonte: str) -> Any:
    if not isinstance(item, dict):
        return item
    item = dict(item)
    q = str(item.get("quando") or "")
    if q and not _horario_dito(q, fonte):
        q = ""                                       # sem horario: pergunta, nao chuta
    if item.get("repetir") and not _REPETE.search(fonte):
        item["repetir"] = ""
    if not item.get("repetir"):
        if "amanha" not in fonte:                    # "as 22h" e hoje, nao amanha
            q = re.sub(r"\b(?:depois de )?amanh[ãa]\b,?", "", q, flags=re.I).strip()
        if not re.search(_DIA_SEMANA + r"|\b(?:seg|ter|qua|qui|sex|sab|dom)\b", fonte):
            q = re.sub(r"\b(?:segunda|ter[çc]a|quarta|quinta|sexta|s[áa]bado|domingo)(?:-feira)?\b,?", "", q, flags=re.I).strip()
    item["quando"] = q
    return item


def _so_o_pedido(nome: str, args: Any, fonte: str, conversa: str = "", mensagem: str = "") -> tuple[Any, str]:
    """(argumentos conferidos, motivo para nao executar). `fonte` e so o que o
    Senhor disse; `conversa` inclui as respostas ("cancela esse ultimo")."""
    if not isinstance(args, dict):
        return args, ""
    if nome == "criar_lembretes" and not _PEDE_LEMBRETE.search(fonte):
        return args, "o Senhor não pediu lembrete"
    if nome == "controlar_som" and args.get("nivel") is not None and str(args["nivel"]) not in map(str, _numeros(fonte)):
        return {k: v for k, v in args.items() if k != "nivel"}, ""     # "aumenta o volume" ganhava nivel=50
    if nome == "criar_lembretes" and isinstance(args.get("itens"), (list, dict)):
        itens = args["itens"] if isinstance(args["itens"], list) else [args["itens"]]
        partes = trechos_com_hora(mensagem)
        if partes:
            return {**args, "itens": [_pelo_trecho(i, n, len(itens), partes) for n, i in enumerate(itens)]}, ""
        return {**args, "itens": [_lembrete_fiel(i, fonte) for i in itens]}, ""
    campo = {"abrir": "alvo", "tocar_musica": "busca", "cancelar_lembrete": "assunto",
             "anotar_projeto": "projeto"}.get(nome)
    if campo:
        fonte = f"{fonte} {conversa}" if nome == "cancelar_lembrete" else fonte
        palavras = {w for w in re.findall(r"\w+", _norm(str(args.get(campo) or ""))) if len(w) > 2}
        if palavras and not palavras & set(re.findall(r"\w+", fonte)):
            return args, "o Senhor não pediu isso"
    return args, ""
