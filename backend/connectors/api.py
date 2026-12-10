"""
API das conexoes: /api/connections/*  (FEATURE_CONNECTORS)

Salvar/editar/apagar credencial e confirmar envio exigem o cabecalho
X-Jarvis-Confirm e, sem autenticacao configurada, so do proprio PC.
Ler dado pessoal (e-mail, arquivos) tambem so do proprio PC nesse modo.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field as F

from features import actionlog
from features.security import require_os_action, require_trusted_client

from . import service
from . import tools as _tools  # noqa: F401  registra as ferramentas
from . import voice as _voice  # noqa: F401  registra os comandos de voz
from .kinds import KINDS, ConnectorError

router = APIRouter(prefix="/api/connections", tags=["v6 conexoes"])


class _Create(BaseModel):
    kind: str = F(..., max_length=30)
    name: str = F("", max_length=60)
    values: dict[str, Any] = F(default_factory=dict)


class _Update(BaseModel):
    name: str | None = F(None, max_length=60)
    values: dict[str, Any] = F(default_factory=dict)


class _Args(BaseModel):
    args: dict[str, Any] = F(default_factory=dict)


def _guard(fn, *a):
    try:
        return fn(*a)
    except ConnectorError as exc:
        raise HTTPException(400, str(exc)) from None
    except KeyError:
        raise HTTPException(404, "Conexão não encontrada") from None


async def _aguard(coro):
    try:
        return await coro
    except ConnectorError as exc:
        raise HTTPException(400, str(exc)) from None
    except KeyError:
        raise HTTPException(404, "Conexão não encontrada") from None


@router.get("/kinds")
def kinds() -> dict:
    from . import vault
    return {"kinds": [k.public() for k in KINDS.values()], "chave": vault.key_source()}


@router.get("")
def list_connections() -> dict:
    return {"connections": service.list_all()}


@router.post("", dependencies=[Depends(require_os_action)])
def create(body: _Create) -> dict:
    return _guard(service.create, body.kind, body.name, body.values)


@router.get("/pending")
def pending() -> dict:
    return {"pending": service.pending()}


@router.delete("/pending/{token}")
def discard(token: str) -> dict:
    return {"ok": service.discard(token)}


@router.post("/confirm/{token}", dependencies=[Depends(require_os_action)])
async def confirm(token: str) -> dict:
    return {"ok": True, "result": await _aguard(service.confirm(token))}


@router.get("/log")
def log(limit: int = 50) -> list[dict]:
    return actionlog.recent("connections", max(1, min(200, limit)))


@router.get("/{cid}")
def get(cid: int) -> dict:
    return _guard(service.get, cid)


@router.patch("/{cid}", dependencies=[Depends(require_os_action)])
def update(cid: int, body: _Update) -> dict:
    return _guard(service.update, cid, body.values, body.name)


@router.delete("/{cid}", dependencies=[Depends(require_os_action)])
def delete(cid: int) -> dict:
    _guard(service.delete, cid)
    return {"ok": True}


@router.post("/{cid}/test", dependencies=[Depends(require_trusted_client)])
async def test(cid: int) -> dict:
    return await _aguard(service.test(cid))


@router.post("/{cid}/run/{action}", dependencies=[Depends(require_trusted_client)])
async def run(cid: int, action: str, body: _Args) -> dict:
    return {"result": await _aguard(service.run(cid, action, body.args))}


@router.post("/{cid}/preview/{action}", dependencies=[Depends(require_trusted_client)])
def preview(cid: int, action: str, body: _Args) -> dict:
    return _guard(service.preview, cid, action, body.args)
