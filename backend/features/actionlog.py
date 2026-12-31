"""
Log das acoes que a Sexta-Feira faz: da v6 (limpeza, encerrar processo, desativar
inicializacao, atalhos) e da conversa (area "friday": ferramentas e regras
fixas). Uma linha por acao, em data/v6.db, tambem no log do backend. Nunca
grava segredo: so o que foi feito e o resultado. Ficam as ultimas MAX_ROWS.
"""
from __future__ import annotations

import json
import logging
import re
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
MAX_DETALHE = 8000
OCULTO = "(oculto)"
_SIGILO = re.compile(r"\b(senhas?|password|cvv|pin|cart[aã]o de (?:cr[eé]dito|d[eé]bito)|tokens?|api[ _-]?key|"
                     r"c[oó]digo de (?:verifica\w+|acesso|seguran\w+))\b|\bsk-\w{8,}|\b(?:\d[ .-]?){13,16}\b", re.I)


def _sem_segredo(x: Any) -> Any:
    """Troca por "(oculto)" o texto falado que cita senha, cartao ou codigo."""
    if isinstance(x, dict):
        return {k: _sem_segredo(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_sem_segredo(v) for v in x]
    return OCULTO if isinstance(x, str) and _SIGILO.search(x) else x


def record(area: str, action: str, detail: dict[str, Any], *, dry_run: bool, ok: bool = True) -> int | None:
    """Grava e devolve o numero da linha (None se nao gravou)."""
    if area == "friday":                         # fala livre do Senhor: pode ter senha no meio
        detail = _sem_segredo(detail)
    payload = json.dumps(detail, ensure_ascii=False, default=str)
    if len(payload) > MAX_DETALHE:               # cortar no meio deixaria um JSON que nao abre
        payload = json.dumps({"cortado": payload[:MAX_DETALHE // 2]}, ensure_ascii=False)
    log.info("[ACAO] %s.%s dry_run=%s ok=%s %s", area, action, dry_run, ok, payload[:300])
    try:
        rid = db.execute("INSERT INTO v6_action_log(ts, area, action, dry_run, ok, detail) VALUES(?, ?, ?, ?, ?, ?)",
                         (time.time(), area, action, int(dry_run), int(ok), payload))
        db.execute("DELETE FROM v6_action_log WHERE id NOT IN "
                   "(SELECT id FROM v6_action_log ORDER BY id DESC LIMIT ?)", (MAX_ROWS,))
        return rid
    except Exception as exc:  # o log nunca derruba a acao
        log.warning("[ACAO] falha ao gravar log: %s", exc)
        return None


def _abrir(rows: list[dict]) -> list[dict]:
    for r in rows:
        try:
            d = json.loads(r["detail"])
        except ValueError:                       # linha antiga, cortada no meio
            d = {}
        r["detail"] = d if isinstance(d, dict) else {"valor": d}
    return rows


def recent(area: str | None = None, limit: int = 100) -> list[dict]:
    sql = "SELECT * FROM v6_action_log"
    params: tuple = ()
    if area:
        sql, params = sql + " WHERE area = ?", (area,)
    return _abrir(db.rows(sql + " ORDER BY id DESC LIMIT ?", (*params, max(1, min(500, limit)))))


def entre(ini: float, fim: float, areas: tuple[str, ...], limit: int = 500) -> list[dict]:
    """O que foi feito de verdade (sem as simulacoes) no periodo, do mais novo ao mais antigo."""
    return _abrir(db.rows(f"SELECT * FROM v6_action_log WHERE dry_run = 0 AND ts >= ? AND ts < ? AND area IN "
                          f"({','.join('?' * len(areas))}) ORDER BY id DESC LIMIT ?",
                          (ini, fim, *areas, max(1, min(MAX_ROWS, limit)))))
