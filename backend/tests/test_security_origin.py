"""Outros sites nao comandam a Sexta-Feira: WebSocket e POST cross-site recusados."""
from __future__ import annotations

import pytest
from starlette.websockets import WebSocketDisconnect

from middleware.origin_policy import origem_permitida

MAL = "https://site-malicioso.com"


@pytest.mark.parametrize("origin,host,ip,ok", [
    ("http://localhost:8000", "localhost:8000", "127.0.0.1", True),       # a propria interface
    ("http://127.0.0.1:8000", "127.0.0.1:8000", "127.0.0.1", True),
    ("http://192.168.0.107:8000", "192.168.0.107:8000", "192.168.0.50", True),  # celular na rede, mesma origem
    (MAL, "127.0.0.1:8000", "127.0.0.1", False),
    ("null", "127.0.0.1:8000", "127.0.0.1", False),
    ("http://localhost:3000", "localhost:8000", "127.0.0.1", False),      # outra porta = outro site
    (None, "127.0.0.1:8000", "127.0.0.1", True),                          # curl/script local
    (None, "192.168.0.107:8000", "192.168.0.50", False),                  # sem origem, de fora
])
def test_politica(origin, host, ip, ok):
    assert origem_permitida(origin, host, ip) is ok


def test_websocket_de_outro_site_e_recusado(client):
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/ws/jarvis", headers={"origin": MAL}) as ws:
            ws.receive_json()
    assert e.value.code == 1008


def test_websocket_da_propria_interface_conecta(client):
    with client.websocket_connect("/ws/jarvis", headers={"origin": "http://testserver"}) as ws:
        assert ws.receive_json()["status"] == "idle"


@pytest.mark.parametrize("rota", ["/voice/command", "/voice/transcribe"])
def test_upload_de_audio_de_outro_site_e_recusado(client, rota):
    r = client.post(rota, headers={"origin": MAL}, files={"audio": ("a.wav", b"x" * 2000, "audio/wav")})
    assert r.status_code == 403


def test_post_sem_corpo_de_outro_site_e_recusado(client):
    assert client.post("/security/lockdown", headers={"origin": MAL}).status_code == 403
    assert client.post("/memory/consolidate", headers={"sec-fetch-site": "cross-site"}).status_code == 403


def test_post_da_propria_interface_passa(client):
    r = client.post("/voice/transcribe", headers={"origin": "http://testserver"},
                    files={"audio": ("a.wav", b"x" * 10, "audio/wav")})
    assert r.status_code == 400  # chegou na rota (audio vazio), nao foi barrado


def test_iphone_pelo_tailscale_conecta_mas_nao_e_janela_do_pc(client, monkeypatch):
    """tailscale serve repassa com Host=127.0.0.1:8000 e Origin=https://<pc>.ts.net:
    aceito so se a origem estiver configurada; e nao recebe comandos falados no PC."""
    import main
    from middleware import origin_policy as op
    ts = "https://luiz-nitro.tail1234.ts.net"
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/jarvis", headers={"origin": ts, "host": "127.0.0.1:8000"}) as ws:
            ws.receive_json()
    monkeypatch.setattr(op, "_origens_configuradas", lambda: {ts})
    with client.websocket_connect("/ws/jarvis", headers={"origin": ts, "host": "127.0.0.1:8000"}) as ws:
        assert ws.receive_json()["status"] == "idle"
        assert main.manager.janelas_locais() == []          # remoto
        assert client.post("/voice/ouvir").json() == {"janelas": 0}
    r = client.post("/voice/transcribe", headers={"origin": ts, "host": "127.0.0.1:8000"},
                    files={"audio": ("a.wav", b"x" * 10, "audio/wav")})
    assert r.status_code == 400   # passou pelo anti-CSRF (audio vazio)
