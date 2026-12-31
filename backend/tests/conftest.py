"""
Configuração global de testes da Sexta-Feira.
Fixtures, marcadores e helpers compartilhados.
"""
from __future__ import annotations

import os
import sys
import hmac
import hashlib
import time
import tempfile
import sqlite3
from pathlib import Path

# Backend no sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# ── Variáveis de ambiente para testes ────────────────────────────────────────
# JARVIS_SECRET_KEY vazio = Guardian desativado (modo aberto, para testes gerais)
os.environ["JARVIS_NO_DOTENV"] = "1"  # nao ler o .env real da maquina
os.environ["JARVIS_NO_DESKTOP"] = "1"   # comandos de PC (abrir app, volume) nao rodam nos testes
import atexit as _atexit
import shutil as _shutil
import tempfile as _tf
# Uma pasta temporaria por execucao, apagada no fim (antes ficavam 7 pastas
# /tmp/jarvis-* por rodada, nunca apagadas).
_TMP = _tf.mkdtemp(prefix="jarvis-testes-")
_atexit.register(_shutil.rmtree, _TMP, ignore_errors=True)


def _sub(nome: str) -> str:
    p = os.path.join(_TMP, nome)
    os.makedirs(p, exist_ok=True)
    return p


os.environ["JARVIS_MEMORY_DB_PATH"] = os.path.join(_sub("mem"), "memory.db")        # nunca o historico real
os.environ["JARVIS_PERSISTENT_DB"] = os.path.join(_sub("pm"), "jarvis_memory.db")
os.environ["JARVIS_CADERNO_DB"] = os.path.join(_sub("caderno"), "caderno.db")                 # nunca o caderno real
os.environ["JARVIS_V6_DB"] = os.path.join(_sub("v6"), "v6.db")                         # nunca o historico de acoes real
os.environ["JARVIS_TASKS_DB"] = os.path.join(_sub("tarefas"), "tasks.db")
os.environ["JARVIS_EXTRAS_DIR"] = _sub("extras")                                    # nunca os dados dos extras
os.environ["JARVIS_BASE_DB"] = os.path.join(_sub("base"), "base.db")                  # nunca os arquivos do dono
os.environ["JARVIS_NOTAS"] = os.path.join(_sub("notas"), "Notas da Sexta-Feira")
os.environ["JARVIS_BASE_PASTAS"] = _sub("base_docs")
os.environ["JARVIS_PROJETOS"] = _sub("base_projetos")
os.environ["JARVIS_LEMBRETES_DB"] = os.path.join(_sub("lemb"), "lembretes.db")
os.environ["JARVIS_CRIACOES"] = _sub("criacoes")
os.environ["JARVIS_USER_MEMORY"] = os.path.join(_sub("um"), "jarvis_memory.json")
os.environ["JARVIS_LICOES"] = os.path.join(_sub("lic"), "licoes.json")
os.environ["JARVIS_RELATORIOS"] = _sub("relatorios")
os.environ["JARVIS_LOG_DIR"] = _sub("logs")                                         # nunca o log/auditoria reais
os.environ["JARVIS_PUSH_DIR"] = os.environ.get("JARVIS_PUSH_DIR") or _sub("push")
os.environ["JARVIS_MODEL"] = "smollm2:135m"
os.environ["JARVIS_VOICE_ENABLED"] = "false"
os.environ["JARVIS_HEADSET_MODE"] = "false"
os.environ["JARVIS_WAKE_WORD_ENABLED"] = "false"
os.environ["JARVIS_LOG_LEVEL"] = "WARNING"
os.environ["JARVIS_SECRET_KEY"] = ""  # Guardian desativado nos testes gerais
os.environ["JARVIS_PENTEST_KEY"] = ""  # bancada de pentest nao sobe nos testes
os.environ["JARVIS_PENTEST_SCOPE"] = os.path.join(_sub("pentest"), "scope.yaml")   # nunca o escopo real
os.environ["JARVIS_PENTEST_AUDIT"] = os.path.join(_sub("pentest"), "audit.jsonl")  # nunca a auditoria real
os.environ["JARVIS_PENTEST_RESUMO"] = "0"  # sem chamar o Ollama
os.environ["JARVIS_API_KEY"] = ""     # Auth legado desativado
os.environ["JARVIS_SAFE_MODE"] = "false"
os.environ["JARVIS_OLLAMA_URL"] = "http://127.0.0.1:11434"

import pytest

# ── Cliente de WebSocket do Starlette 0.38: aviso perdido ─────────────────────
# Ele confere a fila, cria o evento e espera. Mensagem enviada entre conferir e
# criar nao acordava ninguem, e o teste ficava preso para sempre (3 de 5 vezes
# no CI com Python 3.12). Conferir de novo depois de criar fecha a janela.
import anyio
from starlette.testclient import WebSocketTestSession


async def _asgi_receive(self):
    while self._receive_queue.empty():
        self._queue_event = anyio.Event()
        if self._receive_queue.empty():
            await self._queue_event.wait()
    return self._receive_queue.get()


WebSocketTestSession._asgi_receive = _asgi_receive

# ── Constantes ────────────────────────────────────────────────────────────────
TEST_SECRET = "deadbeef" * 8   # 64 chars hex — chave de teste
TEST_DEVICE = "test_device"


# ── Fixtures de banco de dados temporário ────────────────────────────────────
@pytest.fixture(autouse=True)
def _ws_throttle_limpo():
    """O ws_guard limita 10 conexoes WS por minuto por IP, e todo TestClient
    usa o mesmo IP: com testes de /ws/jarvis e /ws/v6 na mesma suite, os
    ultimos eram recusados pelo throttle (passavam isolados, falhavam juntos)."""
    try:
        from middleware import ws_guard
        ws_guard._ws_conn_times.clear()
    except Exception:
        pass
    yield


@pytest.fixture
def tmp_db(tmp_path):
    """Banco SQLite temporário para testes de auth."""
    return str(tmp_path / "test_security.db")


@pytest.fixture
def auth_manager(tmp_path):
    """AuthManager com DB temporário e chave de teste."""
    from security.auth_manager import AuthManager
    old_db = None
    import security.auth_manager as _mod
    old_db_path = _mod._DB_PATH
    _mod._DB_PATH = tmp_path / "test_security.db"
    _mod._DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    mgr = AuthManager(TEST_SECRET)
    yield mgr
    _mod._DB_PATH = old_db_path


@pytest.fixture
def threat_detector():
    """ThreatDetector isolado (sem singleton)."""
    from security.threat_detector import ThreatDetector
    return ThreatDetector(max_auth_failures=3, max_rps=10)


@pytest.fixture
def guardian(tmp_path):
    """Guardian com DB temporário."""
    import security.auth_manager as _mod
    old = _mod._DB_PATH
    _mod._DB_PATH = tmp_path / "guardian_security.db"
    _mod._DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    import security.guardian as _gmod
    old_g = _gmod._guardian
    g = _gmod.JarvisGuardian(TEST_SECRET)
    yield g
    _gmod._guardian = old_g
    _mod._DB_PATH = old


@pytest.fixture(scope="module")
def client():
    """FastAPI TestClient com Guardian desativado."""
    from main import app
    from fastapi.testclient import TestClient
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(scope="module")
def client_with_auth():
    """FastAPI TestClient com Guardian ativo e token de teste."""
    os.environ["JARVIS_SECRET_KEY"] = TEST_SECRET
    from main import app
    from fastapi.testclient import TestClient
    # Gera token para device de teste
    payload = f"{TEST_DEVICE}:{int(time.time() // 86400)}"
    token = hmac.new(TEST_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    c = TestClient(app, raise_server_exceptions=False, headers={"Authorization": f"Bearer {token}"})
    yield c
    os.environ["JARVIS_SECRET_KEY"] = ""


# ── Marcadores ────────────────────────────────────────────────────────────────
def pytest_configure(config):
    config.addinivalue_line("markers", "slow: teste lento (LLM/rede)")
    config.addinivalue_line("markers", "integration: requer serviços externos")
    config.addinivalue_line("markers", "security: testes do sistema de segurança")


def pytest_collection_modifyitems(items):
    for item in items:
        if "slow" in item.nodeid or "llm" in item.nodeid.lower():
            item.add_marker(pytest.mark.slow)


@pytest.fixture(autouse=True)
def _disjuntor_fechado():
    """Um teste que ve o Ollama fora do ar abria o disjuntor para os seguintes:
    o resultado dependia da ordem dos arquivos."""
    from ai import client
    client._fechar_disjuntor()
    yield
