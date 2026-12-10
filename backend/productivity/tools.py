"""
Produtividade como ferramentas do laco de agente (core/tool_registry).
Importado so com FEATURE_PRODUCTIVITY ligada.
"""
from __future__ import annotations

import json
import time
from datetime import datetime

from core.tool_registry import tool

from . import recorder, routines, store


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


@tool(name="todo_add", action_type="file_write",
      description="Adiciona uma tarefa a lista de afazeres do usuario.",
      parameters={"type": "object", "properties": {
          "title": {"type": "string", "description": "texto da tarefa"},
          "due": {"type": "string", "description": "data limite opcional, AAAA-MM-DD"}},
          "required": ["title"]})
def todo_add(title: str, due: str | None = None) -> str:
    return _j(store.todo_add(title, due))


@tool(name="todo_list", read_only=True,
      description="Lista as tarefas do usuario (pendentes primeiro).",
      parameters={"type": "object", "properties": {
          "include_done": {"type": "boolean", "description": "incluir concluidas"}}})
def todo_list(include_done: bool = False) -> str:
    return _j(store.todo_list(include_done))


@tool(name="todo_complete", action_type="file_write",
      description="Marca uma tarefa como concluida pelo id.",
      parameters={"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]})
def todo_complete(id: int) -> str:  # noqa: A002 - nome do parametro e o do schema
    return "ok" if store.todo_set_done(int(id), True) else "ERRO: tarefa nao encontrada"


@tool(name="reminder_add", action_type="file_write",
      description=("Cria um lembrete com notificacao no PC e no app. Use 'when' em ISO 8601 "
                   "(AAAA-MM-DDTHH:MM, horario local) ou 'in_minutes'."),
      parameters={"type": "object", "properties": {
          "text": {"type": "string"},
          "when": {"type": "string", "description": "AAAA-MM-DDTHH:MM local"},
          "in_minutes": {"type": "number"},
          "recurrence": {"type": "string", "enum": list(store.RECURRENCES)}},
          "required": ["text"]})
def reminder_add(text: str, when: str | None = None, in_minutes: float | None = None,
                 recurrence: str = "none") -> str:
    if in_minutes is not None:
        due = time.time() + float(in_minutes) * 60
    elif when:
        try:
            due = datetime.fromisoformat(when).timestamp()
        except ValueError:
            return "ERRO: 'when' deve ser AAAA-MM-DDTHH:MM"
    else:
        return "ERRO: informe 'when' ou 'in_minutes'"
    return _j(store.reminder_add(text, due, recurrence))


@tool(name="reminder_list", read_only=True,
      description="Lista os lembretes ativos.",
      parameters={"type": "object", "properties": {}})
def reminder_list() -> str:
    return _j(store.reminder_list(active_only=True))


@tool(name="habit_check", action_type="file_write",
      description="Marca um habito como feito hoje e devolve a sequencia (streak).",
      parameters={"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]})
def habit_check(name: str) -> str:
    h = store.habit_find(name)
    if not h:
        return f"ERRO: habito {name!r} nao existe. Existentes: {[x['name'] for x in store.habit_list()]}"
    store.habit_check(h["id"])
    return _j(store.habit_get(h["id"]))


@tool(name="habit_list", read_only=True,
      description="Lista habitos com sequencia atual e progresso da meta semanal.",
      parameters={"type": "object", "properties": {}})
def habit_list() -> str:
    return _j(store.habit_list())


@tool(name="timer_start", action_type="file_write",
      description="Inicia um timer. kind='pomodoro' faz 25 min de foco seguidos de 5 de pausa.",
      parameters={"type": "object", "properties": {
          "minutes": {"type": "number"}, "label": {"type": "string"},
          "kind": {"type": "string", "enum": ["timer", "pomodoro"]}},
          "required": ["minutes"]})
def timer_start(minutes: float, label: str = "Timer", kind: str = "timer") -> str:
    if kind == "pomodoro":
        return _j(store.timer_start(25 * 60, "Pomodoro", kind="pomodoro"))
    if not 0 < float(minutes) <= 1440:
        return "ERRO: minutos entre 0 e 1440"
    return _j(store.timer_start(float(minutes) * 60, label))


@tool(name="timer_list", read_only=True,
      description="Timers ativos com segundos restantes.",
      parameters={"type": "object", "properties": {}})
def timer_list() -> str:
    return _j(store.timer_list())


@tool(name="clipboard_search", read_only=True,
      description="Busca no historico do que o usuario copiou (area de transferencia).",
      parameters={"type": "object", "properties": {
          "query": {"type": "string"}, "limit": {"type": "integer"}}})
def clipboard_search(query: str = "", limit: int = 10) -> str:
    items = store.clip_list(query, max(1, min(50, int(limit))))
    return _j([{"id": i["id"], "content": i["content"][:500], "pinned": bool(i["pinned"])} for i in items])


@tool(name="routine_list", read_only=True,
      description="Lista as rotinas do usuario com gatilhos e passos.",
      parameters={"type": "object", "properties": {}})
def routine_list() -> str:
    return _j(store.routine_list())


@tool(name="routine_run", action_type="file_write",
      description="Executa uma rotina pelo nome (abre apps/URLs, inicia timers, notifica...).",
      parameters={"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]})
def routine_run(name: str) -> str:
    r = store.routine_find(name)
    if not r:
        return f"ERRO: rotina {name!r} nao existe"
    return _j(routines.run(r))


@tool(name="screen_record", action_type="file_write",
      description="Controla a gravacao de tela: action = start | stop | status.",
      parameters={"type": "object", "properties": {
          "action": {"type": "string", "enum": ["start", "stop", "status"]}}, "required": ["action"]})
def screen_record(action: str) -> str:
    try:
        if action == "start":
            return _j(recorder.start())
        if action == "stop":
            return _j(recorder.stop())
        return _j(recorder.status())
    except RuntimeError as exc:
        return f"ERRO: {exc}"
