"""
Comandos de voz e texto da v6.

Um so ponto de entrada, interceptar(texto), chamado pelos tres caminhos por
onde a fala chega ao backend: /ws/jarvis, /chat/stream e o pipeline de voz.
Se nenhuma flag estiver ligada, ou se a frase nao for um comando da v6, ele
devolve None e o fluxo da v5 segue intocado.

Para nao colidir com os gatilhos que ja existem:

  * casamento ANCORADO: a frase inteira tem que bater com o padrao (depois de
    tirar "jarvis," do inicio e a pontuacao do fim). O roteador da v5 casa
    trechos; aqui "que horas sao do meu timer" nao e "que horas sao".
  * o frontend da v5 (CMDS em app.js) intercepta por SUBSTRING antes de
    mandar ao backend: palavras como "fechar", "normal", "alerta" e
    "analise" nunca chegam aqui. RESERVADAS lista esses trechos; frases de
    exemplo e gatilhos de rotina que os contenham sao recusados (ha teste).
"""
from __future__ import annotations

import logging
import re
import unicodedata
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable

from . import enabled

from core.identidade import FRIDAY, chamado

log = logging.getLogger("jarvis.features.commands")

# Trechos que o CMDS do app.js captura por substring (cmd.includes(key)).
RESERVADAS: tuple[str, ...] = (
    "mostrar codigo", "show code", "mostrar mapa", "show map", "mostrar dados",
    "show data", "mostrar protocolos", "show protocols", "mostrar tudo", "show all",
    "fechar", "hide", "alerta", "alert", "normal", "analise", "analyze",
)

# Saudacoes que a v5 responde direto (agent_bridge, improvements). Rotina com
# esse gatilho exato tem prioridade quando existir; e um aviso, nao um bloqueio.
SAUDACOES_V5: tuple[str, ...] = ("oi", "ola", "bom dia", "boa tarde", "boa noite",
                                 "tudo bem", "beleza", "valeu")


@dataclass
class Resposta:
    texto: str                       # o que a Sexta-Feira fala/escreve
    ui: dict | None = None           # comando para a interface (via /ws/v6)
    comando: str = ""                # nome do comando que atendeu


Handler = Callable[[re.Match, str], Resposta]


@dataclass
class Comando:
    nome: str
    flag: str
    padroes: list[re.Pattern]
    handler: Handler
    exemplos: list[str] = field(default_factory=list)


_REGISTRO: list[Comando] = []
# fontes dinamicas (ex.: gatilhos de rotina guardados no banco)
_DINAMICOS: list[tuple[str, Callable[[str], Resposta | None]]] = []


def _sem_acento(c: str) -> str:
    b = "".join(x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x))
    return b if len(b) == 1 else c  # mantem 1 caractere por caractere


def _sub2(pattern: str, repl: str, a: str, b: str) -> tuple[str, str]:
    """re.sub em a (sem acento) aplicando os mesmos cortes em b (original)."""
    oa, ob, last = [], [], 0
    for m in re.finditer(pattern, a):
        oa += [a[last:m.start()], repl]
        ob += [b[last:m.start()], repl]
        last = m.end()
    oa.append(a[last:])
    ob.append(b[last:])
    return "".join(oa), "".join(ob)


def _lower1(c: str) -> str:
    low = c.lower()
    return low if len(low) == 1 else c


def normalizar_par(texto: str) -> tuple[str, str]:
    """
    (frase normalizada, mesma frase como o usuario escreveu: acentos e
    maiusculas). As duas tem o mesmo tamanho, entao um trecho casado na
    primeira (m.span) recorta o original na segunda.
    """
    orig = chamado((texto or "").strip())
    t = "".join(_sem_acento(_lower1(c)) for c in orig)
    t, orig = _sub2(rf"^(?:hey|ei|oi|ok)?\s*(?:{FRIDAY}|jarvis)\b[\s,:!.-]*", "", t, orig)
    t, orig = _sub2(r"[\s.!?;,]+$", "", t, orig)
    t, orig = _sub2(r"[,;!?]\s+", " ", t, orig)  # "bom dia, jarvis" (mas "1,5 minutos" fica)
    t, orig = _sub2(r"\s+", " ", t, orig)
    return t, orig


def normalizar(texto: str) -> str:
    """minusculas, sem acento, sem 'jarvis,' no inicio, sem pontuacao final."""
    return normalizar_par(texto)[0]


def chave(texto: str) -> str:
    """Para comparar nomes sem ligar para acento e maiusculas."""
    return "".join(_sem_acento(c) for c in (texto or "").casefold()).strip()


_original: ContextVar[str] = ContextVar("frase_original", default="")


def original(m: re.Match, grupo: int = 1) -> str:
    """Trecho do grupo como o usuario falou/digitou (acentos e maiusculas)."""
    acc = _original.get()
    ini, fim = m.span(grupo)
    if ini < 0:
        return ""
    if len(acc) == len(m.string):
        return acc[ini:fim]
    return m.group(grupo)


def colide_com_v5(frase: str) -> str | None:
    """Devolve o trecho reservado que a frase contem, ou None."""
    f = normalizar(frase)
    for r in RESERVADAS:
        if r in f:
            return r
    return None


def comando(nome: str, flag: str, padroes: list[str], exemplos: list[str]) -> Callable[[Handler], Handler]:
    """Registra um comando. Padroes sao regex aplicadas a frase normalizada."""
    def deco(fn: Handler) -> Handler:
        for ex in exemplos:
            hit = colide_com_v5(ex)
            if hit:
                raise ValueError(f"exemplo {ex!r} contem {hit!r}, capturado pelo app.js da v5")
        _REGISTRO[:] = [c for c in _REGISTRO if c.nome != nome]
        _REGISTRO.append(Comando(nome, flag, [re.compile(p) for p in padroes], fn, exemplos))
        return fn
    return deco


def dinamico(flag: str, fn: Callable[[str], Resposta | None]) -> None:
    """Fonte de comandos que nao cabem em regex fixa (rotinas do usuario)."""
    if all(f is not fn for _, f in _DINAMICOS):
        _DINAMICOS.append((flag, fn))


def registrados() -> list[Comando]:
    return list(_REGISTRO)


def interceptar(texto: str, pular: frozenset[str] = frozenset()) -> Resposta | None:
    """Resposta da v6 para a frase, ou None para seguir o fluxo da v5. Os
    comandos em `pular` nem chegam a rodar."""
    if not texto or len(texto) > 300:
        return None
    frase, acentuada = normalizar_par(texto)
    if not frase:
        return None
    _original.set(acentuada)

    for flag, fn in _DINAMICOS:          # rotinas primeiro: o usuario escolheu
        if not enabled(flag):
            continue
        try:
            r = fn(frase)
        except Exception as exc:
            log.warning("[V6-CMD] fonte dinamica falhou: %s", exc)
            r = None
        if r is not None:
            return r

    for cmd in _REGISTRO:
        if cmd.nome in pular or not enabled(cmd.flag):
            continue
        for pad in cmd.padroes:
            m = pad.fullmatch(frase)
            if m:
                try:
                    r = cmd.handler(m, frase)
                except Exception as exc:
                    log.warning("[V6-CMD] %s falhou: %s", cmd.nome, exc)
                    r = Resposta(f"Nao consegui executar {cmd.nome}, senhor.")
                r.comando = r.comando or cmd.nome
                log.info("[V6-CMD] %r -> %s", frase, cmd.nome)
                return r
    return None


def entregar(resposta: Resposta) -> None:
    """Manda o pedaco de UI (se houver) para a interface pelo /ws/v6."""
    if resposta.ui:
        try:
            from .hub import hub
            hub.publish_threadsafe("ui", resposta.ui.get("type", "ui"), resposta.ui)
        except Exception as exc:
            log.debug("[V6-CMD] ui nao entregue: %s", exc)


# Comandos que os pontos de entrada deixam para o entendedor da Sexta-Feira
# (services.command_agent): os lembretes de la mandam push para o celular e
# entram na rotina de bom dia. Pela pagina de Lembretes a v6 continua igual.
# Eles sao pulados ANTES de rodar: descartar so a resposta criava dois lembretes.
CEDIDOS = frozenset({"lembrete_em", "lembrete_as"})


def tentar(texto: str, ui: bool = True) -> str | None:
    """
    Atalho para os pontos de entrada: intercepta, entrega a UI e devolve o
    texto da resposta (ou None para seguir o fluxo normal). Roda ANTES do
    command_agent: as frases da v6 sao exatas, e la "abrir o globo" virava
    "abrir aplicativo globo". Sincrono; em codigo assincrono use asyncio.to_thread.
    """
    r = interceptar(texto, pular=CEDIDOS)
    if r is None:
        return None
    if ui:   # ui=False: sessao de prova, a tela de quem esta usando fica onde esta
        entregar(r)
    return r.texto
