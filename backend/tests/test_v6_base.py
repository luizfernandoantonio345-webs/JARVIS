"""Base da v6: flags, cliente HTTP externo, interceptador de comandos, hub."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import httpx
import pytest

import config
import features
from features import commands, http


@pytest.fixture
def flags(monkeypatch):
    """Liga flags so durante o teste: flags('globe', 'productivity')."""
    def _set(*names: str) -> None:
        for name in features.FLAGS:
            monkeypatch.delenv(f"FEATURE_{name.upper()}", raising=False)
            monkeypatch.delenv(f"JARVIS_FEATURE_{name.upper()}", raising=False)
        for name in names:
            monkeypatch.setenv(f"FEATURE_{name.upper()}", "true")
        config._config = None
    _set()
    yield _set
    config._config = None


# ── flags ─────────────────────────────────────────────────────────────────────

def test_todas_desligadas_por_padrao(flags):
    assert features.snapshot() == {k: False for k in features.FLAGS}
    assert not features.any_enabled()


def test_aceita_nome_curto_e_com_prefixo(flags, monkeypatch):
    monkeypatch.setenv("JARVIS_FEATURE_GLOBE", "1")
    flags("orb")
    monkeypatch.setenv("JARVIS_FEATURE_GLOBE", "1")
    config._config = None
    assert features.enabled("orb") and features.enabled("globe")
    assert not features.enabled("inexistente")


def test_api_features(client):
    r = client.get("/api/features")
    assert r.status_code == 200
    assert set(r.json()["features"]) == set(features.FLAGS)


# ── flags desligadas = v5 ─────────────────────────────────────────────────────

def test_sem_flag_nenhuma_rota_v6_alem_da_base():
    import main
    v6 = sorted(r.path for r in main.app.routes
                if r.path.startswith("/api/") or r.path == "/ws/v6")
    assert v6 == ["/api/features", "/ws/v6"]


def test_sem_flag_interceptador_nao_responde(flags):
    assert commands.interceptar("modo foco") is None
    assert commands.tentar("iniciar timer de 5 minutos") is None


# ── cliente HTTP externo ──────────────────────────────────────────────────────

@pytest.fixture
def transport(monkeypatch):
    """Troca a rede por um MockTransport; devolve a lista de requisicoes."""
    seen: list[httpx.Request] = []
    state = {"handler": lambda req: httpx.Response(200, json={"ok": True})}

    real = httpx.AsyncClient

    def factory(*a, **kw):
        kw["transport"] = httpx.MockTransport(lambda req: (seen.append(req), state["handler"](req))[1])
        return real(*a, **kw)

    monkeypatch.setattr(http.httpx, "AsyncClient", factory)
    monkeypatch.setattr(http, "RETRY_DELAY_S", 0)
    http.cache.clear()
    return seen, state


def test_cache_com_ttl(transport):
    seen, _ = transport
    a = asyncio.run(http.get_json("https://x.test/a", ttl=60))
    b = asyncio.run(http.get_json("https://x.test/a", ttl=60))
    assert a == b == {"ok": True}
    assert len(seen) == 1


def test_sem_ttl_nao_guarda(transport):
    seen, _ = transport
    asyncio.run(http.get_json("https://x.test/b"))
    asyncio.run(http.get_json("https://x.test/b"))
    assert len(seen) == 2


def test_erro_5xx_tenta_de_novo_e_falha_silenciosa(transport):
    seen, state = transport
    state["handler"] = lambda req: httpx.Response(503)
    with pytest.raises(http.SourceUnavailable):
        asyncio.run(http.get_json("https://x.test/c"))
    assert len(seen) == 1 + http.RETRIES


def test_erro_4xx_nao_repete(transport):
    seen, state = transport
    state["handler"] = lambda req: httpx.Response(401, text="no key")
    with pytest.raises(http.SourceUnavailable):
        asyncio.run(http.get_json("https://x.test/d"))
    assert len(seen) == 1


def test_timeout_vira_indisponivel(transport):
    seen, state = transport

    def boom(req):
        raise httpx.ConnectTimeout("lento", request=req)
    state["handler"] = boom
    with pytest.raises(http.SourceUnavailable):
        asyncio.run(http.get_json("https://x.test/e"))


def test_cache_tem_teto():
    c = http._TTLCache(max_entries=3)
    for i in range(5):
        c.set(str(i), i, ttl=60)
    assert len(c) == 3 and c.get("0") is None and c.get("4") == 4


# ── interceptador ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("entrada,esperado", [
    ("Sexta-Feira, modo foco!", "modo foco"),
    ("ei jarvis  Começar   POMODORO.", "comecar pomodoro"),
    ("ok jarvis: como está meu PC?", "como esta meu pc"),
])
def test_normalizar(entrada, esperado):
    assert commands.normalizar(entrada) == esperado


def _cmds_do_app_js() -> list[str]:
    js = (Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text(encoding="utf-8")
    bloco = js[js.index("const CMDS={"): js.index("};", js.index("const CMDS={"))]
    return re.findall(r"'([^']+)':\(\)", bloco)


def test_reservadas_cobrem_o_cmds_do_app_js():
    """Se alguem acrescentar um gatilho ao app.js, RESERVADAS tem que acompanhar."""
    faltando = set(_cmds_do_app_js()) - set(commands.RESERVADAS)
    assert not faltando, f"atualize commands.RESERVADAS: {faltando}"


def test_exemplo_que_colide_com_v5_e_recusado():
    with pytest.raises(ValueError):
        @commands.comando("x", "orb", [r"fechar globo"], ["fechar globo"])
        def _h(m, f):  # pragma: no cover
            return commands.Resposta("")


def test_frase_casa_inteira_nao_trecho(flags):
    flags("orb")

    @commands.comando("teste_ancorado", "orb", [r"ligar teste"], ["ligar teste"])
    def _h(m, f):
        return commands.Resposta("ok")
    try:
        assert commands.interceptar("ligar teste").texto == "ok"
        assert commands.interceptar("por favor ligar teste agora") is None
    finally:
        commands._REGISTRO[:] = [c for c in commands._REGISTRO if c.nome != "teste_ancorado"]


def test_comando_de_flag_desligada_nao_responde(flags):
    flags()

    @commands.comando("teste_flag", "globe", [r"ligar teste"], ["ligar teste"])
    def _h(m, f):  # pragma: no cover
        return commands.Resposta("nao devia")
    try:
        assert commands.interceptar("ligar teste") is None
    finally:
        commands._REGISTRO[:] = [c for c in commands._REGISTRO if c.nome != "teste_flag"]


def test_exemplos_registrados_nao_colidem():
    for cmd in commands.registrados():
        for ex in cmd.exemplos:
            assert commands.colide_com_v5(ex) is None, (cmd.nome, ex)
            assert any(p.fullmatch(commands.normalizar(ex)) for p in cmd.padroes), (cmd.nome, ex)


# ── hub ───────────────────────────────────────────────────────────────────────

def test_ws_v6_ping(client):
    with client.websocket_connect("/ws/v6") as ws:
        ws.send_text('{"op": "ping"}')
        assert ws.receive_json()["type"] == "pong"


def test_ws_v6_exige_token_quando_ha_api_key(client, monkeypatch):
    monkeypatch.setenv("JARVIS_API_KEY", "segredo")
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/v6") as ws:
            ws.receive_json()
    with client.websocket_connect("/ws/v6?token=segredo") as ws:
        ws.send_text('{"op": "ping"}')
        assert ws.receive_json()["type"] == "pong"


# ── ordem nos pontos de entrada (v6 antes dos comandos de PC) ────────────────

def test_v6_vem_antes_do_command_agent(flags, monkeypatch):
    """O command_agent lia 'abrir o globo' como abrir um aplicativo."""
    import json as _json
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import globe.voice  # noqa: F401  registra os comandos do globo
    from routes import chat as rchat
    from services import chat_service
    flags("globe")
    chamado = []
    monkeypatch.setattr(chat_service, "try_command", lambda *a, **k: chamado.append(a) or "abri o app")
    app = FastAPI()
    app.include_router(rchat.router, prefix="/chat")
    r = TestClient(app).post("/chat/stream", json={"message": "abrir o globo", "session_id": "t"})
    evs = [_json.loads(x[6:]) for x in r.text.split("\n\n") if x.startswith("data: ")]
    assert evs[0]["tier"] == "v6" and chamado == []


def test_lembretes_ficam_com_o_jarvis(flags):
    """Os lembretes do command_agent mandam push e entram no bom dia."""
    import productivity.voice  # noqa: F401
    flags("productivity")
    assert commands.interceptar("me lembra de pagar o boleto as 15h").comando == "lembrete_as"
    assert commands.tentar("me lembra de pagar o boleto as 15h") is None


def test_ws_v6_aceita_a_origem_da_propria_pagina(client):
    """O navegador manda Origin = http://<host>: sem passar o Host ao guard
    toda conexao era recusada (403) e nenhuma pagina abria por voz."""
    with client.websocket_connect("/ws/v6", headers={"origin": "http://testserver"}) as ws:
        ws.send_json({"op": "ping"})
        assert ws.receive_json()["type"] == "pong"
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/v6", headers={"origin": "http://site-malicioso.com"}) as ws:
            ws.receive_json()


def test_um_pedido_de_lembrete_marca_um_so(flags, tmp_path, monkeypatch):
    """A v6 criava o lembrete, jogava a resposta fora e o command_agent criava
    outro igual: dois avisos, e o "desfaz" parecia nao funcionar."""
    import productivity.voice  # noqa: F401
    from services import chat_service, lembretes as lb
    monkeypatch.setattr(lb, "DB", tmp_path / "l.db")
    flags("productivity")
    for frase in ("me lembra de pagar a zebra amanhã às 9h", "me lembra de regar a zebra em 30 minutos"):
        chat_service.etapas_rapidas(frase, "t-um-so")
    with lb._conn() as c:
        assert sorted(t for t, in c.execute("SELECT texto FROM lembretes")) == ["pagar a zebra", "regar a zebra"]
