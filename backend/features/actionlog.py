"""
Log das acoes da v6 que mexem no sistema (limpeza, encerrar processo,
desativar inicializacao, atalhos). Uma linha por acao, em data/v6.db,
tambem no log do backend. Nunca grava segredo: so o que foi feito e o
resultado.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from . import storage as db

log = logging.getLogger("jarvis.v6.actions")

db.schema("""
CREATE TABLE IF NOT EXISTS v6_action_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    area TEXT NOT NULL,
    action TEXT NOT NULL,
    dry_run INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    detail TEXT NOT NULL
);
""")

MAX_ROWS = 2000


def record(area: str, action: str, detail: dict[str, Any], *, dry_run: bool, ok: bool = True) -> None:
    payload = json.dumps(detail, ensure_ascii=False, default=str)[:8000]
    log.info("[ACAO] %s.%s dry_run=%s ok=%s %s", area, action, dry_run, ok, payload[:300])
    try:
        db.execute("INSERT INTO v6_action_log(ts, area, action, dry_run, ok, detail) VALUES(?, ?, ?, ?, ?, ?)",
                   (time.time(), area, action, int(dry_run), int(ok), payload))
        db.execute("DELETE FROM v6_action_log WHERE id NOT IN "
                   "(SELECT id FROM v6_action_log ORDER BY id DESC LIMIT ?)", (MAX_ROWS,))
    except Exception as exc:  # o log nunca derruba a acao
        log.warning("[ACAO] falha ao gravar log: %s", exc)


def recent(area: str | None = None, limit: int = 100) -> list[dict]:
    sql = "SELECT * FROM v6_action_log"
    params: tuple = ()
    if area:
        sql, params = sql + " WHERE area = ?", (area,)
    rows = db.rows(sql + " ORDER BY id DESC LIMIT ?", (*params, max(1, min(500, limit))))
    for r in rows:
        r["detail"] = json.loads(r["detail"])
    return rows
