"""Quem executa as tarefas longas: fila, progresso, cancelamento e aviso no fim.

A base e a fila que ja existia (services/fila_tarefas.py): mesma tabela, mesmos estados e
mesma marca de "interrompida por reinicio"; o que roda aqui aparece em GET /tasks
e o DELETE de la tambem cancela. O que ela nao tinha, e esta aqui, e o executor:
o antigo roda dentro do laco do servidor, so com cinco tipos fixos, e "cancelar"
nao parava o trabalho. O construtor nao serve de base (uma trava, sem estado),
mas usa a mesma GPU, entao a tarefa espera por ele.
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
from typing import Any, Callable

import extras

log = logging.getLogger("jarvis.segundo_plano")

TIPO = "segundo_plano"
LIMITE = {"pesada": 1, "leve": 3}
MAX_ESPERANDO = 10
FOLGA_S = 60              # funcao presa (sem relatar) depois do prazo: a fila segue sem ela
CONVERSA_S = 40           # conversa sem o "depois" (janela fechada no meio) deixa de contar
PASSO_S = 0.2

_trava = threading.RLock()
_filas: dict[str, queue.Queue] = {k: queue.Queue() for k in LIMITE}
_operarios = dict.fromkeys(LIMITE, 0)
_vivas: dict[str, "Tarefa"] = {}
_conversas: dict[str, float] = {}


class Cancelada(Exception):
    """O Senhor cancelou: a funcao para no proximo relatar()/ceder()."""


class Falha(Exception):
    """Nao deu certo; a mensagem e o motivo dito ao Senhor."""


class FilaCheia(RuntimeError):
    pass


def _base():
    from services import fila_tarefas as tasks
    return tasks


# ── A conversa vem primeiro ──────────────────────────────────────────────────

def conversa_comecou(sessao: str) -> None:
    _conversas[sessao] = time.monotonic()


def conversa_acabou(sessao: str) -> None:
    _conversas.pop(sessao, None)


def conversando() -> bool:
    limite = time.monotonic() - CONVERSA_S
    return any(ini > limite for ini in list(_conversas.values()))


def _gpu_com_o_construtor() -> bool:
    try:
        from services import construtor
        return bool(construtor.ocupado())
    except Exception:
        return False


# ── Uma tarefa ───────────────────────────────────────────────────────────────

class Tarefa:
    """O que a funcao recebe: relatar(), ceder() e local()."""

    def __init__(self, reg: dict, funcao: Callable, ao_terminar: Callable | None, tempo_max: float):
        self.reg, self.funcao, self.ao_terminar, self.tempo_max = reg, funcao, ao_terminar, tempo_max
        self.prazo = float("inf")
        self.cedido = 0.0
        self._fim = threading.Event()

    id = property(lambda self: self.reg["id"])
    titulo = property(lambda self: self.reg["payload"]["titulo"])
    sessao = property(lambda self: self.reg["payload"]["sessao"])
    cancelada = property(lambda self: self.reg["status"] == "cancelled")

    def conferir(self) -> None:
        if self.cancelada or self._fim.is_set():
            raise Cancelada
        if time.monotonic() > self.prazo:
            raise Falha(self._estourou())

    def relatar(self, pct: float, texto: str = "") -> None:
        """Progresso (0 a 99). E aqui que a tarefa para se foi cancelada."""
        self.conferir()
        self.reg["progress"] = max(self.reg.get("progress") or 0, min(99, int(pct)))
        self.reg["progress_msg"] = texto[:160] or self.reg.get("progress_msg", "")
        _base()._persist_task(self.reg)

    def ceder(self) -> None:
        """Espera a conversa (e o construtor) largarem a GPU. Nao gasta o prazo."""
        ini = time.monotonic()
        while conversando() or _gpu_com_o_construtor():
            if self.cancelada or self._fim.is_set():
                raise Cancelada
            time.sleep(PASSO_S)
        parado = time.monotonic() - ini
        self.cedido += parado
        self.prazo += parado
        self.conferir()

    def local(self, msgs: list[dict], **opcoes) -> str:
        """extras.local() com a vez da conversa respeitada e uma segunda tentativa."""
        import requests
        self.ceder()
        try:
            return extras.local(msgs, **opcoes)
        except requests.RequestException:
            time.sleep(PASSO_S * 5)
            self.ceder()
            return extras.local(msgs, **opcoes)

    def _estourou(self) -> str:
        return f"passou do tempo máximo de {max(1, round(self.tempo_max / 60))} min"

    def encerrar(self, estado: str, resultado: Any = None, erro: str = "") -> None:
        """Vale a primeira chamada: uma funcao presa que acorde depois nao muda nada."""
        with _trava:
            if self._fim.is_set():
                return
            self._fim.set()
            _vivas.pop(self.id, None)
            estado = "cancelled" if self.cancelada else estado
            self.reg.update(status=estado, completed_at=time.time(), error=erro or None,
                            result=_resultado(resultado) if estado == "completed" else None,
                            progress=100 if estado == "completed" else self.reg.get("progress") or 0,
                            progress_msg={"completed": "Pronto", "cancelled": "Cancelada"}.get(estado, erro[:160]))
            _base()._persist_task(self.reg)
        texto = aviso(self.reg)
        if self.ao_terminar:
            try:
                dela = self.ao_terminar(self)
                texto = texto if dela is None else dela
            except Exception as e:
                log.warning("[SEGUNDO] ao_terminar de %s: %s", self.titulo, e)
        _contar(self.reg, texto)


def _resultado(r: Any) -> dict:
    if isinstance(r, dict):
        return {"card": str(r.get("card") or ""), "fala": str(r.get("fala") or ""), "arquivo": str(r.get("arquivo") or "")}
    if isinstance(r, (tuple, list)) and r:
        return {"card": str(r[0]), "fala": str(r[1] if len(r) > 1 else ""), "arquivo": ""}
    return {"card": str(r or ""), "fala": "", "arquivo": ""}


# ── Aviso final ──────────────────────────────────────────────────────────────

def interrompida(reg: dict) -> bool:
    return reg["status"] == "failed" and str(reg.get("error") or "").startswith("Interrompido")


def aviso(reg: dict) -> str:
    titulo = reg["payload"].get("titulo", "a tarefa")
    if reg["status"] == "completed":
        return f"Terminei {titulo}, senhor. {(reg.get('result') or {}).get('fala', '')}".strip()
    if interrompida(reg):
        return f"Eu fui reiniciada no meio e {titulo} ficou pela metade, senhor. É só pedir de novo."
    if reg["status"] == "failed":
        return f"Não consegui terminar {titulo}, senhor: {str(reg.get('error') or 'erro').rstrip('.')}."
    return ""                                    # cancelada: ele acabou de pedir


def _contar(reg: dict, texto: str) -> None:
    """Fala uma vez so. Ninguem para ouvir: fica para quando a Sexta-Feira voltar."""
    with _trava:
        if reg["payload"].get("contado"):
            return
        reg["payload"]["contado"] = True
    if texto:
        _lembrar(reg, texto)
        ate = time.monotonic() + CONVERSA_S
        while conversando() and time.monotonic() < ate:   # nao fala por cima da resposta dela
            time.sleep(PASSO_S)
        if not extras.avisar(texto):
            reg["payload"]["contado"] = False
    _base()._persist_task(reg)


def _lembrar(reg: dict, texto: str) -> None:
    """O resultado entra na conversa: "e quais eram as fontes?" tem de onde tirar."""
    if reg["status"] != "completed" or not reg["payload"].get("sessao"):
        return
    try:
        from services.session_store import append_message
        append_message(reg["payload"]["sessao"], "assistant", f"{texto}\n\n{(reg['result'] or {}).get('card', '')[:1500]}")
    except Exception as e:
        log.debug("[SEGUNDO] historico: %s", e)


def contar_pendentes() -> int:
    """Depois de um reinicio: o que ficou pela metade ou acabou sem ninguem ouvir."""
    n = 0
    for reg in todas():
        if reg["status"] in ("completed", "failed") and not reg["payload"].get("contado"):
            _contar(reg, aviso(reg))
            n += 1
    return n


# ── Fila ─────────────────────────────────────────────────────────────────────

def tempo_padrao() -> float:
    try:
        return max(1.0, float(os.getenv("JARVIS_SEGUNDO_PLANO_MIN", "30"))) * 60
    except ValueError:
        return 1800.0


def rodar(titulo: str, funcao: Callable[[Tarefa], Any], sessao: str = "", ao_terminar: Callable | None = None, *,
          pesada: bool = True, tempo_max: float | None = None) -> str:
    """Poe `funcao(tarefa)` para rodar em segundo plano e devolve o id.

    titulo     completa a frase "Terminei ...": "a pesquisa sobre X"
    funcao     chama tarefa.relatar(pct, texto) entre os passos (e ali que o cancelamento
               vale) e tarefa.local() para o modelo; devolve str, (card, fala) ou
               {"card", "fala", "arquivo"}; levanta Falha("motivo") se nao deu
    ao_terminar(tarefa)   opcional; o texto que devolver troca o aviso ("" = nao avisa)
    pesada     usa a GPU ou muito processador: uma por vez. False: ate 3 juntas
    """
    fila = "pesada" if pesada else "leve"
    with _trava:
        if _filas[fila].qsize() >= MAX_ESPERANDO:
            raise FilaCheia(f"já tenho {MAX_ESPERANDO} tarefas esperando")
        reg = _base()._new_task(TIPO, {"titulo": titulo[:200], "sessao": sessao or "", "pesada": pesada, "contado": False})
        t = Tarefa(reg, funcao, ao_terminar, tempo_max or tempo_padrao())
        _vivas[t.id] = t
        _filas[fila].put(t)
        while _operarios[fila] < LIMITE[fila]:
            _operarios[fila] += 1
            threading.Thread(target=_operario, args=(fila,), name=f"segundo-plano-{fila}", daemon=True).start()
    return t.id


def _operario(fila: str) -> None:
    while True:
        t = _filas[fila].get()
        try:
            _executar(t)
        except Exception:
            log.exception("[SEGUNDO] %s", t.titulo)


def _executar(t: Tarefa) -> None:
    with _trava:                                  # cancelar() no mesmo instante nao pode ser desfeito aqui
        parada = t.cancelada or t._fim.is_set()
        if not parada:
            t.prazo = time.monotonic() + t.tempo_max
            t.reg.update(status="running", started_at=time.time(), progress_msg="Começando")
            _base()._persist_task(t.reg)
    if parada:
        t.encerrar("cancelled")
        return
    corpo = threading.Thread(target=_corpo, args=(t,), name=f"tarefa-{t.id}", daemon=True)
    corpo.start()
    parou = None
    while corpo.is_alive():
        corpo.join(0.5)
        if parou is None and (t.cancelada or time.monotonic() > t.prazo):
            parou = time.monotonic()
        elif parou is not None and not t.cancelada and time.monotonic() <= t.prazo:
            parou = None                          # estava so cedendo a vez
        if parou is not None and time.monotonic() - parou > FOLGA_S:
            log.warning("[SEGUNDO] %s nao parou; a fila segue sem ela", t.titulo)
            t.encerrar("failed", erro=t._estourou())
            return


def _corpo(t: Tarefa) -> None:
    try:
        t.encerrar("completed", t.funcao(t))
    except Cancelada:
        t.encerrar("cancelled")
    except Falha as e:
        t.encerrar("failed", erro=str(e))
    except Exception as e:
        log.warning("[SEGUNDO] %s falhou: %s: %s", t.titulo, type(e).__name__, e)
        t.encerrar("failed", erro=_motivo(e))


def _motivo(e: Exception) -> str:
    import requests
    if isinstance(e, requests.RequestException):
        return "o modelo local (Ollama) não respondeu"
    return f"deu um erro interno ({type(e).__name__})"


def cancelar(ident: str) -> bool:
    """O estado muda na hora; o trabalho para no proximo passo."""
    with _trava:
        t = _vivas.get(ident)
        if t is None:
            return False
        t.reg.update(status="cancelled", progress_msg="Cancelada")
        _base()._persist_task(t.reg)
        comecou = t.reg.get("started_at") is not None
    if not comecou:                              # nao ha passo para esperar
        t.encerrar("cancelled")
    return True


# ── Consulta ─────────────────────────────────────────────────────────────────

def todas() -> list[dict]:
    """As das ultimas 24 h, da mais nova para a mais antiga."""
    regs = [r for r in list(_base()._TASKS.values()) if r.get("type") == TIPO and isinstance(r.get("payload"), dict)]
    return sorted(regs, key=lambda r: r["created_at"], reverse=True)


def ativas() -> list[dict]:
    """Da que esta rodando para a que espera."""
    return sorted((r for r in todas() if r["status"] in ("pending", "running")),
                  key=lambda r: (r["status"] != "running", r["created_at"]))


def falta_s(reg: dict) -> int | None:
    """Estimativa pelo ritmo ate aqui; None quando ainda e cedo para dizer."""
    pct = reg.get("progress") or 0
    if reg["status"] != "running" or not reg.get("started_at") or pct < 10:
        return None
    t = _vivas.get(reg["id"])
    gasto = time.time() - reg["started_at"] - (t.cedido if t else 0)
    return int(max(0, gasto) * (100 - pct) / pct)
