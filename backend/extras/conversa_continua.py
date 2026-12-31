"""Conversa contínua: depois de uma resposta falada, a próxima frase vale sem "Sexta-Feira".

Conversa guarda QUANDO a frase sem o nome vale (a janela); dirigida() decide SE a
frase é com ela. Quem ouve é a escuta do PC (voice_v2/escuta_local); a janela
principal só avisa quando a voz terminou de verdade (POST evento). No celular quem
ouve é a própria página, que usa a mesma dirigida() pelo /voice/transcribe.

A janela nunca abre sozinha: precisa do fim de uma resposta a um pedido falado (ou
de um aviso que terminou em pergunta). Na dúvida entre a TV e o Senhor, ela se cala.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time

from fastapi import APIRouter, Depends
from pydantic import BaseModel

import extras
from extras import so_deste_pc

log = logging.getLogger("jarvis.extras.conversa_continua")
router = APIRouter()

TETO_S = 120.0          # sem dizer "Sexta-Feira" de novo
MODO_S = 300.0          # "modo conversa": calado por tanto tempo, ela sai
FOLGA_S = 0.2           # depois do aviso de fim da voz
GRAVANDO_S = 30.0       # a tela gravava e nunca avisou que parou (janela fechada)
CONF_MIN = 0.6          # mais exigente que com o nome (0,5)
MAX_PALAVRAS = 25


def janela_s() -> float:
    """Segundos para falar sem o nome. 0 = desligado."""
    if not any(extras.nome(m) == "conversa_continua" for m in extras.modulos()):
        return 0.0
    try:
        return min(30.0, max(0.0, float(os.getenv("JARVIS_CONVERSA_S", "").replace(",", ".") or 8)))
    except ValueError:
        return 8.0


def _som() -> bool:
    return os.getenv("JARVIS_CONVERSA_SOM", "0").strip().lower() in ("1", "on", "sim", "true")


# ── A janela ─────────────────────────────────────────────────────────────────

class Conversa:
    """Usada pela thread das rotas e pelo laço da escuta: uma trava só."""

    def __init__(self):
        self._trava = threading.RLock()
        self.desde = self.ate = 0.0      # a fala precisa COMEÇAR aqui dentro
        self.nome_em = 0.0               # último "Sexta-Feira" (ou botão do microfone)
        self.modo = False
        self.encerrada = False           # disse "obrigado": a resposta a isso não reabre
        self.gravando_ate = 0.0          # a tela está com o microfone
        self.sessao = ""                 # conversa da janela principal deste PC

    def chamou(self) -> None:
        with self._trava:
            self.nome_em, self.encerrada, self.gravando_ate = time.time(), False, 0.0

    def _vencer(self, agora: float) -> None:
        if self.modo and agora > self.ate:
            self.modo = False

    def abrir(self, pergunta: bool = False) -> None:
        """A voz dela acabou agora. pergunta: aviso espontâneo que espera resposta."""
        with self._trava:
            agora, dura = time.time(), janela_s()
            self._vencer(agora)
            if pergunta and dura:
                self.nome_em, self.encerrada = agora, False
            self.gravando_ate = 0.0
            if not dura or self.encerrada or not (self.modo or agora - self.nome_em <= TETO_S):
                self.desde = self.ate = 0.0
                return
            self.desde = agora + FOLGA_S
            self.ate = agora + MODO_S if self.modo else self.desde + dura

    def entregou(self) -> None:
        """Um pedido saiu: a janela só volta com o fim da resposta. No modo conversa
        ela segue aberta, porque nem todo pedido tem resposta falada."""
        with self._trava:
            agora = time.time()
            self._vencer(agora)
            if self.modo:
                self.desde, self.ate = agora, agora + MODO_S
            else:
                self.desde = self.ate = 0.0

    def tela_ouve(self) -> None:
        """A tela vai gravar (botão ou resposta a uma pergunta): a mesma fala não
        pode valer nos dois lugares."""
        with self._trava:
            self.gravando_ate = time.time() + GRAVANDO_S
            if not self.modo:
                self.desde = self.ate = 0.0

    def tela_parou(self) -> None:
        with self._trava:
            self.gravando_ate = 0.0
            if self.modo:
                self.desde = time.time()      # o que ela gravou não conta de novo

    def encerrar(self) -> None:
        with self._trava:
            self.desde = self.ate = 0.0
            self.modo, self.encerrada = False, True

    def mudar_modo(self, ligar: bool) -> None:
        with self._trava:
            if not ligar:
                return self.encerrar()
            agora = time.time()
            self.modo, self.encerrada, self.nome_em = True, False, agora
            self.desde, self.ate = agora, agora + MODO_S

    def vale(self, inicio: float) -> bool:
        """Uma fala que começou em `inicio` dispensa o nome?"""
        with self._trava:
            return time.time() >= self.gravando_ate and self.desde <= inicio <= self.ate and self.desde > 0

    def estado(self) -> dict:
        with self._trava:
            agora = time.time()
            self._vencer(agora)
            resta = self.ate - agora if self.desde and agora >= self.gravando_ate else 0
            return {"aberta": resta > 0, "restante_ms": max(0, int(resta * 1000)), "modo": self.modo,
                    "segundos": janela_s(), "teto_s": TETO_S, "som": _som()}


def _conversa() -> Conversa | None:
    from voice_v2.escuta_local import instancia
    e = instancia()
    return e.conversa if e else None


# ── É com ela? ───────────────────────────────────────────────────────────────

def _norm(texto: str) -> str:
    from services import agir
    t = re.sub(r"[^\w\s]+", " ", agir._norm(texto))
    return re.sub(r"^(?:(?:ei|ok|oi|hey) )?(?:friday|jarvis)\b", "", re.sub(r"\s+", " ", t).strip()).strip()


_FIM = re.compile(
    r"^(?:(?:ok|ta|ta bom|ta certo|certo|beleza|perfeito|otimo|entendi|nao|e|muito|era|por enquanto) )*"
    r"(?:(?:muito )?obrigad[oa]|valeu|brigad[oa]|(?:e |era )?(?:so|somente) isso(?: mesmo)?|isso e tudo|nada mais|mais nada|"
    r"tchau|ate (?:mais|logo|amanha|depois)|par[ae]|parar|chega|silencio|stop|pode (?:parar|descansar)|"
    r"cala a boca)"
    r"(?: (?:muito obrigad[oa]|obrigad[oa]|valeu|tchau|boa noite|por enquanto|por hoje|so isso|friday|jarvis))*$")

_MODO_LIGA = re.compile(
    r"^(?:por favor )?(?:(?:pode )?(?:fica|ficar|fique|entra|entrar|entre|continua|continue) (?:n?o|em)|"
    r"(?:ativa|ative|ativar|liga|ligue|ligar|inicia|inicie|iniciar)(?: o)?) modo (?:de )?conversa(?: continua)?(?: por favor)?$")
_MODO_SAI = re.compile(
    r"^(?:por favor )?(?:(?:pode )?(?:sai|sair|saia) (?:do|desse|deste)|"
    r"(?:desativa|desative|desativar|desliga|desligue|desligar|encerra|encerre|encerrar|para|pare|termina|fecha)(?: com)?(?: o)?) "
    r"modo (?:de )?conversa(?: continua)?(?: por favor)?$")

# Falando com outra pessoa, com o publico da TV, ou comentando o que ela disse.
_OUTROS = re.compile(
    r"^(?:ele|ela|eles|elas|a gente|o cara|viu|olha so|e ai|eai|alo|oi|ola|bom dia|boa tarde|boa noite|"
    r"mae|pai|filh[oa]|amor|vo|vovo|cade|vamos|bora|ja (?:jantou|almocou|comeu|tomou|foi|chegou))\b"
    r"|\b(?:pessoal|galera|gente|telespectador\w*|senhoras e senhores|a todos|para todos|inscrev\w+|no canal|link na|"
    r"patrocin\w+|voces|(?:ele|ela|friday) (?:falou|disse|respondeu)|(?:meu|minha) (?:amor|filh[oa]|querid[oa]))\b"
    r"|\b(?:mae|pai|filh[oa]|amor|cara|mano|vei|menin[oa]|querid[oa])$")
# Aprova ação que não tem volta: só com o nome (ver _respostaFaladaAConfirmacao no app.js).
_AUTORIZA = re.compile(r"\b(?:autoriz|confirm|pode executar)")
_TERCEIRO = re.compile(r"^(?:mas |e |que )?(?:ele|ela|eles|elas|o \w+|a \w+|os \w+|as \w+) (?:e|foi|era|disse|falou|mandou|pediu|vai|tem|esta|ta)\b")
_INTERROGA = re.compile(
    r"^(?:e |mas |entao |agora |e se )?(?:o que|que (?:horas?|dia|tipo|mais)|qua(?:l|is)|quem|quando|onde|como|por ?que|pra que|"
    r"quant[oa]s?|sera que|tem como|da (?:pra|para)|e se|(?:voce|vc) (?:sabe|pode|consegue|acha|recomenda|conhece|lembra))\b")
_CERTA = re.compile(r"^(?:e )?(?:o que (?:e|sao|significa)|qua(?:l|is)(?: e| sao)|quanto (?:e|custa|esta|ta|da)|que horas|que dia)\b")
_PEDIDO = re.compile(
    r"^(?:entao |agora |e )?(?:me |pode me |voce pode )?(?:explica|explique|conta|conte|fala (?:mais|sobre|de novo)|fale (?:mais|sobre)|"
    r"diz|diga|mostra|mostre|resume|resuma|detalha|detalhe|repete|repita|traduz|traduza|pesquisa|pesquise|compara|compare|"
    r"calcula|calcule|ajuda|ajude|da (?:um|mais|outro) exemplo|escreve|escreva)\b")
_CONTINUA = re.compile(
    r"^(?:(?:[oa] |quero [oa] |prefiro [oa] )(?:primeir[oa]|segund[oa]|terceir[oa]|ultim[oa]|outr[oa])|mais (?:um|uma|detalhes|alto|baixo|devagar)|"
    r"de novo|outra vez|outr[oa]|na verdade|nao (?:eu )?(?:quis dizer|falei|disse|era isso)|e (?:amanha|hoje|ontem|depois|agora|"
    r"(?:em|no|na|do|da|de|pra|para) \w+))\b")
_REFERE = re.compile(r"\b(?:isso|disso|nisso|desse|dessa|deste|desta|nesse|nessa|voce|quero|queria|preciso|prefiro)\b")
_COMUNS = frozenset("para como mais isso esta esse essa este senhor quando onde porque voce pode aqui agora hoje "
                    "muito tudo todo toda entao sobre quer fazer ainda depois".split())


def encerra(texto: str) -> bool:
    return bool(_FIM.match(_norm(texto)))


def recusa(texto: str, ultima: str) -> bool:
    """"Não, obrigado" a uma pergunta dela encerra, mas também é a resposta."""
    return ultima.rstrip().endswith("?") and _norm(texto).startswith("nao")


def _assunto(t: str) -> set[str]:
    return {w for w in t.split() if len(w) >= 4 and w not in _COMUNS}


def dirigida(texto: str, ultima: str = "") -> bool:
    """A frase sem o nome é com ela? `ultima`: o que ela acabou de falar."""
    from extras import escuta_melhor
    t = _norm(texto)
    ps = t.split()
    if not ps or len(ps) > MAX_PALAVRAS or _AUTORIZA.search(t):
        return False
    if _MODO_LIGA.match(t) or _MODO_SAI.match(t):
        return True
    if _OUTROS.search(t) or _TERCEIRO.match(t):
        return False
    if ultima.rstrip().endswith("?") and len(ps) <= 8:      # ela perguntou: resposta curta serve
        return True
    if escuta_melhor.e_acao(texto) or _PEDIDO.match(t) or _CERTA.match(t):
        return True
    pergunta = texto.rstrip().endswith("?")
    if pergunta and _INTERROGA.match(t):
        return True
    if _CONTINUA.match(t) and len(ps) <= (10 if pergunta else 6):
        return True
    comuns = len(_assunto(t) & _assunto(_norm(ultima)))     # volta ao assunto dela
    return len(ps) <= 12 and (comuns >= 2 or comuns == 1 and (pergunta or bool(_REFERE.search(t))))


# ── "Fica no modo conversa" ──────────────────────────────────────────────────

def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) > 80 or "conversa" not in pergunta.lower():
        return None
    t = _norm(pergunta)
    ligar = bool(_MODO_LIGA.match(t))
    if not ligar and not _MODO_SAI.match(t):
        return None
    c = _conversa()
    if c is None:
        return ("A escuta deste PC está desligada, senhor. O modo conversa depende dela.",) * 2
    if sessao not in ("voz_local", c.sessao):               # o celular nao abre o microfone do PC
        return ("O modo conversa funciona só pela janela do PC, senhor.",) * 2
    if not ligar:
        c.mudar_modo(False)
        return ("Saí do modo conversa. É só me chamar, senhor.",) * 2
    if not janela_s():
        return ("A conversa contínua está desligada (JARVIS_CONVERSA_S=0 no .env), senhor.",) * 2
    c.mudar_modo(True)
    return ("**Modo conversa ligado.** Pode falar sem dizer “Sexta-Feira”. Para encerrar: “sai do modo conversa”, "
            "“obrigado” ou 5 minutos em silêncio."), "Modo conversa ligado. Pode falar sem me chamar, senhor."


# ── Avisos da janela principal ───────────────────────────────────────────────

class Evento(BaseModel):
    evento: str
    sessao: str = ""
    texto: str = ""          # o que o Senhor disse pelo microfone da tela


@router.post("/evento", dependencies=[Depends(so_deste_pc)])
def evento(e: Evento) -> dict:
    c = _conversa()
    if c is None:
        return {**Conversa().estado(), "escuta": False}
    if e.sessao:
        c.sessao = e.sessao[:80]
    acao = {"abrir": c.abrir, "pergunta": lambda: c.abrir(pergunta=True), "chamou": c.chamou,
            "tela_ouve": c.tela_ouve, "tela_parou": c.tela_parou}.get(e.evento)
    if acao:
        acao()
    if e.texto and encerra(e.texto):
        c.encerrar()
    return {**c.estado(), "escuta": True}


@router.get("/estado")
def estado() -> dict:
    """Só tempos e se está aberta: o celular lê daqui a duração da janela."""
    c = _conversa()
    return {**(c or Conversa()).estado(), "escuta": c is not None}
