"""Apagar de verdade no SQLite e nos arquivos de texto.

DELETE comum deixa o texto nas paginas livres e no WAL. Aqui: secure_delete,
VACUUM e checkpoint; no indice FTS5, "optimize" (senao as palavras ficam).
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from actions.save_memory import palavras

log = logging.getLogger("jarvis.memoria")


# ── O que procurar ───────────────────────────────────────────────────────────

_ACENTOS = {"a": "aáàâãä", "e": "eéèêë", "i": "iíìîï", "o": "oóòôõö", "u": "uúùûü", "c": "cç", "n": "nñ"}


class Alvo:
    """Texto que fala do assunto: tem TODAS as palavras dele, inteiras ("Ana" nao casa com "Mariana")."""

    def __init__(self, texto: str):
        self.texto = texto.strip()
        self.palavras = palavras(texto)
        # normalizar 50 mil linhas demora; esta regex descarta quase todas antes
        maior = max(self.palavras, key=len, default="")
        self._rapido = re.compile("".join(f"[{_ACENTOS[c]}]" if c in _ACENTOS else re.escape(c) for c in maior), re.I)

    def __bool__(self) -> bool:
        return bool(self.palavras)

    def casa(self, texto) -> bool:
        if not isinstance(texto, str) or not self.palavras or not self._rapido.search(texto):
            return False
        # no JSON a quebra de linha e "\\n" e colaria na palavra seguinte
        return self.palavras <= palavras(texto.replace("\\n", " "))


# ── Tabelas ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Tabela:
    nome: str
    categoria: str
    banco: Callable[[], Path]
    textos: tuple[str, ...]
    ts: str = ""                                 # coluna da data (epoch ou texto em UTC)
    pk: str = "id"
    editar: str = ""                             # coluna que o Senhor pode mudar
    ativo: bool = False                          # tem versoes antigas com ativo=0
    irmas: str = ""                              # coluna que liga as versoes antigas
    sessao: str = ""


def _memoria() -> Path:
    from services import memory_service
    return Path(memory_service.DB_PATH)


def _caderno() -> Path:
    from services import caderno
    return Path(caderno._caminho_db())


def _v6() -> Path:
    from features import storage
    return storage.db_path()


def _antigo() -> Path:
    from memory import persistent_memory
    return Path(persistent_memory.DB_PATH)


def _contatos() -> Path:
    import extras
    return extras.pasta_dados() / "contatos.db"


TABELAS = {t.nome: t for t in (
    Tabela("memory", "conversas", _memoria, ("message", "response"), "created_at", sessao="session_id"),
    Tabela("session_messages", "conversas", _memoria, ("content",), "created_at", sessao="session_id"),
    Tabela("experiencias", "conversas", _caderno, ("pergunta", "resposta"), "ts", sessao="sessao"),
    Tabela("memories", "conversas", _antigo, ("content",), "created_at", sessao="session_id"),
    Tabela("failures", "conversas", _memoria, ("goal_snippet", "error_snippet"), "created_at", sessao="session_id"),
    Tabela("preferences", "preferencias", _memoria, ("key", "value"), "updated_at", editar="value"),
    Tabela("project_context", "preferencias", _memoria, ("name", "content"), "updated_at", editar="content"),
    Tabela("facts", "preferencias", _antigo, ("fact",), "created_at", editar="fact"),
    Tabela("user_profile", "preferencias", _antigo, ("key", "value"), "updated_at", pk="key", editar="value"),
    Tabela("habilidades", "ensinado", _caderno, ("fala", "alvo"), "ts", editar="alvo", ativo=True, irmas="gatilho"),
    Tabela("conhecimento", "ensinado", _caderno, ("pergunta", "resposta"), "ts", editar="resposta", ativo=True, irmas="chave"),
    Tabela("contatos", "contatos", _contatos, ("nome", "email"), pk="chave"),
    Tabela("v6_action_log", "acoes", _v6, ("detail",), "ts"),
)}


@contextmanager
def abrir(caminho: Path) -> Iterator[sqlite3.Connection]:
    c = sqlite3.connect(caminho, timeout=10)
    try:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA secure_delete=ON")
        with c:
            yield c
    finally:
        c.close()


def _existe(c: sqlite3.Connection, tabela: str) -> bool:
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (tabela,)).fetchone())


def epoch(x) -> float:
    if isinstance(x, (int, float)):
        return float(x)
    try:
        return datetime.fromisoformat(str(x)).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0


def linhas(t: Tabela, onde: str = "1", args: tuple = (), limite: int = -1) -> list[sqlite3.Row]:
    if not t.banco().is_file():
        return []
    with abrir(t.banco()) as c:
        if not _existe(c, t.nome):
            return []
        return c.execute(f"SELECT * FROM {t.nome} WHERE {onde} ORDER BY {t.ts or t.pk} DESC LIMIT ?", (*args, limite)).fetchall()


def que_casam(t: Tabela, alvo: Alvo) -> list[sqlite3.Row]:
    return [r for r in linhas(t) if alvo.casa(" ".join(str(r[c] or "") for c in t.textos))]


def apagar(t: Tabela, rows: list[sqlite3.Row]) -> None:
    if not rows:
        return
    with abrir(t.banco()) as c:
        c.executemany(f"DELETE FROM {t.nome} WHERE {t.pk}=?", [(r[t.pk],) for r in rows])


def devolver(t: Tabela, rows: list[sqlite3.Row]) -> None:
    if not rows:
        return
    cols = rows[0].keys()
    with abrir(t.banco()) as c:
        c.executemany(f"INSERT OR IGNORE INTO {t.nome} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [tuple(r) for r in rows])


def compactar(caminho: Path, vacuum: bool = True) -> bool:
    """Tira do arquivo e do WAL o que ja foi apagado, inclusive antes do secure_delete."""
    if not caminho.is_file():
        return True
    c = sqlite3.connect(caminho, timeout=10, isolation_level=None)
    try:
        if vacuum:
            c.execute("VACUUM")
        r = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return not r or r[0] == 0
    except sqlite3.OperationalError as e:
        log.warning("[MEMORIA] compactar %s: %s", caminho.name, e)
        return False
    finally:
        c.close()


# ── Arquivos de texto: log, treino, provas, clipes de voz ────────────────────

def _filtrar(p: Path, sai: Callable[[str], bool]) -> int:
    """Tira as linhas do arquivo, sem trocar de arquivo: o log fica aberto pelo servidor."""
    donos = [h for h in logging.getLogger().handlers if getattr(h, "baseFilename", "") == str(p.resolve())]
    for h in donos:
        h.acquire()
    try:
        with open(p, encoding="utf-8", errors="replace", newline="") as f:
            todas = f.readlines()
        ficam = [x for x in todas if not sai(x)]
        if len(ficam) < len(todas):
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.writelines(ficam)
        return len(todas) - len(ficam)
    except OSError as e:
        log.warning("[MEMORIA] nao limpei %s: %s", p.name, e)
        return 0
    finally:
        for h in donos:
            h.release()


def _logs() -> list[Path]:
    base = Path(os.getenv("JARVIS_LOG_DIR") or Path(__file__).resolve().parents[2] / "logs")
    return sorted(base.glob("jarvis.log*"))


def limpar_logs(ini: float, fim: float) -> None:
    """Pedidos e acoes que o log anotou neste intervalo."""
    a, b = (f"{datetime.fromtimestamp(x):%Y-%m-%d %H:%M:%S}" for x in (ini, fim))
    for p in _logs():
        _filtrar(p, lambda x: a <= x[:19] <= b and bool(re.search(r"\[(?:CMD|ACAO|FERRAMENTA|CONHECIMENTO|HABILIDADE)\]", x)))


def limpar_arquivos(alvo: Alvo) -> None:
    from actions import save_memory as sm
    from services import prova_noturna
    from training import exportar
    from voice_v2 import stt_precise
    for p in [*_logs(), *exportar.PASTA.glob("*.jsonl"), sm.MEMORY_PATH.with_name(sm.MEMORY_PATH.name + ".corrompido")]:
        if p.is_file():
            _filtrar(p, alvo.casa)
    for p in prova_noturna.PASTA.glob("prova-*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            ficam = [c for c in d.get("casos", []) if c.get("cat") != "correcao" or not alvo.casa(json.dumps(c, ensure_ascii=False))]
            if len(ficam) < len(d.get("casos", [])):
                p.write_text(json.dumps({**d, "casos": ficam}, ensure_ascii=False, indent=1), encoding="utf-8")
        except (OSError, ValueError, AttributeError) as e:
            log.warning("[MEMORIA] nao limpei %s: %s", p.name, e)
    for p in stt_precise.CLIPES_DIR.glob("*.json"):
        try:
            if alvo.casa(p.read_text(encoding="utf-8", errors="replace")):
                p.with_suffix(".wav").unlink(missing_ok=True)
                p.unlink(missing_ok=True)
        except OSError as e:
            log.warning("[MEMORIA] nao apaguei %s: %s", p.name, e)
