"""
API da produtividade: /api/productivity/*  (FEATURE_PRODUCTIVITY)

Importar este modulo registra as ferramentas dos agentes (tools.py) e os
comandos de voz (voice.py). features.mount so importa com a flag ligada.
"""
from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from features.hub import hub

from . import clipboard, recorder, routines, scheduler, store
from . import tools as _tools  # noqa: F401  registra as ferramentas
from . import voice as _voice  # noqa: F401  registra os comandos de voz

router = APIRouter(prefix="/api/productivity", tags=["v6 produtividade"])


async def _changed(page: str) -> None:
    await hub.publish("ui", "productivity.changed", {"page": page})


def _404(ok: bool, what: str = "item não encontrado") -> None:
    if not ok:
        raise HTTPException(404, what[0].upper() + what[1:])


# ── tarefas ───────────────────────────────────────────────────────────────────
class TodoIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    due: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class DoneIn(BaseModel):
    done: bool


@router.get("/todos")
def todos(include_done: bool = True) -> list[dict]:
    return store.todo_list(include_done)


@router.post("/todos", status_code=201)
async def todo_add(body: TodoIn) -> dict:
    t = store.todo_add(body.title, body.due)
    await _changed("todos")
    return t


@router.patch("/todos/{tid}")
async def todo_done(tid: int, body: DoneIn) -> dict:
    _404(store.todo_set_done(tid, body.done), "tarefa não encontrada")
    await _changed("todos")
    return {"ok": True}


@router.delete("/todos/{tid}")
async def todo_delete(tid: int) -> dict:
    _404(store.todo_delete(tid), "tarefa não encontrada")
    await _changed("todos")
    return {"ok": True}


# ── lembretes ────────────────────────────────────────────────────────────────
class ReminderIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=300)
    due_at: float = Field(..., description="epoch em segundos")
    recurrence: Literal["none", "daily", "weekdays", "weekly", "monthly"] = "none"


@router.get("/reminders")
def reminders(active_only: bool = False) -> list[dict]:
    return store.reminder_list(active_only)


@router.post("/reminders", status_code=201)
async def reminder_add(body: ReminderIn) -> dict:
    r = store.reminder_add(body.text, body.due_at, body.recurrence)
    await _changed("reminders")
    return r


@router.delete("/reminders/{rid}")
async def reminder_delete(rid: int) -> dict:
    _404(store.reminder_delete(rid), "lembrete não encontrado")
    await _changed("reminders")
    return {"ok": True}


# ── habitos ──────────────────────────────────────────────────────────────────
class HabitIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    weekly_goal: int = Field(7, ge=1, le=7)


class CheckIn(BaseModel):
    day: date | None = None
    checked: bool = True


@router.get("/habits")
def habits() -> list[dict]:
    return store.habit_list()


@router.post("/habits", status_code=201)
async def habit_add(body: HabitIn) -> dict:
    if store.habit_find(body.name):
        raise HTTPException(409, "Já existe um hábito com esse nome")
    h = store.habit_add(body.name, body.weekly_goal)
    await _changed("habits")
    return h


@router.post("/habits/{hid}/check")
async def habit_check(hid: int, body: CheckIn) -> dict:
    _404(store.habit_get(hid) is not None, "hábito não encontrado")
    store.habit_check(hid, body.day, body.checked)
    await _changed("habits")
    return store.habit_get(hid) or {}


@router.delete("/habits/{hid}")
async def habit_delete(hid: int) -> dict:
    _404(store.habit_delete(hid), "hábito não encontrado")
    await _changed("habits")
    return {"ok": True}


# ── timers ───────────────────────────────────────────────────────────────────
class TimerIn(BaseModel):
    seconds: float = Field(..., gt=0, le=24 * 3600)
    label: str = Field("Timer", max_length=60)
    kind: Literal["timer", "pomodoro"] = "timer"


class TimerAction(BaseModel):
    action: Literal["pause", "resume", "cancel"]


@router.get("/timers")
def timers(recent: bool = False) -> list[dict]:
    return store.timer_list(active_only=not recent)


@router.post("/timers", status_code=201)
async def timer_add(body: TimerIn) -> dict:
    t = (store.timer_start(25 * 60, "Pomodoro", kind="pomodoro") if body.kind == "pomodoro"
         else store.timer_start(body.seconds, body.label or "Timer"))
    await _changed("timers")
    return t


@router.post("/timers/{tid}")
async def timer_action(tid: int, body: TimerAction) -> dict:
    fn = {"pause": store.timer_pause, "resume": store.timer_resume,
          "cancel": lambda i: store.timer_cancel(i) > 0}[body.action]
    _404(fn(tid), "timer ativo não encontrado")
    await _changed("timers")
    return store.timer_get(tid) or {}


# ── copiados ─────────────────────────────────────────────────────────────────
class PinIn(BaseModel):
    pinned: bool


class PauseIn(BaseModel):
    paused: bool


@router.get("/clipboard")
def clip_list(q: str = "", limit: int = 100) -> dict:
    return {"items": store.clip_list(q.strip(), max(1, min(500, limit))),
            "paused": clipboard.is_paused(), "available": clipboard.backend_available()}


@router.post("/clipboard/pause")
def clip_pause(body: PauseIn) -> dict:
    clipboard.set_paused(body.paused)
    return {"paused": clipboard.is_paused()}


@router.patch("/clipboard/{cid}")
def clip_pin(cid: int, body: PinIn) -> dict:
    _404(store.clip_pin(cid, body.pinned))
    return {"ok": True}


@router.delete("/clipboard/{cid}")
def clip_delete(cid: int) -> dict:
    _404(store.clip_delete(cid))
    return {"ok": True}


@router.delete("/clipboard")
def clip_clear(keep_pinned: bool = True) -> dict:
    return {"deleted": store.clip_clear(keep_pinned)}


# ── rotinas ──────────────────────────────────────────────────────────────────
class RoutineIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    triggers: list[str] = Field(default_factory=list, max_length=10)
    steps: list[dict[str, Any]] = Field(..., min_length=1)


def _validated(body: RoutineIn, rid: int | None = None) -> tuple[list[str], list[dict]]:
    try:
        triggers = routines.validate_triggers(body.triggers)
        steps = routines.validate_steps(body.steps)
    except (routines.RoutineError, ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    for other in store.routine_list():
        if other["id"] == rid:
            continue
        if other["name"].lower() == body.name.strip().lower():
            raise HTTPException(409, "Já existe uma rotina com esse nome")
        dup = set(other["triggers"]) & set(triggers)
        if dup:
            raise HTTPException(409, f"Gatilho já usado pela rotina {other['name']}: {', '.join(sorted(dup))}")
    return triggers, steps


@router.get("/routines")
def routine_list() -> dict:
    return {"routines": store.routine_list(), "step_types": list(routines.STEP_TYPES)}


@router.post("/routines", status_code=201)
async def routine_add(body: RoutineIn) -> dict:
    triggers, steps = _validated(body)
    r = store.routine_save(body.name, triggers, steps)
    await _changed("routines")
    return r


@router.put("/routines/{rid}")
async def routine_update(rid: int, body: RoutineIn) -> dict:
    _404(store.routine_get(rid) is not None, "rotina não encontrada")
    triggers, steps = _validated(body, rid)
    r = store.routine_save(body.name, triggers, steps, rid)
    await _changed("routines")
    return r


@router.delete("/routines/{rid}")
async def routine_delete(rid: int) -> dict:
    _404(store.routine_delete(rid), "rotina não encontrada")
    await _changed("routines")
    return {"ok": True}


@router.post("/routines/{rid}/run")
async def routine_run(rid: int) -> dict:
    r = store.routine_get(rid)
    if r is None:
        raise HTTPException(404, "Rotina não encontrada")
    res = await asyncio.to_thread(routines.run, r)
    await hub.publish("ui", "notify", {"toast": res["speech"], "speak": res["speech"], "level": "ok"})
    return res


# ── gravacao de tela ─────────────────────────────────────────────────────────
@router.get("/recorder")
def rec_status() -> dict:
    return {**recorder.status(), "files": recorder.list_recordings()}


@router.post("/recorder/start")
async def rec_start() -> dict:
    try:
        st = await asyncio.to_thread(recorder.start)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    await _changed("recorder")
    return st


@router.post("/recorder/stop")
async def rec_stop() -> dict:
    st = await asyncio.to_thread(recorder.stop)
    await _changed("recorder")
    return st


# ── ciclo de vida ────────────────────────────────────────────────────────────
async def startup() -> None:
    scheduler.start()
    clipboard.start()


async def shutdown() -> None:
    await scheduler.stop()
    await clipboard.stop()
    await asyncio.to_thread(recorder.stop)
