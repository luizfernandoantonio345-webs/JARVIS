"""Historico das conversas (SQLite, memory.db).

Cada sessao tem o seu, menos as do dono: a janela do PC, a voz sem janela e o
iPhone tem cada um a sua sessao (o "sim" de uma confirmacao nao passa de um
aparelho para outro), mas gravam e leem a MESMA conversa. A sessao entra nela
com entrar(); sessao tecnica (prova, rotina, teste) nunca entra.

O `id` da linha e o numero de sequencia que as telas usam para pedir o que
faltou. `tela=1`: resposta pronta (hora, comando) que so aparece nas telas; nao
vai ao modelo, como sempre foi.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Dict, Iterator, List

from config import get_config

log = logging.getLogger("jarvis.sessao")

SYSTEM_PROMPT = "You are Friday, a personal AI assistant. Be helpful, concise, and professional."

_SESSION_HISTORY_CAP = int(os.getenv("SESSION_HISTORY_CAP", "40"))
_DONO_CAP = max(200, int(os.getenv("JARVIS_CONVERSA_MAX", "2000") or 2000))   # todas as conversas do dono
_DB_PATH = Path(get_config().memory_db_path)
_MAX_APARELHOS = 30
_VOZ = "voz_local"                       # a escuta sem janela: sempre do dono
_TECNICA = re.compile(r"(?:prova|rotina|teste?|default|multi-agent)(?:$|[-_])", re.I)
_SESSAO_OK = re.compile(r"[\w-]{4,80}")

_trava = threading.RLock()
ouvintes: List[Callable[[], None]] = []  # avisados quando a conversa do dono muda
_feitas: Dict[str, deque] = {}           # sessao -> (quando, pergunta) que ja foi para o historico


def _preparar(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS session_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            conversa TEXT NOT NULL DEFAULT '',
            tela INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    colunas = {r[1] for r in conn.execute("PRAGMA table_info(session_messages)")}
    if "conversa" not in colunas:        # banco de antes: so acrescenta, nada se perde
        conn.execute("ALTER TABLE session_messages ADD COLUMN conversa TEXT NOT NULL DEFAULT ''")
        conn.execute("UPDATE session_messages SET conversa = 'dono-1' WHERE session_id = ?", (_VOZ,))
    if "tela" not in colunas:
        conn.execute("ALTER TABLE session_messages ADD COLUMN tela INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_session_messages_session_id_id ON session_messages(session_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_session_messages_conversa ON session_messages(conversa, id)")
    conn.execute("CREATE TABLE IF NOT EXISTS conversa_dono (um INTEGER PRIMARY KEY CHECK (um = 1), numero INTEGER NOT NULL)")
    if not conn.execute("SELECT 1 FROM conversa_dono").fetchone():     # so escreve uma vez: ler nao pode travar o banco
        conn.execute("INSERT OR IGNORE INTO conversa_dono VALUES (1, 1)")
    conn.execute("CREATE TABLE IF NOT EXISTS conversa_aparelhos (sessao TEXT PRIMARY KEY, nome TEXT NOT NULL, visto REAL NOT NULL)")


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH), check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    with _trava:
        _preparar(conn)
        conn.commit()
    return conn


@contextmanager
def _escrever() -> Iterator[sqlite3.Connection]:
    """Uma escrita por vez, inteira ou nada (vale tambem entre processos)."""
    with _trava:
        conn = _get_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            with conn:
                yield conn
        finally:
            conn.close()


@contextmanager
def _ler() -> Iterator[sqlite3.Connection]:
    conn = _get_conn()
    try:
        yield conn
    finally:
        conn.close()


# ── A conversa do dono ───────────────────────────────────────────────────────

def ligado() -> bool:
    return os.getenv("JARVIS_MESMA_CONVERSA", "1").strip() != "0"


def _atual(conn: sqlite3.Connection) -> str:
    return f"dono-{conn.execute('SELECT numero FROM conversa_dono').fetchone()[0]}"


def _conversa(conn: sqlite3.Connection, sessao: str) -> str:
    """A conversa do dono, ou "" se esta sessao tem a sua propria."""
    if not ligado() or not sessao:
        return ""
    if sessao != _VOZ and not conn.execute("SELECT 1 FROM conversa_aparelhos WHERE sessao = ?", (sessao,)).fetchone():
        return ""
    return _atual(conn)


def _onde(conn: sqlite3.Connection, sessao: str) -> tuple[str, str]:
    c = _conversa(conn, sessao)
    return ("conversa = ?", c) if c else ("session_id = ?", sessao)


def conversa_de(sessao: str) -> str:
    with _ler() as conn:
        return _conversa(conn, sessao)


def tecnica(sessao: str) -> bool:
    return not _SESSAO_OK.fullmatch(sessao or "") or bool(_TECNICA.match(sessao))


def entrar(sessao: str, nome: str) -> bool:
    """Este aparelho passa a usar a conversa do dono. O historico que ele ja
    tinha vai junto (na primeira conversa, na ordem em que aconteceu)."""
    if not ligado() or tecnica(sessao):
        return False
    with _escrever() as conn:
        novo = conn.execute("INSERT OR IGNORE INTO conversa_aparelhos VALUES (?, ?, ?)",
                            (sessao, nome, time.time())).rowcount
        if novo:
            conn.execute("UPDATE session_messages SET conversa = 'dono-1' WHERE session_id = ? AND conversa = ''", (sessao,))
            conn.execute("DELETE FROM conversa_aparelhos WHERE sessao NOT IN "
                         "(SELECT sessao FROM conversa_aparelhos ORDER BY visto DESC, rowid DESC LIMIT ?)", (_MAX_APARELHOS,))
        else:
            conn.execute("UPDATE conversa_aparelhos SET nome = ?, visto = ? WHERE sessao = ?", (nome, time.time(), sessao))
    return True


def aparelhos() -> Dict[str, str]:
    """sessao -> nome do aparelho, com a voz sem janela."""
    with _ler() as conn:
        lista = {r["sessao"]: r["nome"] for r in conn.execute("SELECT sessao, nome FROM conversa_aparelhos")}
    return {**lista, _VOZ: "PC"}


def nova_conversa() -> str:
    """Comeca outra. A anterior continua guardada."""
    with _escrever() as conn:
        conn.execute("UPDATE conversa_dono SET numero = numero + 1")
        return _atual(conn)


def mensagens(conversa: str = "", desde: int = 0, limite: int = 40) -> dict:
    """O que as telas mostram: as ultimas, ou o que veio depois de `desde` se a
    tela ja esta na conversa atual. {'conversa', 'trocou', 'mensagens', 'mais'}"""
    with _ler() as conn:
        atual = _atual(conn)
        trocou = conversa != atual
        sql = "SELECT id, session_id, role, content, CAST(strftime('%s', created_at) AS INTEGER) AS ts FROM session_messages WHERE conversa = ? "
        if trocou:
            linhas = conn.execute(sql + "ORDER BY id DESC LIMIT ?", (atual, limite)).fetchall()[::-1]
        else:
            linhas = conn.execute(sql + "AND id > ? ORDER BY id LIMIT ?", (atual, desde, limite)).fetchall()
    return {"conversa": atual, "trocou": trocou, "mais": not trocou and len(linhas) == limite,
            "mensagens": [dict(r) for r in linhas]}


# ── Gravar e ler ─────────────────────────────────────────────────────────────

def _podar(conn: sqlite3.Connection, sessao: str, conversa: str) -> None:
    onde, valor, teto = (("conversa <> ?", "", _DONO_CAP) if conversa else
                         ("conversa = '' AND session_id = ?", sessao, _SESSION_HISTORY_CAP))
    conn.execute(f"DELETE FROM session_messages WHERE {onde} AND id <= "
                 f"(SELECT id FROM session_messages WHERE {onde} ORDER BY id DESC LIMIT 1 OFFSET ?)", (valor, valor, teto))


_so_em_memoria: Dict[str, deque] = {}            # conversa privada: nunca toca o disco


def _gravar(sessao: str, linhas: List[tuple[str, str]], tela: int = 0) -> None:
    from services.memory_service import privada
    if privada(sessao):
        if not tela:
            _so_em_memoria.setdefault(sessao, deque(maxlen=20)).extend(linhas)
        return
    _so_em_memoria.pop(sessao, None)             # voltou a guardar: o trecho privado nao segue como contexto
    with _escrever() as conn:
        c = _conversa(conn, sessao)
        if tela and not c:
            return
        conn.executemany("INSERT INTO session_messages (session_id, role, content, conversa, tela) VALUES (?, ?, ?, ?, ?)",
                         [(sessao, papel, texto, c, tela) for papel, texto in linhas])
        _podar(conn, sessao, c)
        if c and not tela:
            fila = _feitas.setdefault(sessao, deque(maxlen=10))
            fila.extend((time.time(), texto) for papel, texto in linhas if papel == "user")
    if c and linhas[-1][0] == "assistant":
        _avisar()


def _avisar() -> None:
    for f in list(ouvintes):
        try:
            f()
        except Exception as e:
            log.warning("[CONVERSA] aviso as telas falhou: %s", e)


def get_history(session_id: str) -> List[Dict[str, str]]:
    """As ultimas mensagens que valem de contexto para o modelo (copia)."""
    with _ler() as conn:
        onde, valor = _onde(conn, session_id)
        linhas = conn.execute(f"SELECT role, content FROM session_messages WHERE {onde} AND tela = 0 "
                              "ORDER BY id DESC LIMIT ?", (valor, _SESSION_HISTORY_CAP)).fetchall()
    salvas = [{"role": r["role"], "content": r["content"]} for r in reversed(linhas)]
    return salvas + [{"role": p, "content": t} for p, t in _so_em_memoria.get(session_id, ())]


def append_message(session_id: str, role: str, content: str) -> None:
    _gravar(session_id, [(role, content)])


def append_turno(session_id: str, pergunta: str, resposta: str) -> None:
    """Pergunta e resposta juntas: dois aparelhos ao mesmo tempo nao se misturam."""
    _gravar(session_id, [("user", pergunta), ("assistant", resposta)])


def mostrar_nas_telas(session_id: str, pergunta: str, resposta: str) -> None:
    """Turno que nao foi para o historico (resposta pronta): so para as telas."""
    _gravar(session_id, [("user", pergunta[:4000]), ("assistant", resposta[:8000])], tela=1)


def ja_gravado(session_id: str, pergunta: str) -> bool:
    """O turno que acabou ja esta no historico? (vale uma vez)"""
    with _trava:
        fila = _feitas.get(session_id)
        while fila and time.time() - fila[0][0] > 60:
            fila.popleft()
        if not fila:
            return False
        # texto diferente: um extra reescreveu o pedido ("faz igual ontem")
        fila.remove(next((x for x in fila if x[1] == pergunta), fila[0]))
        return True


def clear_session(session_id: str) -> None:
    with _escrever() as conn:
        onde, valor = _onde(conn, session_id)
        conn.execute(f"DELETE FROM session_messages WHERE {onde}", (valor,))


def delete_session(session_id: str) -> bool:
    """Apaga as mensagens da sessao (do dono: a conversa atual). True se deu certo."""
    try:
        clear_session(session_id)
        return True
    except Exception:
        return False


def message_count(session_id: str) -> int:
    try:
        with _ler() as conn:
            onde, valor = _onde(conn, session_id)
            return conn.execute(f"SELECT COUNT(*) FROM session_messages WHERE {onde} AND tela = 0", (valor,)).fetchone()[0]
    except Exception:
        return 0


class SessionStore:
    """Object-oriented wrapper around the module-level session functions."""

    def get_history(self, session_id: str) -> List[Dict[str, str]]:
        return get_history(session_id)

    def get(self, session_id: str) -> List[Dict[str, str]]:
        return get_history(session_id)

    def add_message(self, session_id: str, role: str, content: str) -> None:
        append_message(session_id, role, content)

    def save(self, session_id: str, role: str, content: str) -> None:
        append_message(session_id, role, content)

    def append(self, session_id: str, role: str, content: str) -> None:
        append_message(session_id, role, content)

    def clear(self, session_id: str) -> None:
        clear_session(session_id)

    def delete(self, session_id: str) -> bool:
        return delete_session(session_id)

    def count(self, session_id: str) -> int:
        return message_count(session_id)


_store: SessionStore | None = None


def get_session_store() -> SessionStore:
    global _store
    if _store is None:
        _store = SessionStore()
    return _store
