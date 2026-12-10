"""
API do Meu PC: /api/pc/*  (FEATURE_PC_HEALTH)

Leitura e simulacao (dry-run) sao livres. As acoes que mudam o sistema
(apagar temporarios, encerrar processo, mudar inicializacao) exigem:
  1. um dry-run antes, que devolve plano/token;
  2. confirmacao explicita na tela (confirm=true + cabecalho X-Jarvis-Confirm);
  3. vir do proprio PC, ou de dispositivo autenticado (features.security);
e ficam registradas no log (features.actionlog).

Tempo real: o topico "pc" do /ws/v6 recebe um snapshot a cada 2 s, so
enquanto alguma pagina Meu PC estiver aberta (assinante no topico).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Literal

import psutil
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from features import actionlog
from features.hub import hub
from features.security import require_os_action

from . import cleanup, metrics, processes, score
from . import startup as autostart
from . import tools as _tools  # noqa: F401  registra as ferramentas
from . import voice as _voice  # noqa: F401  registra os comandos de voz

log = logging.getLogger("jarvis.pc_health")
router = APIRouter(prefix="/api/pc", tags=["v6 meu pc"])

STREAM_S = 2.0
_stream: asyncio.Task | None = None
_last_plan_bytes: int | None = None


def _extras() -> dict:
    try:
        enabled = sum(1 for e in autostart.list_entries() if e["enabled"] and e["active_here"])
    except Exception:
        enabled = None
    return {"temp_bytes": _last_plan_bytes, "startup_enabled": enabled}


def _full_snapshot() -> dict:
    snap = metrics.snapshot()
    snap["health"] = score.health(snap, _extras())
    return snap


@router.get("/snapshot")
async def snapshot() -> dict:
    return await asyncio.to_thread(_full_snapshot)


@router.get("/disks")
async def disks() -> list[dict]:
    return await asyncio.to_thread(metrics.disks)


@router.get("/log")
def action_log(limit: int = 50) -> list[dict]:
    return actionlog.recent("pc", limit)


# ── processos ───────────────────────────────────────────────────────────────
@router.get("/processes")
async def process_list(sort: Literal["cpu", "mem"] = "cpu", limit: int = Query(40, ge=1, le=200)) -> list[dict]:
    rows = await asyncio.to_thread(metrics.top_processes, limit, sort)
    for r in rows:
        try:
            r["protected"] = processes.protection(psutil.Process(r["pid"]))
        except psutil.Error:
            r["protected"] = "processo encerrou"
    return rows


@router.get("/processes/{pid}")
async def process_preview(pid: int) -> dict:
    try:
        return await asyncio.to_thread(processes.preview, pid)
    except psutil.NoSuchProcess as exc:
        raise HTTPException(404, "Processo não encontrado") from exc
    except psutil.AccessDenied as exc:
        raise HTTPException(403, "Sem permissão para ler esse processo") from exc


class TerminateIn(BaseModel):
    token: str = Field(..., min_length=8, max_length=64)
    confirm: Literal[True]
    force: bool = False


@router.post("/processes/{pid}/terminate", dependencies=[Depends(require_os_action)])
async def process_terminate(pid: int, body: TerminateIn) -> dict:
    try:
        return await asyncio.to_thread(processes.terminate, pid, body.token, body.force)
    except processes.ProcessError as exc:
        raise HTTPException(409, str(exc)) from exc


# ── limpeza ─────────────────────────────────────────────────────────────────
class PlanIn(BaseModel):
    min_age_hours: float = Field(cleanup.DEFAULT_MIN_AGE_H, ge=1, le=24 * 365)


class ExecuteIn(BaseModel):
    plan_id: str = Field(..., min_length=8, max_length=64)
    confirm: Literal[True]


@router.get("/cleanup/roots")
def cleanup_roots() -> dict:
    return {"roots": [str(r) for r in cleanup.temp_roots()], "min_age_hours": cleanup.DEFAULT_MIN_AGE_H}


@router.post("/cleanup/plan")
async def cleanup_plan(body: PlanIn) -> dict:
    """Dry-run: nada e apagado."""
    global _last_plan_bytes
    plan = await asyncio.to_thread(cleanup.plan, body.min_age_hours)
    _last_plan_bytes = plan["bytes"]
    return plan


@router.get("/cleanup/plan/{plan_id}")
def cleanup_plan_get(plan_id: str) -> dict:
    p = cleanup._plans.get(plan_id)
    if p is None or p.used:
        raise HTTPException(404, "Simulação expirada: rode de novo")
    return p.summary()


@router.post("/cleanup/execute", dependencies=[Depends(require_os_action)])
async def cleanup_execute(body: ExecuteIn) -> dict:
    global _last_plan_bytes
    try:
        res = await asyncio.to_thread(cleanup.execute, body.plan_id)
    except cleanup.PlanError as exc:
        raise HTTPException(409, str(exc)) from exc
    _last_plan_bytes = None
    return res


# ── inicializacao ───────────────────────────────────────────────────────────
class StartupPreviewIn(BaseModel):
    id: str = Field(..., min_length=3, max_length=300)
    enable: bool


class StartupApplyIn(StartupPreviewIn):
    token: str = Field(..., min_length=8, max_length=64)
    confirm: Literal[True]


@router.get("/startup")
async def startup_list() -> dict:
    entries = await asyncio.to_thread(autostart.list_entries)
    return {"platform": processes.platform_name(), "entries": entries}


@router.post("/startup/preview")
async def startup_preview(body: StartupPreviewIn) -> dict:
    try:
        return await asyncio.to_thread(autostart.preview, body.id, body.enable)
    except autostart.StartupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/startup/apply", dependencies=[Depends(require_os_action)])
async def startup_apply(body: StartupApplyIn) -> dict:
    try:
        return await asyncio.to_thread(autostart.apply, body.id, body.enable, body.token)
    except autostart.StartupError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, f"O sistema recusou: {exc.strerror or exc}") from exc


# ── tempo real (so com a pagina aberta) ─────────────────────────────────────
async def _stream_loop() -> None:
    while True:
        try:
            snap = await asyncio.to_thread(_full_snapshot)
            await hub.publish("pc", "pc.snapshot", snap)
        except Exception as exc:
            log.warning("[PC] snapshot falhou: %s", exc)
        await asyncio.sleep(STREAM_S)


def _on_topic(topic: str, n: int) -> None:
    global _stream
    if topic != "pc":
        return
    if n > 0 and _stream is None:
        _stream = asyncio.get_running_loop().create_task(_stream_loop())
        log.info("[PC] stream ligado (%d assinante(s))", n)
    elif n == 0 and _stream is not None:
        _stream.cancel()
        _stream = None
        log.info("[PC] stream desligado")


async def startup() -> None:
    await asyncio.to_thread(metrics.prime)
    hub.on_topic_change(_on_topic)


async def shutdown() -> None:
    _on_topic("pc", 0)
