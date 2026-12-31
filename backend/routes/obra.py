"""Obra em andamento: programas locais que usam o motor da Sexta-Feira contam aqui o
que esta acontecendo. Aparece no escritorio (agente "dev") e, se `falar`, vira
aviso na janela/voz, como quando um site fica pronto."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from core.event_bus import get_event_bus
from services import construtor

router = APIRouter(tags=["obra"])


class Evento(BaseModel):
    texto: str = Field(min_length=1, max_length=200)
    kind: Literal["start", "progress", "done", "error"] = "progress"
    falar: bool = False


@router.post("/evento")
async def evento(ev: Evento, request: Request):
    # so programas deste PC; o Tailscale Serve chega por 127.0.0.1 mas com X-Forwarded-For
    if (request.client and request.client.host not in ("127.0.0.1", "::1")) or request.headers.get("x-forwarded-for"):
        raise HTTPException(403, "Só deste computador")
    await get_event_bus().emit("agent.activity", {"agent": "dev", "kind": ev.kind, "goal": ev.texto, "data": {}})
    if ev.falar:
        construtor.avisar(ev.texto)
    return {"ok": True}
