"""
Liga os recursos da v6 ao app. main.py chama mount(app) uma unica vez.

Sempre montados (inofensivos com tudo desligado):
    GET /api/features   estado das flags, lido pelo frontend
    WS  /ws/v6          canal de eventos (so carrega algo se houver flag ligada)

Montados so com a flag ligada: o router, as tarefas de fundo, as
ferramentas dos agentes e os comandos de voz de cada recurso.
"""
from __future__ import annotations

import asyncio
import importlib
import logging
from types import ModuleType
from typing import Awaitable, Callable

from fastapi import APIRouter, FastAPI, HTTPException, WebSocket
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from . import enabled, snapshot

log = logging.getLogger("jarvis.features")

from features import abas as _abas  # noqa: E402,F401  registra "abre <aba>" (voz e chat)

# flag -> modulos do recurso. Cada modulo pode expor:
#   router: APIRouter            (montado com o prefixo do proprio router)
#   async def startup() / shutdown()
# Importar o modulo ja registra ferramentas (@tool) e comandos (@comando).
MODULES: dict[str, list[str]] = {
    "orb": [],
    "productivity": ["productivity.api"],
    "pc_health": ["pc_health.api"],
    "globe": ["globe.api"],
    "office3d": ["office.api"],
    "connectors": ["connectors.api"],
    "actions": ["quick_actions.api"],
}

# O que a CSP da v5 precisa liberar quando o recurso esta ligado.
CSP_EXTRA: dict[str, dict[str, str]] = {
    # texturas/tiles do globo, fotos de rua, miniaturas de webcam e radios
    "globe": {"img-src": "https: blob:", "media-src": "https: http: blob:",
              "worker-src": "'self' blob:"},
    # icone do clima vem do proprio app; widget so usa a API local
}

router = APIRouter(tags=["v6"])


@router.get("/api/features")
async def features() -> dict:
    """Flags da v6. Com todas em false o frontend nao carrega nada novo."""
    return {"features": snapshot(), "version": "6.0"}


@router.websocket("/ws/v6")
async def ws_v6(ws: WebSocket) -> None:
    from .hub import hub
    from .security import ws_authorized
    ok, reason = ws_authorized(ws)
    if not ok:
        await ws.close(code=1008, reason=reason)
        return
    await hub.serve(ws)


# Busca global e execucao de comandos: so existem com alguma flag ligada.
shell_router = APIRouter(prefix="/api/commands", tags=["v6"])


class _RunCommand(BaseModel):
    texto: str = Field(..., min_length=1, max_length=300)


@shell_router.get("")
async def list_commands() -> dict:
    from .commands import registrados
    return {"comandos": [
        {"nome": c.nome, "flag": c.flag, "exemplos": c.exemplos}
        for c in registrados() if enabled(c.flag)
    ]}


@shell_router.post("/run")
async def run_command(body: _RunCommand) -> dict:
    """Roda uma frase como comando da v6 (botao da busca global)."""
    from .commands import entregar, interceptar
    r = await asyncio.to_thread(interceptar, body.texto)
    if r is None:
        raise HTTPException(404, "Nao e um comando da v6")
    entregar(r)
    return {"texto": r.texto, "comando": r.comando, "ui": r.ui}


class _CspExtender(BaseHTTPMiddleware):
    """Acrescenta fontes a CSP da v5 so para os recursos ligados."""

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable]):
        response = await call_next(request)
        csp = response.headers.get("Content-Security-Policy")
        if not csp:
            return response
        extras: dict[str, list[str]] = {}
        for flag, rules in CSP_EXTRA.items():
            if enabled(flag):
                for directive, sources in rules.items():
                    extras.setdefault(directive, []).append(sources)
        if not extras:
            return response
        parts = [p.strip() for p in csp.split(";") if p.strip()]
        for directive, srcs in extras.items():
            for i, p in enumerate(parts):
                if p.split()[0] == directive:
                    parts[i] = f"{p} {' '.join(srcs)}"
                    break
            else:
                parts.append(f"{directive} {' '.join(srcs)}")
        response.headers["Content-Security-Policy"] = "; ".join(parts)
        return response


_loaded: dict[str, ModuleType] = {}


def _import(name: str) -> ModuleType | None:
    if name in _loaded:
        return _loaded[name]
    try:
        mod = importlib.import_module(name)
    except Exception as exc:
        log.error("[V6] %s nao carregou: %s", name, exc)
        return None
    _loaded[name] = mod
    return mod


def mount(app: FastAPI) -> None:
    app.include_router(router)

    active = [flag for flag, on in snapshot().items() if on]
    if not active:
        log.info("[V6] nenhuma feature ligada: app identico a v5")
        return

    app.add_middleware(_CspExtender)
    app.include_router(shell_router)
    log.info("[V6] features ligadas: %s", ", ".join(active))

    mods: list[ModuleType] = []
    for flag in active:
        for name in MODULES.get(flag, []):
            mod = _import(name)
            if mod is None:
                continue
            mods.append(mod)
            r = getattr(mod, "router", None)
            if r is not None:
                app.include_router(r)

    async def _startup() -> None:
        loop = asyncio.get_running_loop()
        from .hub import hub
        hub.bind_loop(loop)
        try:
            from core.event_bus import get_event_bus
            get_event_bus().bind_loop(loop)
        except Exception:
            pass
        for mod in mods:
            fn = getattr(mod, "startup", None)
            if fn:
                try:
                    await fn()
                except Exception as exc:
                    log.error("[V6] startup de %s falhou: %s", mod.__name__, exc)

    async def _shutdown() -> None:
        for mod in reversed(mods):
            fn = getattr(mod, "shutdown", None)
            if fn:
                try:
                    await fn()
                except Exception as exc:
                    log.warning("[V6] shutdown de %s falhou: %s", mod.__name__, exc)

    app.add_event_handler("startup", _startup)
    app.add_event_handler("shutdown", _shutdown)
