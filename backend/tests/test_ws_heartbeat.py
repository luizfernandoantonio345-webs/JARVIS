"""
Heartbeat do /ws/jarvis nao pode virar pergunta ao LLM.

O app.js manda {"type":"ping"} a cada 30 s e responde {"type":"pong"} ao ping
do servidor (a cada 20 s). Antes so '__ping__' era reconhecido: os dois
viravam input do usuario e rodavam o orquestrador/LLM.
"""
from __future__ import annotations

import pytest

import main


@pytest.mark.parametrize("frame,esperado", [
    ("__ping__", "ping"),
    ('{"type":"ping"}', "ping"),
    (' {"type": "pong"} ', "pong"),
    ('{"type":"message","text":"oi"}', None),
    ("que horas sao", None),
    ("{nao e json", None),
    ('["ping"]', None),
])
def test_controle_ws(frame, esperado):
    assert main._controle_ws(frame) == esperado


def test_heartbeat_nao_chega_ao_orquestrador(client, monkeypatch):
    chamadas = []

    class Explode:
        async def execute(self, *a, **kw):  # pragma: no cover - nao pode rodar
            chamadas.append(a)
            raise AssertionError("heartbeat chegou ao orquestrador")

    import agents.master_orchestrator as mo
    monkeypatch.setattr(mo, "get_orchestrator", lambda: Explode())

    with client.websocket_connect("/ws/jarvis?session_id=hb") as ws:
        assert ws.receive_json()["status"] == "idle"
        ws.send_text('{"type":"ping"}')
        assert ws.receive_json() == {"type": "pong"}
        ws.send_text('{"type":"pong"}')
        ws.send_text("__ping__")
        assert ws.receive_json() == {"type": "pong"}
    assert chamadas == []
