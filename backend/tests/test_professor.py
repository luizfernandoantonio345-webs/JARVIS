"""Claude pelo SDK oficial e o modo professor (sem chamar a API: cliente falso)."""
from __future__ import annotations

import types

import pytest

from services import caderno, conhecimento as cn, llm_service as ls


class _Stream:
    def __init__(self, partes):
        self.text_stream = iter(partes)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Falso:
    def __init__(self, texto="Camberra.", stop="end_turn"):
        self.pedidos = []
        self.texto, self.stop = texto, stop
        self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(create=self._create, stream=self._stream))

    def _create(self, **k):
        self.pedidos.append(k)
        return types.SimpleNamespace(stop_reason=self.stop,
                                     content=[types.SimpleNamespace(type="text", text=self.texto)])

    def _stream(self, **k):
        self.pedidos.append(k)
        return _Stream(["Cam", "berra."])


def test_pedido_ao_claude(monkeypatch):
    falso = _Falso()
    monkeypatch.setattr(ls, "_claude_cliente", falso)
    msgs = [{"role": "system", "content": "persona"}, {"role": "assistant", "content": "oi"},
            {"role": "user", "content": "capital da Austrália?"}]
    assert ls._call_claude(msgs) == "Camberra."
    p = falso.pedidos[0]
    assert p["system"] == "persona" and p["messages"] == [{"role": "user", "content": "capital da Austrália?"}]
    assert p["model"] == ls.CLAUDE_MODEL and p["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in p["betas"] and p["output_config"] == {"effort": ls.CLAUDE_EFFORT}
    assert "".join(ls._stream_claude(msgs)) == "Camberra."


def test_recusa_vira_erro_para_cair_no_local(monkeypatch):
    monkeypatch.setattr(ls, "_claude_cliente", _Falso(stop="refusal"))
    with pytest.raises(RuntimeError):
        ls._call_claude([{"role": "user", "content": "x"}])


def test_modelo_padrao_atual():
    from config import JarvisConfig
    assert JarvisConfig.model_fields["claude_model"].default == "claude-opus-5-5"


# ── professor ────────────────────────────────────────────────────────────────

@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "1")
    monkeypatch.delenv("JARVIS_PROFESSOR", raising=False)
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    from services import memory_service
    monkeypatch.setattr(memory_service, "_embed", lambda t: memory_service._embed_fallback(caderno._norm(t)))
    return cn


@pytest.mark.parametrize("pergunta,sozinha", [
    ("qual a diferença entre TCP e UDP", True),
    ("o que é idempotência em APIs", True),
    ("e amanhã?", False),
    ("explica isso melhor", False),
    ("qual a minha nota", False),
    ("ok", False),
])
def test_pergunta_autossuficiente(con, pergunta, sozinha):
    assert con.pergunta_autossuficiente(pergunta) is sozinha


def test_professor_guarda_e_depois_responde_sozinho(con):
    assert con.professor("qual a diferença entre TCP e UDP", "TCP garante entrega; UDP não.", "claude:claude-opus-5-5")
    assert con.responder("qual a diferença entre TCP e UDP?") == "TCP garante entrega; UDP não."
    assert con.resumo()["por_origem"] == {"claude:claude-opus-5-5": 1}


def test_professor_so_com_claude_e_sem_passar_por_cima_do_senhor(con, monkeypatch):
    assert con.professor("qual a diferença entre TCP e UDP", "x", "ollama:qwen") is None
    con.aprender("qual a diferença entre TCP e UDP", "Do Senhor.", "usuario")
    assert con.professor("qual a diferença entre TCP e UDP", "Do Claude.", "claude:m") is None
    assert con.responder("qual a diferença entre TCP e UDP") == "Do Senhor."
    monkeypatch.setenv("JARVIS_PROFESSOR", "0")
    assert con.professor("o que é idempotência em APIs", "x", "claude:m") is None


def test_rota_aciona_o_professor(client, con, monkeypatch):
    from routes import chat as chat_mod
    for nome, valor in (("_with_memory_context", lambda m: m), ("_comando_v6", lambda m: None),
                        ("try_command", lambda m, s: None), ("_try_instant_agent", lambda m: None),
                        ("_modo_dono", lambda m: None)):
        monkeypatch.setattr(chat_mod, nome, valor)

    class Cls:
        def classify(self, m):
            return "complex"

        def get_simple_response(self, m, s):
            return None
    monkeypatch.setattr(chat_mod, "get_intent_classifier", lambda: Cls())

    def falso(msg, sid):
        ls._origem("claude:claude-opus-5-5")
        yield {"type": "token", "content": "TCP garante entrega; UDP não."}
        yield {"type": "done", "action": "chat", "task_id": None}
    monkeypatch.setattr(chat_mod, "process_message_stream", falso)
    client.post("/chat/stream", json={"message": "qual a diferença entre TCP e UDP", "session_id": "s"})
    assert con.responder("qual a diferença entre TCP e UDP") == "TCP garante entrega; UDP não."
