"""
API do escritorio: /api/office/*  (FEATURE_OFFICE3D)

Tempo real pelo topico "office" do /ws/v6: cada evento agent.activity do
core/event_bus vira "office.agent" com o estado novo do agente. O decaimento
(quem ficou parado volta a "livre") so roda com a pagina aberta.
"""
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException

from features.hub import hub

from . import tools as _tools  # noqa: F401  registra a ferramenta
from . import voice as _voice  # noqa: F401  registra os comandos de voz
from .state import office

log = logging.getLogger("jarvis.office")
router = APIRouter(prefix="/api/office", tags=["v6 escritorio"])

DECAY_S = 5.0
_decay_task: asyncio.Task | None = None
_subscribed = False


@router.get("/agents")
def agents() -> dict:
    office.discover()
    office.decay()
    return {"agents": office.roster()}


@router.get("/agents/{agent_id}")
def agent(agent_id: str) -> dict:
    d = office.detail(agent_id)
    if d is None:
        raise HTTPException(404, "Agente não encontrado")
    return d


@router.get("/activity")
def activity(limit: int = 50) -> list[dict]:
    return office.recent(max(1, min(300, limit)))


async def _on_activity(data) -> None:
    for view in office.apply(data):
        await hub.publish("office", "office.agent", view)


async def _decay_loop() -> None:
    while True:
        await asyncio.sleep(DECAY_S)
        for view in office.decay():
            await hub.publish("office", "office.agent", view)


def _on_topic(topic: str, n: int) -> None:
    global _decay_task
    if topic != "office":
        return
    if n > 0 and _decay_task is None:
        _decay_task = asyncio.get_running_loop().create_task(_decay_loop())
    elif n == 0 and _decay_task is not None:
        _decay_task.cancel()
        _decay_task = None


async def startup() -> None:
    global _subscribed
    if not _subscribed:  # o EventBus nao tem "off": assina uma vez so
        from core.event_bus import get_event_bus
        get_event_bus().on("agent.activity", _on_activity)
        _subscribed = True
    hub.on_topic_change(_on_topic)
    # o que aconteceu antes do startup (historico do barramento) ja entra no estado
    try:
        from core.event_bus import get_event_bus
        for e in get_event_bus().get_history("agent.activity", 100):
            office.apply(e["data"], e["ts"])
    except Exception as exc:
        log.debug("[OFFICE] historico indisponivel: %s", exc)


async def shutdown() -> None:
    _on_topic("office", 0)
