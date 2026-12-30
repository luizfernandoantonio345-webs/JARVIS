"""O resultado de uma checagem e o jeito de roda-la sem nunca travar."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable

log = logging.getLogger("jarvis.autodiagnostico")

OK, ATENCAO, ERRO = "ok", "atencao", "erro"


@dataclass
class Resultado:
    estado: str
    significa: str               # o que esta acontecendo, em uma frase
    conserto: str = ""           # uma frase; "" = nada a fazer
    oferta: str = ""             # chave de CONSERTOS: ela mesma faz, com o "sim"
    incerto: bool = False        # nao deu para medir: nao conta como quebrou nem como voltou


@dataclass
class Checagem:
    nome: str
    rotulo: str
    funcao: Callable[[], Resultado]
    voltou: str                  # o que dizer quando o problema acaba
    prazo: float = 3.0


_presas: dict[str, threading.Thread] = {}
_trava = threading.Lock()


def comecar(nome: str, f: Callable[[], Any]) -> Callable[[float], Any]:
    """Roda `f` numa thread e devolve esperar(ate). Uma chamada presa (rede, driver da
    placa) segura so a propria thread, e nao se abre outra igual enquanto ela durar."""
    saida: dict[str, Any] = {}

    def rodar():
        try:
            saida["r"] = f()
        except Exception as e:
            saida["erro"] = e
    with _trava:
        velha = _presas.get(nome)
        presa = bool(velha and velha.is_alive())
        if not presa:
            _presas[nome] = t = threading.Thread(target=rodar, name=f"diag-{nome}", daemon=True)
            t.start()

    def esperar(ate: float) -> Any:
        if presa:
            raise TimeoutError
        t.join(max(0.0, ate - time.monotonic()))
        if "erro" in saida:
            raise saida["erro"]
        if "r" not in saida:
            raise TimeoutError
        return saida["r"]
    return esperar


def com_prazo(nome: str, f: Callable[[], Any], prazo: float) -> Any:
    return comecar(nome, f)(time.monotonic() + prazo)


def examinar(checagens: list[Checagem]) -> list[dict]:
    """Todas ao mesmo tempo: o total e o maior prazo, nao a soma."""
    inicio = time.monotonic()
    esperas = [(c, comecar(c.nome, c.funcao)) for c in checagens]
    saida = []
    for c, esperar in esperas:
        try:
            r = esperar(inicio + c.prazo)
        except TimeoutError:
            r = Resultado(ATENCAO, f"não respondeu em {c.prazo:g} s, então não sei dizer.", incerto=True)
        except Exception as e:
            log.info("[DIAG] %s: %s", c.nome, e)
            r = Resultado(ATENCAO, f"não consegui conferir ({type(e).__name__}).", incerto=True)
        saida.append({"nome": c.nome, "rotulo": c.rotulo, **asdict(r)})
    return saida
