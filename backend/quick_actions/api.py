"""
/api/actions/*  (FEATURE_ACTIONS): atalhos fisicos + widget de clima.

POST /api/actions/{nome} e autenticado:
  - JARVIS_ACTIONS_TOKEN definido: Bearer com ele (ou com JARVIS_API_KEY).
    E o token para dar ao celular/Stream Deck: so dispara acoes.
  - sem ele, mas com JARVIS_API_KEY/JARVIS_SECRET_KEY: o middleware da v5
    ja autenticou a requisicao.
  - sem autenticacao nenhuma: so do proprio PC e com o cabecalho
    X-Jarvis-Confirm: 1 (um site aberto no navegador nao consegue disparar).
Limite de 30 disparos por minuto por IP. Toda chamada vai para o log.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from features import actionlog
from features.http import SourceUnavailable
from features.security import CONFIRM_HEADER, _LOOPBACK, auth_configured, bearer_matches

from . import actions, weather

router = APIRouter(prefix="/api/actions", tags=["v6 atalhos"])
RATE = 30
_hits: dict[str, deque[float]] = defaultdict(deque)


def auth_mode() -> str:
    if os.getenv("JARVIS_ACTIONS_TOKEN", "").strip():
        return "token"
    return "v5" if auth_configured() else "local"


def require_action_auth(request: Request) -> None:
    ip = request.client.host if request.client else ""
    mode = auth_mode()
    if mode == "token":
        hdr = request.headers.get("authorization", "")
        if not (bearer_matches(hdr, os.environ["JARVIS_ACTIONS_TOKEN"].strip())
                or bearer_matches(hdr, os.getenv("JARVIS_API_KEY", "").strip())):
            raise HTTPException(401, "token inválido (Authorization: Bearer <JARVIS_ACTIONS_TOKEN>)")
    elif mode == "local":
        if ip not in _LOOPBACK:
            raise HTTPException(403, "sem JARVIS_ACTIONS_TOKEN, só deste PC; defina o token para o celular")
        if request.headers.get(CONFIRM_HEADER) != "1":
            raise HTTPException(403, "faltou o cabeçalho X-Jarvis-Confirm: 1")
    now = time.time()
    q = _hits[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE:
        raise HTTPException(429, "muitos disparos; espere um minuto")
    q.append(now)


class _City(BaseModel):
    nome: str = Field(..., min_length=2, max_length=80)


@router.get("")
def list_actions() -> dict:
    return {"acoes": actions.catalog(), "auth": auth_mode()}


@router.get("/weather")
async def get_weather() -> dict:
    return await weather.forecast()


@router.get("/weather/cities")
async def cities(q: str) -> dict:
    try:
        return {"items": await weather.find_city(q)}
    except SourceUnavailable:
        raise HTTPException(503, "busca de cidades indisponível") from None


@router.put("/weather/city")
async def set_city(body: _City) -> dict:
    try:
        c = await weather.set_city(body.nome)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except SourceUnavailable:
        raise HTTPException(503, "busca de cidades indisponível") from None
    return {"cidade": c, **(await weather.forecast())}


@router.post("/{nome}", dependencies=[Depends(require_action_auth)])
async def trigger(nome: str, request: Request, body: dict[str, Any] | None = Body(None)) -> dict:
    ip = request.client.host if request.client else "?"
    try:
        out = await actions.run(nome, body or {})
    except KeyError:
        raise HTTPException(404, f"ação desconhecida: {nome} (veja GET /api/actions)") from None
    except actions.ActionError as exc:
        actionlog.record("actions", nome, {"ip": ip, "erro": str(exc)}, dry_run=False, ok=False)
        raise HTTPException(400, str(exc)) from None
    actionlog.record("actions", nome, {"ip": ip}, dry_run=False)
    return out
