"""
Testes de memória, sessão, persistência e RAG — 80 casos.
"""
from __future__ import annotations
import sys, os, time
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest


# ══════════════════════════════════════════════════════════════════════════════
# MEMORY SERVICE
# ══════════════════════════════════════════════════════════════════════════════

class TestMemoryService:
    """API real do services.memory_service (os testes antigos usavam
    get_memory_service, que nao existe, e eram pulados)."""

    def test_salva_e_le_por_sessao(self):
        from services import memory_service as ms
        sid = f"t-mem-{time.time_ns()}"
        ms.save_memory(sid, "qual o meu editor?", "VS Code, senhor.")
        assert ("qual o meu editor?", "VS Code, senhor.") in ms.get_memory(sid, limit=5)

    def test_limpar_sessao(self):
        from services import memory_service as ms
        sid = f"t-clr-{time.time_ns()}"
        ms.save_memory(sid, "a", "b")
        ms.clear_memory(sid)
        assert ms.get_memory(sid) == []

    def test_consolidar_remove_duplicatas(self):
        from services import memory_service as ms
        sid = f"t-dup-{time.time_ns()}"
        for _ in range(3):
            ms.save_memory(sid, "mesma pergunta", "mesma resposta")
        r = ms.consolidate()
        assert r["duplicatas_removidas"] >= 2
        assert ms.get_memory(sid, limit=10).count(("mesma pergunta", "mesma resposta")) == 1

    def test_preferencias(self):
        from services import memory_service as ms
        sid = f"t-pref-{time.time_ns()}"
        ms.set_preference(sid, "musica", "rock")
        assert ms.get_preferences(sid).get("musica") == "rock"


# ══════════════════════════════════════════════════════════════════════════════
# PERSISTENT MEMORY
# ══════════════════════════════════════════════════════════════════════════════

class TestPersistentMemory:
    """memory.persistent_memory (o import antigo, memory.persistent, nao existe)."""

    def test_banco_fora_do_projeto_nos_testes(self):
        from memory import persistent_memory as pm
        projeto = str(Path(__file__).resolve().parents[2])
        assert "jarvis-testes-" in str(pm.DB_PATH) and not str(pm.DB_PATH).startswith(projeto)

    def test_salva_e_le_recentes_em_ordem(self):
        from memory.persistent_memory import PersistentMemory
        m = PersistentMemory()
        sid = f"pm-{time.time_ns()}"
        m.save(sid, "user", "oi")
        m.save(sid, "assistant", "ola, senhor")
        assert [x["content"] for x in m.get_recent(sid)] == ["oi", "ola, senhor"]

    def test_fatos_e_perfil(self):
        from memory.persistent_memory import PersistentMemory
        m = PersistentMemory()
        m.save_fact("o dono se chama Luiz")
        m.update_profile("nome", "Luiz")
        assert "o dono se chama Luiz" in m.get_facts()
        assert m.get_profile().get("nome") == "Luiz"


# ══════════════════════════════════════════════════════════════════════════════
# MEMORY API
# ══════════════════════════════════════════════════════════════════════════════

class TestMemoryAPI:
    def test_get_session_history_nonexistent(self, client):
        r = client.get("/chat/history?session_id=nonexistent_xyz_12345")
        assert r.status_code in (200, 404)


def test_gravar_com_leitura_aberta_nao_trava():
    """Leitura no meio + outra conexão gravando: o INSERT dava "database is locked" na hora."""
    import sqlite3
    from services import memory_service as ms
    for i in range(3):
        ms.save_memory("trava", f"p{i}", "r")
    leitura = ms._conn.execute("SELECT * FROM memory")
    leitura.fetchone()                                       # foto antiga do banco, ainda aberta
    outra = sqlite3.connect(str(ms.DB_PATH))
    outra.execute("DELETE FROM memory WHERE session_id = 'outra'")
    outra.execute("INSERT INTO memory (session_id, message, response) VALUES ('outra', 'x', 'y')")
    outra.commit()
    outra.close()
    ms.save_memory("trava", "depois", "r")
    assert ("depois", "r") in [tuple(x)[:2] for x in ms.get_memory("trava", 10)]     # e ja aparece
    leitura.close()
