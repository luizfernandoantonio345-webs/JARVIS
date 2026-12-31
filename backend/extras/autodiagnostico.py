"""Autodiagnostico: ela percebe sozinha o que esta com defeito nela, e avisa.

    "você está bem?"   "se diagnostica"   "o que está com defeito?"
    "por que você está lenta?"   "que versão você está rodando?"

As checagens estao em _autodiagnostico/. Aqui ficam a ronda (a cada 2 min), a educacao
do aviso e as respostas. A ronda so le; sozinha ela conserta apenas o que volta atras
(testar a voz de novo, limpar audio velho dela, janela parada se recarrega). O resto pede
o "sim" ou mostra o comando. Nunca mata processo nem reinicia servico.
JARVIS_AUTODIAGNOSTICO=0 desliga.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

import extras
from extras import so_deste_pc
from extras._autodiagnostico import checagens, janelas, lentidao, versao
from extras._autodiagnostico.base import ERRO, OK, examinar
from services.ferramentas import Resultado as Feito, _norm, ferramenta

log = logging.getLogger("jarvis.autodiagnostico")

NOME = "autodiagnostico"
PASSO = "Me examinando"
router = APIRouter()

RONDA_S = 120
RODADAS = 2
ENTRE_AVISOS_S = 6 * 3600
FRESCO_S = 10

_agora = time.time
_ultimo: dict = {"em": 0.0, "itens": []}
_trava = threading.Lock()


def ligado() -> bool:
    return os.getenv("JARVIS_AUTODIAGNOSTICO", "1").strip().lower() not in ("0", "false", "off", "nao", "não")


def rodada() -> list[dict]:
    """Roda todas as checagens; quem chega junto aproveita a mesma."""
    with _trava:
        if time.monotonic() - _ultimo["em"] > FRESCO_S or not _ultimo["itens"]:
            itens = examinar(checagens.TODAS)
            _ultimo.update(em=time.monotonic(), itens=itens)
        return _ultimo["itens"]


# ── Avisar sem incomodar ─────────────────────────────────────────────────────

_contas: dict[str, list[int]] = {}               # nome -> [rodadas ruins, rodadas boas] seguidas


def _arquivo():
    return extras.pasta_dados() / "autodiagnostico.json"


def _memoria() -> dict:
    """{nome: {"aberto": bool, "avisado": ts}}; no disco, para reiniciar nao repetir o aviso."""
    try:
        d = json.loads(_arquivo().read_text(encoding="utf-8"))
        return {k: v for k, v in d.items() if isinstance(v, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def _hora_ruim(agora: float) -> bool:
    """De noite, em silencio pedido ou no meio de uma conversa: espera a proxima ronda."""
    from extras import iniciativa, tom
    return (time.localtime(agora).tm_hour < 7 or iniciativa._silencio(agora) or tom.silencioso()
            or iniciativa._ocupado(agora))


def _de_outro(nome: str) -> bool:
    from extras import iniciativa
    return nome == "disco" and iniciativa.ligado()       # ela ja avisa do disco, com oferta


def avisar_mudancas(itens: list[dict], agora: float | None = None) -> str | None:
    """Fala so do que quebrou e continuou quebrado, e de quando voltou."""
    agora = agora or _agora()
    mem = _memoria()
    quebrou, voltou = [], []
    for i in itens:
        if i["incerto"] or _de_outro(i["nome"]):
            continue
        ruins, bons = _contas.get(i["nome"], [0, 0])
        ruins, bons = (ruins + 1, 0) if i["estado"] == ERRO else (0, bons + 1)
        _contas[i["nome"]] = [ruins, bons]
        m = mem.get(i["nome"], {})
        if ruins >= RODADAS and not m.get("aberto") and agora - m.get("avisado", 0) >= ENTRE_AVISOS_S:
            quebrou.append(i)
        elif bons >= RODADAS and m.get("aberto"):
            voltou.append(i)
    if not (quebrou or voltou) or _hora_ruim(agora):
        return None
    volta = {c.nome: c.voltou for c in checagens.TODAS}
    frases = []
    if quebrou:
        frases.append("Senhor, percebi um problema em mim: " + " Também: ".join(
            i["significa"] + (" O conserto está na tela, em Serviços." if "`" in i["conserto"] else f" {i['conserto']}")
            for i in quebrou))
    if voltou:
        frases.append("Já se resolveu, senhor: " + "; ".join(volta[i["nome"]] for i in voltou) + ".")
    texto = " ".join(frases)
    if not extras.avisar(texto):
        return None
    for i in quebrou:
        mem[i["nome"]] = {"aberto": True, "avisado": agora}
    for i in voltou:
        mem[i["nome"]]["aberto"] = False
    _arquivo().write_text(json.dumps(mem), encoding="utf-8")
    return texto


def ronda() -> str | None:
    checagens.refazer_voz()
    itens = rodada()
    if any(i["nome"] == "disco" and i["estado"] == ERRO for i in itens) and (n := checagens.limpar_cache()):
        log.info("[DIAG] disco cheio: apaguei %d KB de audio velho meu", n // 1024)
    return avisar_mudancas(itens)


async def laco() -> None:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return
    await asyncio.sleep(180)                     # modelo, voz e microfone ainda estao subindo
    while True:
        try:
            await asyncio.to_thread(ronda)
        except Exception as e:
            log.warning("[DIAG] ronda: %s", e)
        await asyncio.sleep(RONDA_S)


# ── Consertos com o "sim" ────────────────────────────────────────────────────

_OFERTAS = {"modelo": "Quer que eu recarregue o modelo agora, senhor?",
            "janelas": "Quer que eu recarregue as janelas deste PC, senhor?"}


@ferramenta("consertar_friday", "Conserta algo na própria Sexta-Feira: recarregar o modelo ou as janelas.",
            {"conserto": {"type": "string", "enum": list(_OFERTAS)}}, acao=True, rotulo="Consertando",
            obrigatorios=("conserto",), quando=r"\bse consert\w+|\bconserta (?:voce|a friday)\b", confirma=True)
def consertar(conserto: str) -> Feito:
    if conserto == "janelas":
        n = janelas.pedir_recarga()
        if not n:
            return Feito(False, "Nenhuma janela deste PC me responde: recarregue com Ctrl+Shift+R, senhor.")
        return Feito(True, "Pedi para " + ("a janela" if n == 1 else f"as {n} janelas") + " recarregar. Leva até um minuto, senhor.")
    if conserto == "modelo":
        from ai.client import carregar_modelo_sync
        from routes.saude import modelo_carregado
        carregar_modelo_sync()
        try:
            modelo, gpu = modelo_carregado()
        except Exception:
            return Feito(False, "O Ollama não responde, senhor. Rode: `systemctl status ollama`.")
        if gpu is None:
            return Feito(False, f"Tentei, mas o {modelo} não carregou, senhor.")
        return Feito(True, f"{modelo} carregado, com {gpu}% na placa de vídeo, senhor.")
    return Feito(False, f"Não sei consertar “{conserto}”.")


# ── Conversa ─────────────────────────────────────────────────────────────────

_VC = r"(?:voce|vc)"
_ESTA = r"(?:esta|ta|anda)"
_FIM = r"(?: (?:hoje|agora|mesmo|mesma|friday|senhora|por favor))*"
_EXAME = re.compile(
    rf"(?:(?:e )?{_VC} {_ESTA} (?:bem|ok|funcionando(?: bem| direito)?|com (?:algum )?(?:problema|defeito))"
    rf"|(?:{_ESTA} )?tudo (?:bem|certo|ok) com {_VC}"
    rf"|(?:se |auto ?)(?:diagnostic\w+|examin\w+)(?: {_VC})?"
    rf"|(?:pode )?se (?:diagnosticar|examinar|verificar|verifica)"
    rf"|(?:faz|faca|fazer|roda|rode|rodar) (?:um |o |seu )?(?:auto ?diagnostico|diagnostico (?:seu|geral|completo|de {_VC}))"
    rf"|(?:(?:tem|ha) )?(?:algo|alguma coisa) (?:errad[oa]|quebrad[oa]|com defeito) (?:com|em) {_VC}"
    rf"|(?:tem|ha) (?:algo|alguma coisa) (?:errad[oa]|quebrad[oa]|com defeito) (?:com|em) {_VC}){_FIM}")
_DEFEITO = re.compile(
    rf"o que (?:e que )?(?:esta|ta|tem) (?:com defeito|(?:com (?:defeito|problema)|quebrado|errado|ruim|falhando|dando erro) (?:em|com) {_VC}){_FIM}"
    rf"|qual (?:e )?o seu (?:defeito|problema){_FIM}|se consert(?:a|e|ar){_FIM}")
_LENTA = re.compile(
    rf"(?:(?:por ?que|pq) (?:e que )?)?{_VC} {_ESTA} (?:tao |meio |muito |mais |bem )?(?:lent[ao]|devagar|demorando)"
    rf"(?: (?:tanto|demais|assim|(?:para|pra) (?:responder|falar)))*{_FIM}"
    rf"|(?:por ?que|pq) (?:e que )?{_VC} demora tanto(?: (?:para|pra) (?:responder|falar))?{_FIM}"
    rf"|(?:por ?que|pq) (?:{_ESTA} )?(?:demorando|demora) tanto (?:para|pra) (?:responder|falar){_FIM}")
_VERSAO = re.compile(
    rf"(?:que|qual) (?:a )?(?:sua )?versao (?:e que )?{_VC} {_ESTA} (?:rodando|usando)"
    rf"|{_VC} {_ESTA} na versao (?:nova|mais nova|mais recente|certa|atual)"
    rf"|de (?:onde|que pasta|qual pasta) {_VC} {_ESTA} rodando|tem versao nova (?:sua|no disco)")


def _qual(pergunta: str) -> str:
    if len(pergunta) > 100:
        return ""
    from services import agir
    t = re.sub(r"[,.!?]+", " ", agir._sem_nome(_norm(pergunta)))
    t = re.sub(r"\s+", " ", t).strip()
    for nome, rx in (("exame", _EXAME), ("defeito", _DEFEITO), ("lenta", _LENTA), ("versao", _VERSAO)):
        if rx.fullmatch(t):
            return nome
    return ""


def serve(pergunta: str, sessao: str) -> bool:
    return bool(_qual(pergunta))


_ESTADO = {"ok": "OK", "atencao": "Atenção", "erro": "Erro"}


def _linha(i: dict) -> str:
    return f"- **{i['rotulo']}** ({_ESTADO[i['estado']]}): {i['significa']}" + (f" {i['conserto']}" if i["conserto"] else "")


def _falado(i: dict) -> str:
    return re.sub(r"\s*\([^)]*\)|`", "", i["significa"])


def _exame(so_defeitos: bool) -> tuple[str, str, str]:
    """(card, fala, conserto a oferecer)"""
    itens = sorted(rodada(), key=lambda i: ("erro", "atencao", "ok").index(i["estado"]))
    ruins = [i for i in itens if i["estado"] != OK]
    graves = [i for i in ruins if i["estado"] == ERRO]
    if not ruins:
        cab = fala = f"Estou bem, senhor. As {len(itens)} checagens passaram." if not so_defeitos else (
            f"Nada com defeito, senhor. As {len(itens)} checagens passaram.")
    else:
        n = len(graves) or len(ruins)
        cab = (f"Achei {n} problema{'s' if n > 1 else ''}, senhor." if graves else
               f"Funcionando, senhor, com {n} ponto{'s' if n > 1 else ''} de atenção.")
        fala = f"{cab} {' '.join(_falado(i)[:1].upper() + _falado(i)[1:] for i in (graves or ruins)[:2])}"
        fala += " O resto está na tela." if len(ruins) > 2 else ""
    lista = ruins if so_defeitos else itens
    return "\n\n".join(x for x in (cab, "\n".join(map(_linha, lista))) if x), fala, next((i["oferta"] for i in ruins if i["oferta"]), "")


def _versao_texto() -> tuple[str, str]:
    e, r = versao.estado(), versao.checar()
    quando = time.strftime("%d/%m às %H:%M", time.localtime(e["desde"]))
    card = f"Rodo de `{e['pasta']}` desde {quando}" + (f", versão {e['commit_rodando']}" if e["commit_rodando"] else "") + ", senhor."
    if r.estado == OK:
        return card + " É a mesma que está no disco.", "Estou na versão que está no disco, senhor."
    return f"{card}\n\nTem versão nova no disco. {r.conserto}", "Tem versão nova no disco, senhor: me reinicie. O comando está na tela."


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    qual = _qual(pergunta)
    if qual == "lenta":
        return lentidao.relato(lentidao.medir())
    if qual == "versao":
        return _versao_texto()
    if not qual:
        return None
    card, fala, oferta = _exame(qual == "defeito")
    if oferta and not (sessao or "").startswith("prova-"):
        q, _ = extras.confirmar(sessao, "consertar_friday", {"conserto": oferta}, _OFERTAS[oferta])
        card, fala = f"{card}\n\n{q}", f"{fala} {q}"
    return card, fala


# ── Tela ─────────────────────────────────────────────────────────────────────

def itens_de_saude() -> list[dict]:
    """Para o painel Servicos: o ultimo resultado, sem medir de novo."""
    itens = _ultimo["itens"]
    if not itens:
        return [{"nome": "Autodiagnóstico", "ok": True, "detalhe": "primeira ronda ainda não rodou"}]
    ruins = [i for i in itens if i["estado"] != OK]
    # modelo, placa e voz ja tem linha propria no painel
    return [{"nome": "Autodiagnóstico", "ok": not any(i["estado"] == ERRO for i in ruins),
             "detalhe": f"{len(itens) - len(ruins)} de {len(itens)} checagens em ordem"}] + [
        {"nome": i["rotulo"], "ok": i["estado"] != ERRO, "detalhe": f"{i['significa']} {i['conserto']}".strip()}
        for i in ruins if i["nome"] not in ("modelo", "gpu", "voz")]


@router.get("", dependencies=[Depends(so_deste_pc)])
def rota() -> dict:
    itens = rodada()
    return {"ok": all(i["estado"] != ERRO for i in itens), "itens": itens, "versao": versao.estado(),
            "janelas": [{k: j[k] for k in ("endereco", "pc", "ws", "mic", "velhos")} for j in janelas.vivas()]}


class Batida(BaseModel):
    id: str = Field(pattern=r"^[\w-]{6,40}$")
    endereco: str = Field("", max_length=100)
    ws: bool = False
    mic: bool = False
    bloqueada: bool = False
    rosto: dict[str, float] | None = None           # {fps, pior}: quadros por segundo e a maior parada (ms)
    versoes: list[str] = Field(default_factory=list, max_length=80)
    falas: list[tuple[float, float]] = Field(default_factory=list, max_length=10)     # ha quantos ms: inicio e fim


@router.post("/janela")
def rota_janela(b: Batida, request: Request) -> dict:
    """Sem so_deste_pc: o celular tambem precisa saber que a tela dele envelheceu."""
    return janelas.batida(b.model_dump(), request.client.host if request.client else "")
