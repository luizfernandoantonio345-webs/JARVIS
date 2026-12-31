"""Uma conversa so em todo lugar: janela do PC, voz sem janela e iPhone.

O historico comum mora em services/session_store. Aqui: as telas se mantem
iguais, "nova conversa", "continua no celular" e o "sim" no aparelho errado.

O socket (/ws/v6, topico "conversa") so diz que ha novidade; a tela busca o que
falta pelo numero de sequencia. Por isso nao importa se um aviso se perdeu, se
chegaram fora de ordem ou se o iPhone passou a noite fechado.

Quem fala e so quem pediu: o que vem de outro aparelho apenas aparece na tela.
JARVIS_MESMA_CONVERSA=0 desliga (cada aparelho com a sua, como antes).
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
import time

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

import extras
from features.hub import hub
from services import agir, session_store
from services.ferramentas import _norm

log = logging.getLogger("jarvis.extras.mesma_conversa")
router = APIRouter()
TOPICO = "conversa"
CELULARES = ("iPhone", "iPad", "celular")
_laco: asyncio.AbstractEventLoop | None = None


def ligado() -> bool:
    return session_store.ligado()


# ── Telas em dia ─────────────────────────────────────────────────────────────

def _ha_novidade() -> None:
    if _laco and _laco.is_running() and ligado() and hub.subscribers(TOPICO):
        asyncio.run_coroutine_threadsafe(hub.publish(TOPICO, "novidade"), _laco)


def _entrou_na_conversa(topico: str, n: int):
    """Tela que (re)conectou confere na hora o que perdeu enquanto estava fora."""
    global _laco
    if topico != TOPICO:
        return None
    _laco = asyncio.get_running_loop()
    return hub.publish(TOPICO, "novidade") if n else None


session_store.ouvintes.append(_ha_novidade)
hub.on_topic_change(_entrou_na_conversa)


def _email(texto: str) -> bool:
    return bool(re.search(r"\be-?mails?\b|\S@\S+\.\w", texto, re.I))


def depois(pergunta: str, resposta: str, sessao: str) -> None:
    """As respostas prontas (hora, comando) nao passam pelo historico do modelo,
    mas as outras telas tambem precisam mostrar."""
    from services.caderno import tem_segredo
    if session_store.ja_gravado(sessao, pergunta) or not session_store.conversa_de(sessao):
        return
    if resposta.startswith("Modo Dono") or tem_segredo(pergunta) or tem_segredo(resposta):
        return                                       # a pergunta pode SER a senha
    if _email(pergunta) or _email(resposta):
        resposta = "O conteúdo do e-mail ficou só na tela em que o senhor pediu."
    session_store.mostrar_nas_telas(sessao, pergunta, resposta)


# ── Frases ───────────────────────────────────────────────────────────────────

_CHAMA = r"(?:(?:ei|ok|oi) )?(?:(?:friday|jarvis)[, ]+)?"
_FIM = r"(?:,? (?:por favor|friday|jarvis|agora))*"
_NOVA = re.compile(rf"{_CHAMA}(?:(?:vamos |quero |pode )?(?:comec(?:a|e|ar)|inici(?:a|e|ar)|abr(?:e|a|ir)|cri(?:a|e|ar)|ter|faz(?:er)?) )?"
                   rf"(?:uma )?(?:nova conversa|conversa nova|outra conversa(?: do zero)?){_FIM}")
_ONDE = r"(?:no|pelo|pro|para o|pra o|la no) (?:meu )?"
_LEVA = (rf"{_CHAMA}(?:(?:vamos |quero |vou |pode )?(?:continu(?:a|e|ar|o|amos)|segu(?:e|ir))(?: (?:isso|(?:ess|est|noss|)a(?: nossa)? conversa|a conversa|daqui))?|"
         r"(?:manda|passa|leva|joga|mande|passe|leve)(?: (?:ess|est|noss|)a(?: nossa)? conversa)) ")
_CELULAR = re.compile(rf"{_LEVA}{_ONDE}(?:celular|iphone|telefone){_FIM}")
_PC = re.compile(rf"{_LEVA}{_ONDE}(?:pc|computador|notebook){_FIM}")


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) > 90 or (sessao or "").startswith("prova-"):
        return None
    t = _norm(pergunta).strip(" .,!?")
    if "conversa" in t and _NOVA.fullmatch(t):
        return _nova(sessao, pergunta) if session_store.conversa_de(sessao) else None
    if _CELULAR.fullmatch(t):
        return _para_o_celular(sessao)
    if _PC.fullmatch(t):
        return ("É só falar com o computador, senhor: a conversa é a mesma.",) * 2
    if agir._SIM.match(t) or agir._NAO.match(t):
        return _resposta_no_aparelho_errado(t, sessao)
    return None


def _nova(sessao: str, pergunta: str) -> tuple[str, str]:
    from services import command_agent
    for s in session_store.aparelhos():              # a pergunta sumiu das telas: o "sim" nao vale mais
        agir._pendentes.pop(s, None)
        command_agent._PENDENTE.pop(s, None)
        try:
            from extras._referencias import memoria
            memoria._sessoes.pop(s, None)
        except (ImportError, AttributeError):
            pass
    session_store.nova_conversa()
    texto = "Conversa nova, senhor. A anterior ficou guardada."
    # vai ao historico: vazio, ele seria preenchido com as lembrancas da anterior
    session_store.append_turno(sessao, pergunta, texto)
    return texto, "Conversa nova, senhor."


def _resposta_no_aparelho_errado(t: str, sessao: str) -> tuple[str, str] | None:
    """O "sim" vale so no aparelho que fez a pergunta: o microfone do PC nao
    aprova o que o iPhone pediu. O "não" vale de qualquer um: e o lado seguro."""
    if not agir._pendentes or not session_store.conversa_de(sessao):
        return None
    ultimas = session_store.mensagens()["mensagens"]
    dona = next((m["session_id"] for m in reversed(ultimas) if m["role"] == "assistant"), "")
    p = agir._pendentes.get(dona)
    if not p or dona == sessao or time.time() > p["ate"]:
        return None                                  # a ultima pergunta na tela nao era a confirmacao
    onde = session_store.aparelhos().get(dona, "outro aparelho")
    if agir._NAO.match(t):
        agir._pendentes.pop(dona, None)
        return (f"Tudo bem, cancelei o que esperava no {onde}.",) * 2
    onde = "na tela ou na voz do PC" if onde == "PC" else f"no {onde}"
    return (f"Essa confirmação foi pedida em outro aparelho, senhor. Por segurança, responda {onde}. Ainda não fiz nada.",
            f"Por segurança, confirme {onde}, senhor.")


def _para_o_celular(sessao: str) -> tuple[str, str]:
    from services import notificacoes
    if session_store.aparelhos().get(sessao) in CELULARES:
        return ("O senhor já está no celular, e a conversa é a mesma.",) * 2
    if not notificacoes.aparelhos():
        return ("Nenhum celular recebe meus avisos ainda, senhor. Abra a Sexta-Feira no iPhone, toque em “Ativar avisos” e peça de novo. "
                "A conversa já é a mesma: basta abrir o app.",
                "Nenhum celular recebe meus avisos ainda, senhor. Mas basta abrir o app: a conversa é a mesma.")

    def mandar():
        try:
            n = notificacoes.enviar("Sexta-Feira", "Toque para continuar a conversa.", "/?conversa=1", "jarvis-conversa")
        except Exception as e:
            log.warning("[CONVERSA] aviso ao celular: %s", e)
            n = 0
        if not n:
            extras.avisar("O aviso não chegou ao celular, senhor. Abra o app por lá: a conversa é a mesma.")
    threading.Thread(target=mandar, name="conversa-celular", daemon=True).start()
    return ("Estou mandando o aviso para o celular, senhor. Toque nele e a conversa abre onde paramos.",
            "Mandando para o celular, senhor.")


# ── Tela (/x/mesma_conversa): a mesma autenticacao do resto do app ───────────

class Tela(BaseModel):
    sessao: str = Field(..., min_length=1, max_length=80)
    conversa: str = Field("", max_length=20)
    desde: int = Field(0, ge=0)


def _nome_do_aparelho(request: Request) -> str:
    ua = request.headers.get("user-agent", "")
    for marca, nome in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "celular")):
        if marca in ua:
            return nome
    # pelo Tailscale o pedido tambem chega de 127.0.0.1: quem diz e o endereco aberto
    return "PC" if (request.url.hostname or "") in ("localhost", "127.0.0.1", "::1") else "outro computador"


def _para_a_tela(t: Tela) -> dict:
    nomes = session_store.aparelhos()
    r = session_store.mensagens(t.conversa, t.desde, 40 if not t.conversa else 100)
    r["mensagens"] = [{"seq": m["id"], "papel": m["role"], "texto": m["content"], "ts": m["ts"],
                       "minha": m["session_id"] == t.sessao, "de": nomes.get(m["session_id"], "")}
                      for m in r["mensagens"]]
    return r


@router.post("/sincronizar")
def sincronizar(t: Tela, request: Request):
    """Entra na conversa do dono e devolve o que esta tela ainda nao mostrou."""
    if not session_store.entrar(t.sessao, _nome_do_aparelho(request)):
        return {"fora": True}
    return _para_a_tela(t)


@router.post("/nova")
def nova(t: Tela):
    if not session_store.conversa_de(t.sessao):
        return {"fora": True}
    _nova(t.sessao, "Nova conversa")
    return _para_a_tela(Tela(sessao=t.sessao))
