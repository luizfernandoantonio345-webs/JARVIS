"""Roda uma rotina pelo caminho normal da conversa, um pedido por vez, e monta o que ela fala."""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field

from extras._rotinas import fala, guarda

log = logging.getLogger("jarvis.extras.rotinas")

SESSAO = "rotina-"
_um_por_vez = threading.Lock()

# comandos que apagam, atacam ou constroem sem perguntar: com o Senhor na frente
# tudo bem; numa rotina, so depois do "sim"
_SEM_SIM = {"lembrete_cancelar", "pentest_voz", "construir", "construtor_editar", "construtor_desfazer", "programar", "programador_editar"}
_VERBO_DE_FORA = re.compile(r"^(?:me )?(?:manda(?! (?:o|as?|os) (?:clima|previsao|noticias?|agenda|resumo))|envia|apaga|cancela|compra|paga|publica|posta|"
                            r"responde|desliga o (?:pc|computador)|reinicia|limpa|liga (?:pro|pra|para))\b")
_NAO_DEU = re.compile(r"^(?:n[aã]o (?:consegui|consigo|achei|encontrei|entendi|est[aá] dispon|sei|tenho a ferramenta|h[aá] nenhum player)|ainda n[aã]o sei|"
                      r"o spotify recusou|isso n[aã]o est[aá]|tentei, mas|sexta-feira offline|erro no sistema|uma rotina n[aã]o)|n[aã]o executei nada", re.I)
_AGENDA = re.compile(r"(?:me )?(?:diz|fala|mostra|le|conta|da|passa|informa|resume) (?:a |minha |a minha |os |meus |os meus )?"
                     r"(agenda|compromissos|programacao|lembretes|tarefas|afazeres)(?: (?:de hoje|do dia|para hoje|pra hoje))?$")


def _comando(pedido: str) -> dict:
    """O que as regras entendem do pedido, sem executar nem deixar pergunta pendente."""
    from services import command_agent as ca
    sessao = SESSAO + "conferir"
    try:
        return ca.entender(pedido, sessao, usar_llm=False) or {}
    except Exception as e:
        log.debug("[ROTINA] %s", e)
        return {}
    finally:
        ca._PENDENTE.pop(sessao, None)


def precisa_sim(pedido: str) -> bool:
    from services import ferramentas as fx
    return bool(_VERBO_DE_FORA.match(fala.plano(pedido)) or _comando(pedido).get("intent") in _SEM_SIM
                or any(f.confirma for f in fx.especiais(pedido)))


def incompleto(pedido: str) -> str:
    """"toca uma musica" perguntaria "qual?" para ninguem as 8h."""
    i = _comando(para_executar(pedido))
    return i.get("texto", "") if i.get("intent") == "perguntar" else ""


def para_executar(pedido: str) -> str:
    """"me diz a agenda" ia para a conversa, e o modelo inventava: vira a pergunta que as regras respondem."""
    m = _AGENDA.match(fala.plano(pedido))
    if not m:
        return pedido
    return {"tarefas": "quais são as minhas tarefas", "afazeres": "quais são as minhas tarefas",
            "lembretes": "quais são os meus lembretes"}.get(m.group(1), "qual a minha agenda de hoje")


@dataclass
class Feito:
    texto: str
    ok: bool = True
    esperando: list = field(default_factory=list)      # [(ferramenta, argumentos)] que pedem o "sim"
    card: str = ""


def pedir(pedido: str, sessao: str, aprovado: bool = False) -> Feito:
    from services import agir, chat_service as cs, command_agent as ca
    if fala.eh_lembrete(pedido) and not re.search(rf"{fala.HORA}|\b(?:em|daqui a|dentro de) \w+ (?:minutos?|horas?)\b", fala.plano(pedido)):
        m = re.match(r"(?:me )?\w+ (?:me )?(?:(?:um|o) )?(?:lembretes? |alarmes? )?(?:de|que|do|da|pra|para|quando)? ?", fala.plano(pedido))
        return Feito(f"Lembrete: {pedido[m.end():]}.")
    if not aprovado and _comando(pedido).get("intent") in _SEM_SIM:
        return Feito(f"Posso fazer agora: “{pedido}”?", esperando=[("rotina_pedido", {"pedido": pedido})])
    erros: list[str] = []

    def olhar(evs):
        for ev in evs:
            if ev.get("type") == "step" and ev.get("estado") == "erro" and str(ev.get("id")).startswith("acao"):
                erros.append(ev.get("texto") or "")
            yield ev
    try:
        r = cs.coletar(olhar(cs.eventos(para_executar(pedido), sessao)))
        if aprovado and sessao in agir._pendentes and _comando(pedido).get("intent") in _SEM_SIM:
            r = cs.coletar(olhar(cs.eventos("sim", sessao)))       # ele ja aprovou exatamente este pedido
        parado, pergunta = agir._pendentes.pop(sessao, None), ca._PENDENTE.pop(sessao, None)
        if not parado and re.search(r"\bPosso [^.?]*\bsenhor\?$", r["response"]):   # outra oferta (modelo de fora): sem o Senhor, e nao
            r = cs.coletar(olhar(cs.eventos("não", sessao)))
    except Exception as e:
        log.exception("[ROTINA] pedido falhou")
        return Feito(f"“{pedido}” deu erro: {type(e).__name__}.", ok=False)
    card = r["response"].replace("Quer uma música para começar o dia?", "").strip()
    dito = (r["fala"] or r["response"]).replace("Quer uma música para começar o dia?", "").strip()
    if parado:
        return Feito(_curto(dito), esperando=list(parado["chamadas"]), card=card)
    if pergunta and pergunta["intent"].get("intent") != "confirmar_musica":
        return Feito(f"“{pedido}” ficou sem fazer, faltou informação: {dito}", ok=False)
    ok = bool(card) and not r["erro"] and not erros and not _NAO_DEU.search(card)
    return Feito(_curto(dito) if ok else f"“{pedido}” não deu: {_curto(dito) or 'fiquei sem resposta'}", ok=ok, card=card)


def _curto(t: str, limite: int = 450) -> str:
    t = re.sub(r"\s*\n+\s*", " ", t).strip()
    if len(t) <= limite:
        return t
    fim = max(t.rfind(x, 0, limite) for x in (". ", "; ", "? "))
    return (t[:fim + 1] if fim > 80 else t[:limite].rsplit(" ", 1)[0] + "...") + " O resto ficou na conversa."


@dataclass
class Relato:
    fala: str
    card: str
    esperando: list = field(default_factory=list)


def rodar(r: guarda.Rotina, dia: str, manual: bool = False) -> Relato:
    """Executa e registra. Na agenda, a falha e contada na primeira vez e na terceira (que pausa)."""
    with _um_por_vez:
        sessao = f"{SESSAO}{r.id}-{int(time.time() * 1000)}"
        feitos = [pedir(p, sessao) for p in r.pedidos]
        if not manual:
            atual = guarda.uma(r.id)                     # pausada, mudada ou apagada enquanto rodava
            r.falhas = atual.falhas if atual else r.falhas
    falhas = [f for f in feitos if not f.ok]
    esperando = [c for f in feitos for c in f.esperando]
    estado = "falha" if falhas else "esperando" if esperando else "ok"
    guarda.registrar(r.id, dia, estado, " | ".join(f.texto for f in (falhas or feitos)))
    log.info("[ROTINA] %s %s: %s", r.id, dia, estado)
    seguidas = r.falhas + 1 if falhas else 0
    partes = [f.texto for f in feitos if f.ok and not f.esperando]
    if falhas and (manual or seguidas == 1):
        partes += [f.texto for f in falhas]
    if not manual:
        campos = {"falhas": seguidas}
        if seguidas >= guarda.MAX_FALHAS:
            campos["ativa"] = 0
            partes.append(f"{falhas[0].texto} Foram {seguidas} falhas seguidas: pausei a rotina {r.chamada}. "
                          f"Para voltar, diga: retoma a rotina {r.chamada}.")
        guarda.gravar(r.id, **campos)
    elif not falhas:
        guarda.gravar(r.id, falhas=0)
    partes += [f.texto for f in feitos if f.esperando]   # a pergunta por ultimo: e ela que o "sim" responde
    if not partes:
        return Relato("", "")
    cab = f"Rotina {r.chamada}, senhor."
    detalhes = "\n\n".join(f.card or f.texto for f in feitos if f.ok) + "".join(f"\n\n{f.texto}" for f in falhas)
    return Relato(" ".join([cab, *partes]), f"{cab}\n\n{detalhes}".strip(), esperando)
