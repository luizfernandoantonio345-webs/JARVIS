"""Extras: cada melhoria da Sexta-Feira num arquivo so, ligada por este encaixe.

Um extra e um modulo backend/extras/<nome>.py. Tudo e opcional; ele so define o
que usa, e um extra com erro nunca derruba a conversa nem os outros:

    NOME = "ver_tela"                         padrao: nome do arquivo
    def ligado() -> bool                      False = nada dele roda
    def traduzir(pergunta, sessao)            -> str | None   reescreve o pedido ("faz igual ontem")
    def direto(pergunta, sessao)              -> (card, fala) | None   na hora, SEM modelo (< 50 ms)
    PASSO = "Olhando a tela"
    def responder(pergunta, sessao)           -> (card, fala) | None   demorado (modelo, rede)
    HISTORICO = "Mostrei os e-mails."          o que fica no historico no lugar do texto privado
    def contexto(pergunta, sessao)            -> str   informacao extra para a conversa normal
    def depois(pergunta, resposta, sessao)    -> None  aprende com a conversa (em segundo plano)
    def fala_inteira(texto) -> str            muda a fala toda, antes de virar frases
    def ao_falar(texto) -> str                muda o texto antes da voz ("" = nao fala)
    def voz(perfil: dict) -> dict             muda ritmo/volume/voz antes de sintetizar
    router = APIRouter()                      vira /x/<nome>/...
    async def laco()                          tarefa de fundo, iniciada com a Sexta-Feira
    @ferramenta(..., quando=r"regex")         ferramenta do modelo, oferecida so quando o pedido casa

Tela: frontend/extras/<nome>.js (e .css) entra na pagina sozinho.

Servicos prontos: local(), avisar(), confirmar(), banco(), so_deste_pc().
"""
from __future__ import annotations

import asyncio
import importlib
import logging
import os
import pkgutil
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any, Awaitable, Callable, Iterator

from starlette.requests import Request

log = logging.getLogger("jarvis.extras")

_modulos: list[ModuleType] | None = None
_trava = threading.RLock()
_falhas: dict[str, str] = {}
_loop: asyncio.AbstractEventLoop | None = None
_falar: Callable[..., Awaitable] | None = None


def modulos() -> list[ModuleType]:
    """Os extras carregados, em ordem alfabetica. JARVIS_EXTRAS_OFF=a,b desliga."""
    global _modulos
    with _trava:
        if _modulos is None:
            _modulos = []
            fora = {x.strip() for x in os.getenv("JARVIS_EXTRAS_OFF", "").split(",") if x.strip()}
            for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
                if info.name.startswith("_") or info.name in fora:
                    continue
                try:
                    _modulos.append(importlib.import_module(f"{__name__}.{info.name}"))
                except Exception as e:
                    _falhas[info.name] = f"{type(e).__name__}: {e}"
                    log.warning("[EXTRA] %s nao carregou: %s", info.name, e)
            # com pergunta no ar, a fala inteira e a resposta da entrevista
            _modulos.sort(key=lambda m: not m.__name__.endswith(".entrevistadora"))
        return _modulos


def nome(m: ModuleType) -> str:
    return getattr(m, "NOME", m.__name__.rsplit(".", 1)[-1])


def _ligado(m: ModuleType) -> bool:
    try:
        return bool(getattr(m, "ligado", lambda: True)())
    except Exception as e:
        _falhas[nome(m)] = str(e)
        return False


def _cada(gancho: str) -> Iterator[tuple[ModuleType, Callable]]:
    for m in modulos():
        f = getattr(m, gancho, None)
        if callable(f) and _ligado(m):
            yield m, f


def _chamar(m: ModuleType, f: Callable, *args) -> Any:
    try:
        return f(*args)
    except Exception as e:
        _falhas[nome(m)] = f"{f.__name__}: {type(e).__name__}: {e}"
        log.warning("[EXTRA] %s.%s falhou: %s", nome(m), f.__name__, e)
        return None


# ── Usados pela conversa (services/chat_service) ─────────────────────────────

def traduzir(pergunta: str, sessao: str) -> str:
    for m, f in _cada("traduzir"):
        pergunta = _chamar(m, f, pergunta, sessao) or pergunta
    return pergunta


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    for m, f in _cada("direto"):
        if (r := _chamar(m, f, pergunta, sessao)):
            return r
    return None


def respondedores() -> list[tuple[ModuleType, Callable]]:
    return list(_cada("responder"))


def contexto(pergunta: str, sessao: str) -> str:
    return "\n\n".join(x for x in (_chamar(m, f, pergunta, sessao) for m, f in _cada("contexto")) if x)


def depois(pergunta: str, resposta: str, sessao: str) -> None:
    alvos = list(_cada("depois"))
    if alvos and resposta:
        threading.Thread(target=lambda: [_chamar(m, f, pergunta, resposta, sessao) for m, f in alvos],
                         name="extras-depois", daemon=True).start()


# ── Usados pela voz (routes/jarvis_tts) ──────────────────────────────────────

def fala_inteira(texto: str) -> str:
    for m, f in _cada("fala_inteira"):
        texto = _chamar(m, f, texto) or texto
    return texto


def ao_falar(texto: str) -> str:
    for m, f in _cada("ao_falar"):
        novo = _chamar(m, f, texto)
        if novo == "":
            return ""                       # modo silencioso: so a tela mostra
        texto = novo or texto
    return texto


def voz(perfil: dict) -> dict:
    for m, f in _cada("voz"):
        perfil = _chamar(m, f, dict(perfil)) or perfil
    return perfil


# ── Subida (main.py) ─────────────────────────────────────────────────────────

def montar(app) -> None:
    for m in modulos():
        r = getattr(m, "router", None)
        if r is not None:
            try:
                app.include_router(r, prefix=f"/x/{nome(m)}", tags=[nome(m)])
            except Exception as e:
                _falhas[nome(m)] = str(e)
                log.warning("[EXTRA] rotas de %s: %s", nome(m), e)


def iniciar(loop: asyncio.AbstractEventLoop, falar: Callable[..., Awaitable] | None = None,
            lacos: bool = True) -> None:
    """Liga os lacos de fundo. `falar(texto)` = a voz e o aviso da Sexta-Feira."""
    global _loop, _falar
    _loop, _falar = loop, falar
    if os.getenv("JARVIS_TEST_MODE") == "1" or not lacos:
        return

    async def rodar(m, f):
        try:
            await f()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            _falhas[nome(m)] = f"laco: {e}"
            log.warning("[EXTRA] laco de %s parou: %s", nome(m), e)
    for m, f in _cada("laco"):
        loop.create_task(rodar(m, f))


def da_tela(pasta: Path) -> str:
    """As tags <script>/<link> de frontend/extras."""
    d = pasta / "extras"
    if not d.is_dir():
        return ""
    fora = {nome(m) for m in modulos() if not _ligado(m)}
    arqs = [a for a in sorted(d.iterdir()) if a.stem not in fora and re.fullmatch(r"[\w-]+\.(js|css)", a.name)]
    return "\n".join(f'<link rel="stylesheet" href="/static/extras/{a.name}">' if a.suffix == ".css" else
                     f'<script defer src="/static/extras/{a.name}"></script>' for a in arqs)


def estado() -> list[dict]:
    lista = [{"nome": nome(m), "ligado": _ligado(m), "falha": _falhas.get(nome(m), "")} for m in modulos()]
    vistos = {x["nome"] for x in lista}
    return lista + [{"nome": n, "ligado": False, "falha": f} for n, f in _falhas.items() if n not in vistos]


# ── Servicos para os extras ──────────────────────────────────────────────────

def local(msgs: list[dict], *, json_mode: bool = False, num_predict: int = 500, modelo: str | None = None,
          temperatura: float = 0.2, tempo: float = 60) -> str:
    """Pergunta ao modelo LOCAL. Nunca sai deste PC. Levanta excecao se o Ollama falhar."""
    import requests
    from ai.client import ollama_url, payload, strip_think
    from ai.modelos import conversa
    corpo = payload(msgs, model=modelo, json_mode=json_mode, num_predict=num_predict, temperature=temperatura)
    with conversa(corpo["model"]):
        r = requests.post(f"{ollama_url()}/api/chat", json=corpo, timeout=(3, tempo))
    r.raise_for_status()
    return strip_think((r.json().get("message") or {}).get("content") or "").strip()


def avisar(texto: str) -> bool:
    """A Sexta-Feira fala e mostra (tela e celular). De qualquer thread. False = ninguem para ouvir."""
    if _loop is None or _falar is None or _loop.is_closed():
        log.info("[EXTRA] aviso sem voz: %s", texto[:120])
        return False
    asyncio.run_coroutine_threadsafe(_falar(texto), _loop)
    return True


def confirmar(sessao: str, ferramenta: str, args: dict, pergunta: str) -> tuple[str, str]:
    """Guarda a acao e devolve a pergunta; ela so roda com o "sim" do Senhor.
    Use em tudo que envia, apaga, compra, publica ou mexe fora deste PC."""
    import time
    from services import agir
    agir._pendentes[sessao] = {"chamadas": [(ferramenta, args)], "ate": time.time() + agir.CONFIRMA_S}
    return pergunta, pergunta


def pasta_dados() -> Path:
    p = Path(os.getenv("JARVIS_EXTRAS_DIR") or Path(__file__).resolve().parent.parent / "data" / "extras")
    p.mkdir(parents=True, exist_ok=True)
    return p


@contextmanager
def banco(qual: str, *criar: str):
    """SQLite do extra: `with banco("vagas", "CREATE TABLE IF NOT EXISTS ...") as c:`"""
    c = sqlite3.connect(pasta_dados() / f"{qual}.db", timeout=10)
    try:
        for sql in criar:
            c.execute(sql)
        with c:
            yield c
    finally:
        c.close()


def so_deste_pc(request: Request) -> None:
    """Dependencia de rota: recusa celular e rede. `Depends(so_deste_pc)`."""
    from fastapi import HTTPException
    from services.permissoes import veio_do_pc
    if not veio_do_pc(request):
        raise HTTPException(403, "so neste PC")
