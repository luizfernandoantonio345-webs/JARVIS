"""Fila das tarefas longas: na memoria enquanto rodam, no SQLite para sobreviver
a um reinicio. Quem executa, cancela e mostra e o extra `segundo_plano`."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Dict

log = logging.getLogger("jarvis.tasks")

_MAX_TASKS = 200
_TASK_TTL  = 86400  # 24h de persistência
_DB_PATH = Path(os.getenv("JARVIS_TASKS_DB") or Path(__file__).parent.parent / "data" / "tasks.db")
_DB_PATH.parent.mkdir(parents=True, exist_ok=True)

# ── In-memory cache (rápido para tarefas ativas) + SQLite (persistência) ──────
_TASKS: Dict[str, dict] = {}


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id           TEXT PRIMARY KEY,
            type         TEXT NOT NULL,
            payload      TEXT NOT NULL DEFAULT '{}',
            status       TEXT NOT NULL DEFAULT 'pending',
            created_at   REAL NOT NULL,
            started_at   REAL,
            completed_at REAL,
            result       TEXT,
            error        TEXT,
            progress     INTEGER DEFAULT 0,
            progress_msg TEXT DEFAULT ''
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at DESC)")
    conn.commit()
    return conn


def _task_to_dict(row) -> dict:
    d = dict(row)
    for f in ("payload", "result"):
        if d.get(f) and isinstance(d[f], str):
            try:
                d[f] = json.loads(d[f])
            except Exception:
                pass
    return d


def _persist_task(task: dict) -> None:
    """Salva/atualiza tarefa no SQLite."""
    try:
        with _get_conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO tasks
                (id, type, payload, status, created_at, started_at,
                 completed_at, result, error, progress, progress_msg)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (
                task["id"],
                task["type"],
                json.dumps(task.get("payload") or {}),
                task["status"],
                task["created_at"],
                task.get("started_at"),
                task.get("completed_at"),
                json.dumps(task.get("result")) if task.get("result") is not None else None,
                task.get("error"),
                task.get("progress", 0),
                task.get("progress_msg", ""),
            ))
    except Exception as e:
        log.warning("[TASKS] Erro ao persistir tarefa: %s", e)


def _load_tasks_from_db() -> None:
    """Carrega tarefas recentes do SQLite no cache de memória."""
    try:
        with _get_conn() as conn:
            cutoff = time.time() - _TASK_TTL
            rows = conn.execute(
                "SELECT * FROM tasks WHERE created_at > ? ORDER BY created_at DESC LIMIT ?",
                (cutoff, _MAX_TASKS)
            ).fetchall()
        for row in rows:
            task = _task_to_dict(row)
            # Tarefas que estavam "running" quando o processo reiniciou → failed
            if task["status"] in ("running", "pending"):
                task["status"] = "failed"
                task["error"] = "Interrompido por reinício do servidor"
                task["completed_at"] = time.time()
                _persist_task(task)
            _TASKS[task["id"]] = task
        log.info("[TASKS] %d tarefas carregadas do SQLite", len(_TASKS))
    except Exception as e:
        log.warning("[TASKS] Erro ao carregar do SQLite: %s", e)


# Carregar tarefas do DB ao importar o módulo
_load_tasks_from_db()


def _clean_old_tasks() -> None:
    now = time.time()
    expired = [tid for tid, t in list(_TASKS.items()) if now - t["created_at"] > _TASK_TTL]
    for tid in expired:
        _TASKS.pop(tid, None)
    if len(_TASKS) > _MAX_TASKS:
        sorted_by_age = sorted(_TASKS.keys(), key=lambda k: _TASKS[k]["created_at"])
        for tid in sorted_by_age[:len(_TASKS) - _MAX_TASKS]:
            _TASKS.pop(tid, None)
    # Limpar DB também
    try:
        with _get_conn() as conn:
            conn.execute("DELETE FROM tasks WHERE created_at < ?", (now - _TASK_TTL,))
    except Exception:
        pass


def _new_task(task_type: str, payload: dict) -> dict:
    _clean_old_tasks()
    task_id = f"task_{uuid.uuid4().hex[:12]}"
    task = {
        "id": task_id,
        "type": task_type,
        "payload": payload,
        "status": "pending",
        "created_at": time.time(),
        "started_at": None,
        "completed_at": None,
        "result": None,
        "error": None,
        "progress": 0,
        "progress_msg": "",
    }
    _TASKS[task_id] = task
    _persist_task(task)
    return task
