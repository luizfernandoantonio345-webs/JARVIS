"""Persistencia da produtividade (SQLite em data/v6.db)."""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta
from typing import Any

from features import storage as db

log = logging.getLogger("jarvis.v6.productivity")

db.schema("""
CREATE TABLE IF NOT EXISTS prod_todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    due TEXT,
    created_at REAL NOT NULL,
    done_at REAL
);
CREATE TABLE IF NOT EXISTS prod_reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    due_at REAL NOT NULL,
    recurrence TEXT NOT NULL DEFAULT 'none',
    active INTEGER NOT NULL DEFAULT 1,
    last_fired REAL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS prod_habits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    weekly_goal INTEGER NOT NULL DEFAULT 7,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS prod_habit_checks (
    habit_id INTEGER NOT NULL REFERENCES prod_habits(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    PRIMARY KEY (habit_id, day)
);
CREATE TABLE IF NOT EXISTS prod_timers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'timer',
    duration REAL NOT NULL,
    ends_at REAL,
    remaining REAL,
    status TEXT NOT NULL DEFAULT 'running',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS prod_clipboard (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    hash TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_prod_clip_hash ON prod_clipboard(hash);
CREATE TABLE IF NOT EXISTS prod_routines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    triggers TEXT NOT NULL DEFAULT '[]',
    steps TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    last_run REAL
);
CREATE TABLE IF NOT EXISTS prod_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
""")

RECURRENCES = ("none", "daily", "weekdays", "weekly", "monthly")


# ── configuracoes simples (chave/valor) ──────────────────────────────────────
def get_setting(key: str, default: Any = None) -> Any:
    row = db.one("SELECT value FROM prod_settings WHERE key = ?", (key,))
    return json.loads(row["value"]) if row else default


def set_setting(key: str, value: Any) -> None:
    db.execute("INSERT INTO prod_settings(key, value) VALUES(?, ?) "
               "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))


# ── tarefas ───────────────────────────────────────────────────────────────────
def todo_add(title: str, due: str | None = None) -> dict:
    tid = db.execute("INSERT INTO prod_todos(title, due, created_at) VALUES(?, ?, ?)",
                     (title.strip(), due, time.time()))
    return db.one("SELECT * FROM prod_todos WHERE id = ?", (tid,)) or {}


def todo_list(include_done: bool = True) -> list[dict]:
    sql = "SELECT * FROM prod_todos"
    if not include_done:
        sql += " WHERE done = 0"
    return db.rows(sql + " ORDER BY done, COALESCE(due, '9999'), id DESC")


def todo_set_done(tid: int, done: bool) -> bool:
    return db.execute("UPDATE prod_todos SET done = ?, done_at = ? WHERE id = ?",
                      (int(done), time.time() if done else None, tid)) > 0


def todo_delete(tid: int) -> bool:
    return db.execute("DELETE FROM prod_todos WHERE id = ?", (tid,)) > 0


# ── lembretes ────────────────────────────────────────────────────────────────
def next_occurrence(due_at: float, recurrence: str, now: float) -> float | None:
    """Proxima ocorrencia estritamente depois de now (None se nao repete)."""
    if recurrence == "none":
        return None
    dt = datetime.fromtimestamp(due_at)
    limit = datetime.fromtimestamp(now)
    for _ in range(4000):  # teto de seguranca (~10 anos de dias)
        if recurrence == "daily":
            dt += timedelta(days=1)
        elif recurrence == "weekly":
            dt += timedelta(weeks=1)
        elif recurrence == "weekdays":
            dt += timedelta(days=1)
            while dt.weekday() >= 5:
                dt += timedelta(days=1)
        elif recurrence == "monthly":
            month = dt.month % 12 + 1
            year = dt.year + (dt.month == 12)
            day = min(dt.day, [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0) else 28,
                               31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
            dt = dt.replace(year=year, month=month, day=day)
        else:
            return None
        if dt > limit:
            return dt.timestamp()
    return None


# Um so sistema de lembretes (docs/v6/ROADMAP.md, item 5): o da v5
# (services/lembretes.py), que e o que fala, avisa no iPhone e responde a
# "feito"/"adia". Antes esta pagina tinha uma lista propria, vazia, enquanto os
# lembretes ditos por voz ficavam na outra. A tabela prod_reminders so serve
# para migrar o que existir para la.
_REC_DIAS = {"none": "", "daily": "0123456", "weekdays": "01234", "monthly": "M"}
_DIAS_REC = {v: k for k, v in _REC_DIAS.items()}
_migrado = False


def _dias_de(recurrence: str, due_at: float) -> str:
    if recurrence == "weekly":
        return str(datetime.fromtimestamp(due_at).weekday())
    return _REC_DIAS[recurrence]


def _rec_de(dias: str) -> str:
    if dias in _DIAS_REC:
        return _DIAS_REC[dias]
    if len(dias) == 1:
        return "weekly"
    from services import lembretes
    return lembretes._falar_dias(dias)      # "toda segunda e quarta": a pagina mostra o texto


def _migrar() -> None:
    global _migrado
    if _migrado:
        return
    _migrado = True
    from services import lembretes
    for r in db.rows("SELECT * FROM prod_reminders WHERE active = 1"):
        lembretes.criar(r["text"], r["due_at"], dias=_dias_de(r["recurrence"], r["due_at"]))
        db.execute("DELETE FROM prod_reminders WHERE id = ?", (r["id"],))
        log.info("[V6] lembrete migrado para o sistema unico: %s", r["text"])


def _como_v6(row) -> dict:
    rid, texto, quando, criado, feito, dias = row
    return {"id": rid, "text": texto, "due_at": quando, "recurrence": _rec_de(dias or ""),
            "active": int(feito == 0), "last_fired": None, "created_at": criado}


def reminder_add(text: str, due_at: float, recurrence: str = "none") -> dict:
    if recurrence not in RECURRENCES:
        raise ValueError(f"recorrencia invalida: {recurrence}")
    _migrar()
    from services import lembretes
    lembretes.criar(text.strip(), float(due_at), dias=_dias_de(recurrence, float(due_at)))
    return next(r for r in reminder_list() if r["id"] == lembretes.ultimo_id)


def reminder_list(active_only: bool = False) -> list[dict]:
    _migrar()
    from services import lembretes
    sql = "SELECT id, texto, quando, criado, feito, dias FROM lembretes"
    if active_only:
        sql += " WHERE feito = 0"
    with lembretes._conn() as c:
        rows = c.execute(sql + " ORDER BY feito, quando").fetchall()
    return [_como_v6(r) for r in rows]


def reminder_delete(rid: int) -> bool:
    from services import lembretes
    with lembretes._conn() as c:
        return c.execute("DELETE FROM lembretes WHERE id = ?", (rid,)).rowcount > 0


def reminders_due(now: float) -> list[dict]:
    """Nada: quem dispara e o laco da v5 (fala, iPhone). Disparar aqui duplicava."""
    return []


def reminder_mark_fired(rem: dict, now: float) -> None:
    """Mantida para quem ainda chama; o reagendamento e do sistema da v5."""


# ── habitos ──────────────────────────────────────────────────────────────────
def habit_add(name: str, weekly_goal: int = 7) -> dict:
    hid = db.execute("INSERT INTO prod_habits(name, weekly_goal, created_at) VALUES(?, ?, ?)",
                     (name.strip(), max(1, min(7, int(weekly_goal))), time.time()))
    return habit_get(hid) or {}


def habit_delete(hid: int) -> bool:
    return db.execute("DELETE FROM prod_habits WHERE id = ?", (hid,)) > 0


def habit_find(name: str) -> dict | None:
    """Sem ligar para maiusculas e acentos ("meditacao" acha "Meditação")."""
    from features.commands import chave
    alvo = chave(name)
    return next((h for h in db.rows("SELECT * FROM prod_habits") if chave(h["name"]) == alvo), None)


def habit_check(hid: int, day: date | None = None, checked: bool = True) -> None:
    d = (day or date.today()).isoformat()
    if checked:
        db.execute("INSERT OR IGNORE INTO prod_habit_checks(habit_id, day) VALUES(?, ?)", (hid, d))
    else:
        db.execute("DELETE FROM prod_habit_checks WHERE habit_id = ? AND day = ?", (hid, d))


def _habit_stats(h: dict, today: date) -> dict:
    days = {r["day"] for r in db.rows("SELECT day FROM prod_habit_checks WHERE habit_id = ?", (h["id"],))}
    # sequencia: dias seguidos ate hoje; se hoje ainda nao foi marcado, conta ate ontem
    streak = 0
    cursor = today if today.isoformat() in days else today - timedelta(days=1)
    while cursor.isoformat() in days:
        streak += 1
        cursor -= timedelta(days=1)
    week_start = today - timedelta(days=today.weekday())
    week = sum(1 for i in range(7) if (week_start + timedelta(days=i)).isoformat() in days)
    last7 = [(today - timedelta(days=6 - i)).isoformat() in days for i in range(7)]
    return {**h, "streak": streak, "week_count": week, "done_today": today.isoformat() in days,
            "goal_met": week >= h["weekly_goal"], "last7": last7}


def habit_get(hid: int, today: date | None = None) -> dict | None:
    h = db.one("SELECT * FROM prod_habits WHERE id = ?", (hid,))
    return _habit_stats(h, today or date.today()) if h else None


def habit_list(today: date | None = None) -> list[dict]:
    t = today or date.today()
    return [_habit_stats(h, t) for h in db.rows("SELECT * FROM prod_habits ORDER BY name")]


# ── timers ───────────────────────────────────────────────────────────────────
def timer_start(seconds: float, label: str = "Timer", kind: str = "timer") -> dict:
    now = time.time()
    tid = db.execute("INSERT INTO prod_timers(label, kind, duration, ends_at, status, created_at) "
                     "VALUES(?, ?, ?, ?, 'running', ?)", (label, kind, float(seconds), now + seconds, now))
    return timer_get(tid) or {}


def _timer_view(t: dict, now: float) -> dict:
    if t["status"] == "running":
        left = max(0.0, (t["ends_at"] or now) - now)
    elif t["status"] == "paused":
        left = t["remaining"] or 0.0
    else:
        left = 0.0
    return {**t, "seconds_left": round(left, 1)}


def timer_get(tid: int) -> dict | None:
    t = db.one("SELECT * FROM prod_timers WHERE id = ?", (tid,))
    return _timer_view(t, time.time()) if t else None


def timer_list(active_only: bool = True) -> list[dict]:
    now = time.time()
    sql = "SELECT * FROM prod_timers"
    if active_only:
        sql += " WHERE status IN ('running', 'paused')"
    else:
        sql += " WHERE status IN ('running', 'paused') OR created_at > ?"
    params = () if active_only else (now - 86400,)
    return [_timer_view(t, now) for t in db.rows(sql + " ORDER BY id DESC", params)]


def timer_pause(tid: int) -> bool:
    t = timer_get(tid)
    if not t or t["status"] != "running":
        return False
    db.execute("UPDATE prod_timers SET status = 'paused', remaining = ?, ends_at = NULL WHERE id = ?",
               (t["seconds_left"], tid))
    return True


def timer_resume(tid: int) -> bool:
    t = timer_get(tid)
    if not t or t["status"] != "paused":
        return False
    db.execute("UPDATE prod_timers SET status = 'running', ends_at = ?, remaining = NULL WHERE id = ?",
               (time.time() + (t["remaining"] or 0), tid))
    return True


def timer_cancel(tid: int | None = None) -> int:
    if tid is None:
        return db.execute("UPDATE prod_timers SET status = 'cancelled' WHERE status IN ('running', 'paused')")
    return db.execute("UPDATE prod_timers SET status = 'cancelled' WHERE id = ? AND status IN ('running', 'paused')",
                      (tid,))


def timers_due(now: float) -> list[dict]:
    return db.rows("SELECT * FROM prod_timers WHERE status = 'running' AND ends_at <= ?", (now,))


def timer_finish(tid: int) -> None:
    db.execute("UPDATE prod_timers SET status = 'done', ends_at = ? WHERE id = ?", (time.time(), tid))


# ── area de transferencia ────────────────────────────────────────────────────
CLIPBOARD_LIMIT = 500


def clip_add(content: str, digest: str) -> dict | None:
    """Guarda se for diferente do ultimo item. Mantem no maximo 500 (fixados nao saem)."""
    last = db.one("SELECT hash FROM prod_clipboard ORDER BY id DESC LIMIT 1")
    if last and last["hash"] == digest:
        return None
    cid = db.execute("INSERT INTO prod_clipboard(content, hash, created_at) VALUES(?, ?, ?)",
                     (content, digest, time.time()))
    db.execute(
        "DELETE FROM prod_clipboard WHERE pinned = 0 AND id NOT IN "
        "(SELECT id FROM prod_clipboard ORDER BY pinned DESC, id DESC LIMIT ?)", (CLIPBOARD_LIMIT,))
    return db.one("SELECT * FROM prod_clipboard WHERE id = ?", (cid,))


def clip_list(query: str = "", limit: int = 100) -> list[dict]:
    if query:
        return db.rows("SELECT * FROM prod_clipboard WHERE content LIKE ? ESCAPE '\\' "
                       "ORDER BY pinned DESC, id DESC LIMIT ?",
                       ("%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",
                        limit))
    return db.rows("SELECT * FROM prod_clipboard ORDER BY pinned DESC, id DESC LIMIT ?", (limit,))


def clip_pin(cid: int, pinned: bool) -> bool:
    return db.execute("UPDATE prod_clipboard SET pinned = ? WHERE id = ?", (int(pinned), cid)) > 0


def clip_delete(cid: int) -> bool:
    return db.execute("DELETE FROM prod_clipboard WHERE id = ?", (cid,)) > 0


def clip_clear(keep_pinned: bool = True) -> int:
    return db.execute("DELETE FROM prod_clipboard" + (" WHERE pinned = 0" if keep_pinned else ""))


# ── rotinas ──────────────────────────────────────────────────────────────────
def _routine_view(r: dict) -> dict:
    return {**r, "triggers": json.loads(r["triggers"]), "steps": json.loads(r["steps"])}


def routine_save(name: str, triggers: list[str], steps: list[dict], rid: int | None = None) -> dict:
    payload = (name.strip(), json.dumps(triggers, ensure_ascii=False), json.dumps(steps, ensure_ascii=False))
    if rid is None:
        rid = db.execute("INSERT INTO prod_routines(name, triggers, steps, created_at) VALUES(?, ?, ?, ?)",
                         (*payload, time.time()))
    else:
        db.execute("UPDATE prod_routines SET name = ?, triggers = ?, steps = ? WHERE id = ?", (*payload, rid))
    return routine_get(rid) or {}


def routine_get(rid: int) -> dict | None:
    r = db.one("SELECT * FROM prod_routines WHERE id = ?", (rid,))
    return _routine_view(r) if r else None


def routine_find(name: str) -> dict | None:
    from features.commands import chave
    alvo = chave(name)
    r = next((x for x in db.rows("SELECT * FROM prod_routines") if chave(x["name"]) == alvo), None)
    return _routine_view(r) if r else None


def routine_list() -> list[dict]:
    return [_routine_view(r) for r in db.rows("SELECT * FROM prod_routines ORDER BY name")]


def routine_delete(rid: int) -> bool:
    return db.execute("DELETE FROM prod_routines WHERE id = ?", (rid,)) > 0


def routine_touch(rid: int) -> None:
    db.execute("UPDATE prod_routines SET last_run = ? WHERE id = ?", (time.time(), rid))
