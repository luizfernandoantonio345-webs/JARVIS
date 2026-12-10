"""
Banco SQLite dos recursos da v6.

O projeto nao usa ORM: cada modulo abre o seu sqlite3. A v6 segue o mesmo
padrao com um arquivo proprio (data/v6.db), para nunca mexer no esquema dos
bancos da v5. Cada modulo registra o seu DDL com `schema()`; as tabelas sao
criadas na primeira conexao (CREATE TABLE IF NOT EXISTS, sem migracao
destrutiva).

JARVIS_V6_DB troca o caminho (os testes usam um arquivo temporario).
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_DEFAULT = Path(__file__).resolve().parent.parent / "data" / "v6.db"
_schemas: list[str] = []
_lock = threading.RLock()
_initialized: set[str] = set()


def db_path() -> Path:
    return Path(os.getenv("JARVIS_V6_DB") or _DEFAULT)


def schema(ddl: str) -> None:
    """Registra DDL de um modulo. Idempotente."""
    if ddl not in _schemas:
        _schemas.append(ddl)
        _initialized.clear()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Conexao com row_factory=Row; commit no fim, rollback em erro."""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        conn = sqlite3.connect(path, timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            key = str(path)
            if key not in _initialized:
                for ddl in _schemas:
                    conn.executescript(ddl)
                _initialized.add(key)
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def rows(sql: str, params: tuple | dict = ()) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def one(sql: str, params: tuple | dict = ()) -> dict | None:
    with connect() as c:
        r = c.execute(sql, params).fetchone()
        return dict(r) if r else None


def execute(sql: str, params: tuple | dict = ()) -> int:
    """Executa e devolve lastrowid (INSERT) ou rowcount (UPDATE/DELETE)."""
    with connect() as c:
        cur = c.execute(sql, params)
        if sql.lstrip().upper().startswith("INSERT"):
            return cur.lastrowid or 0
        return cur.rowcount


def reset_for_tests() -> None:
    _initialized.clear()
