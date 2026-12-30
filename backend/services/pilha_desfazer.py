"""As últimas ações que dá para desfazer, em memória (services/command_agent).

Cada Volta é um pedido do Senhor. O pedido feito por ferramentas pode ter várias
partes ("me lembra de X e adiciona a tarefa Y"); cada parte aponta para a sua
linha do histórico (features/actionlog), e por isso dá para desfazer só uma.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field

log = logging.getLogger("jarvis.desfazer")

MAX = 20
VALE_S = 1800                 # depois disso só desfaz se o Senhor insistir
CONFIRMA_S = 120              # "desfaz mesmo assim" vale para a recusa que acabou de sair

_pilha: list["Volta"] = []
_trava = threading.RLock()
_ligados: deque[int] = deque(maxlen=200)          # linhas do histórico que já têm dono
_recusada: tuple["Volta", int | None, float] | None = None


@dataclass(eq=False)
class Volta:
    d: dict                                       # {"tipo": ..., "dados": ...}
    ts: float
    registros: list[int | None] = field(default_factory=lambda: [None])
    assuntos: list[str] = field(default_factory=lambda: [""])
    direta: bool = False                          # veio de executar() sem passar por try_command()

    def velha(self) -> bool:
        return time.time() - self.ts > VALE_S

    def assunto(self, k: int | None = None) -> str:
        return "; ".join(a for a in (self.assuntos if k is None else [self.assuntos[k]]) if a)


def guardar(d: dict, assunto: str = "", direta: bool = False) -> Volta:
    with _trava:
        v = Volta(d, time.time(), [None], [assunto], direta)
        if d.get("tipo") == "ferramentas":
            v.registros, v.assuntos = _das_ferramentas(d["dados"])
        _pilha.append(v)
        del _pilha[:-MAX]
        return v


def limpar() -> None:
    global _recusada
    with _trava:
        _pilha.clear()
        _ligados.clear()
        _recusada = None


def ultima() -> Volta | None:
    with _trava:
        return _pilha[-1] if _pilha else None


def esquecer(d: dict) -> None:
    with _trava:
        _pilha[:] = [v for v in _pilha if v.d is not d]


def tirar(v: Volta, k: int | None = None) -> tuple[dict, list[int | None]] | None:
    """Tira da pilha o pedido inteiro ou só a parte k. None = outro já tirou."""
    with _trava:
        if v not in _pilha:
            return None
        if k is None or len(v.registros) == 1:
            _pilha.remove(v)
            return v.d, v.registros
        v.assuntos.pop(k)
        return {"tipo": "ferramentas", "dados": [v.d["dados"].pop(k)]}, [v.registros.pop(k)]


# ── Achar ────────────────────────────────────────────────────────────────────

def do_registro(rid: int) -> tuple[Volta, int] | None:
    with _trava:
        return next(((v, v.registros.index(rid)) for v in reversed(_pilha) if rid in v.registros), None)


def reversiveis() -> set[int]:
    """Linhas do histórico que ganham o botão Desfazer."""
    with _trava:
        return {r for v in _pilha if not v.velha() for r in v.registros if r}


_IGUAIS = {"lembretes": "lembrete", "alarme": "lembrete", "alarmes": "lembrete", "timer": "lembrete", "timers": "lembrete",
           "compromisso": "lembrete", "compromissos": "lembrete", "musicas": "musica", "playlist": "musica", "pausa": "musica",
           "som": "volume", "tarefas": "tarefa", "anotacao": "nota", "anotacoes": "nota", "notas": "nota", "fatos": "fato"}


def _palavras(texto: str) -> set[str]:
    from services.ferramentas import _norm
    return {_IGUAIS.get(w, w) for w in re.findall(r"\w+", _norm(texto))}


def achar(sobre: str) -> tuple[Volta, int] | None:
    """A ação mais recente que fala disso ("o lembrete", "a música")."""
    alvo = _palavras(sobre)
    with _trava:
        return next(((v, k) for v in reversed(_pilha) for k in reversed(range(len(v.assuntos)))
                     if alvo <= _palavras(v.assuntos[k])), None)


# ── Recusa por ser antiga: "desfaz mesmo assim" ──────────────────────────────

def recusar(v: Volta, k: int | None) -> None:
    global _recusada
    _recusada = (v, k, time.time())


def recusada() -> tuple[Volta, int | None] | None:
    global _recusada
    r, _recusada = _recusada, None
    return (r[0], r[1]) if r and time.time() - r[2] < CONFIRMA_S and r[0] in _pilha else None


# ── Ligar cada desfazer das ferramentas à sua linha do histórico ─────────────

ROTULOS = {"criar_lembretes": "lembrete", "cancelar_lembrete": "lembrete cancelado", "criar_tarefas": "tarefa",
           "tocar_musica": "música", "controlar_som": "volume", "guardar_fato": "fato", "anotar_projeto": "nota"}
_DO_PC = {"tocar": ("tocar_musica", "música"), "midia": ("controlar_som", "música"), "volume": ("controlar_som", "volume")}


def _valores(x) -> str:
    if isinstance(x, dict):
        return ", ".join(filter(None, (_valores(v) for v in x.values())))
    if isinstance(x, (list, tuple)):
        return "; ".join(filter(None, (_valores(v) for v in x)))
    return str(x) if x not in (None, "") else ""


def _das_ferramentas(voltas: list) -> tuple[list[int | None], list[str]]:
    """agir.py entrega só as funções de desfazer. Quem gravou no histórico foi
    ferramentas.executar, na mesma ordem: a função diz de que ferramenta veio."""
    # tocar/volume por ferramenta passam por executar(), que já tinha empilhado:
    # sem tirar, "desfaz de novo" desfaria duas vezes a mesma coisa
    diretas = [v.d["tipo"] for v in _pilha if v.direta]
    _pilha[:] = [v for v in _pilha if not v.direta]
    try:
        from features import actionlog
        from services.ferramentas import CATALOGO
        linhas = [r for r in actionlog.recent("friday", 60)
                  if r["ok"] and r["ts"] > time.time() - 600 and r["id"] not in _ligados and "via" not in r["detail"]]
        ferramenta = {f.funcao.__qualname__: n for n, f in CATALOGO.items()}
    except Exception as e:
        log.warning("[DESFAZER] sem ligação com o histórico: %s", e)
        linhas, ferramenta = [], {}
    regs: list[int | None] = []
    assuntos: list[str] = []
    for volta in reversed(voltas):
        dona = getattr(volta, "__qualname__", "").split(".<locals>")[0]
        nome, rotulo = _DO_PC.get(diretas.pop(), ("", "")) if dona == "_pc" and diretas else (ferramenta.get(dona, ""), "")
        linha = next((r for r in linhas if r["action"] == nome), None)
        if linha:
            linhas.remove(linha)
            _ligados.append(linha["id"])
        regs.insert(0, linha["id"] if linha else None)
        if linha and not rotulo and nome not in ROTULOS:        # extra: a frase que ela disse, nao o nome interno
            dito = re.split(r"(?<=[^\d\s])[.!](?:\s|$)|(?<=\d)[.!](?:\s|$)|\n", str(linha["detail"].get("resultado") or ""))[0].strip(" :")
            dito = re.sub(r",? senhor\b", "", dito)
            assuntos.insert(0, (dito[:1].lower() + dito[1:])[:160] or nome.replace("_", " "))
            continue
        resto = _valores(linha["detail"].get("argumentos")) if linha else ""
        rotulo = rotulo or ROTULOS.get(nome, nome.replace("_", " "))
        assuntos.insert(0, f"{rotulo}: {resto}"[:160] if resto else rotulo)
    return regs, assuntos
