"""
Agendador da produtividade: um laco asyncio que acorda a cada segundo,
dispara timers vencidos e lembretes devidos e reagenda os recorrentes.

Ao religar o backend, o que venceu enquanto ele estava desligado dispara uma
vez no primeiro tique (lembrete recorrente avanca para a proxima data).
"""
from __future__ import annotations

import asyncio
import logging
import time

from . import store
from .notify import notify

log = logging.getLogger("jarvis.productivity.scheduler")

TICK_S = 1.0
POMODORO_BREAK_S = 5 * 60

_task: asyncio.Task | None = None


def tick(now: float | None = None) -> dict:
    """Um passo do agendador (sincrono, testavel). Devolve o que disparou."""
    now = now or time.time()
    fired: dict[str, list[int]] = {"timers": [], "reminders": []}

    for t in store.timers_due(now):
        store.timer_finish(t["id"])
        fired["timers"].append(t["id"])
        if t["kind"] == "pomodoro":
            notify("Pomodoro", "Foco concluído. Pausa de 5 minutos.", extra={"timer": t["id"]})
            store.timer_start(POMODORO_BREAK_S, "Pausa do pomodoro", kind="pomodoro_break")
        elif t["kind"] == "pomodoro_break":
            notify("Pomodoro", "Pausa encerrada. Hora de voltar.", extra={"timer": t["id"]})
        else:
            notify("Timer", f"{t['label']} terminou.", extra={"timer": t["id"]})

    for r in store.reminders_due(now):
        store.reminder_mark_fired(r, now)
        fired["reminders"].append(r["id"])
        notify("Lembrete", r["text"], extra={"reminder": r["id"]})

    return fired


async def _loop() -> None:
    while True:
        try:
            fired = await asyncio.to_thread(tick)
            if fired["timers"] or fired["reminders"]:
                from features.hub import hub
                await hub.publish("ui", "productivity.changed", fired)
        except Exception as exc:
            log.warning("[SCHED] tique falhou: %s", exc)
        await asyncio.sleep(TICK_S)


def start() -> None:
    global _task
    if _task is None:
        _task = asyncio.get_running_loop().create_task(_loop())
        log.info("[SCHED] agendador de timers e lembretes ativo")


async def stop() -> None:
    global _task
    if _task:
        _task.cancel()
        _task = None
