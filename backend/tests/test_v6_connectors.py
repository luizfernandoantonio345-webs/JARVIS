"""Fase 6 da v6: conexoes (cofre, segredos, preview+confirmacao, pasta, MCP, voz, ferramentas)."""
from __future__ import annotations

import json
import os
import sqlite3
import stat

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import config
import features
from features import commands
from features.http import SourceUnavailable

TOKEN = "ghp_SEGREDOsuperSecreto123"
CONFIRM = {"X-Jarvis-Confirm": "1"}


@pytest.fixture
def conn(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "db" / "v6.db"))
    monkeypatch.delenv("JARVIS_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("JARVIS_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_SECRET_KEY", raising=False)
    for name in features.FLAGS:
        monkeypatch.delenv(f"FEATURE_{name.upper()}", raising=False)
        monkeypatch.delenv(f"JARVIS_FEATURE_{name.upper()}", raising=False)
    monkeypatch.setenv("FEATURE_CONNECTORS", "true")
    config._config = None
    import connectors.api  # noqa: F401
    from connectors import kinds, service, vault
    vault.reset_for_tests()
    service.reset_for_tests()
    calls: list[dict] = []

    async def fake(method, url, **kw):
        calls.append({"method": method, "url": url, **kw})
        auth = (kw.get("headers") or {}).get("Authorization", "")
        if "api.github.com" in url:
            if auth != f"Bearer {TOKEN}":
                raise SourceUnavailable(f"HTTP 401: bad credentials for {auth}")
            if url.endswith("/user"):
                return {"login": "luiz"}
            if url.endswith("/notifications"):
                return [{"subject": {"title": "Fix bug", "type": "PullRequest"},
                         "repository": {"full_name": "luiz/jarvis"}, "reason": "review_requested",
                         "updated_at": "2026-12-10T10:00:00Z"}]
        if "/message/sendText/" in url:
            return {"key": {"id": "1"}}
        if "/instance/connectionState/" in url:
            return {"instance": {"state": "open"}}
        raise SourceUnavailable("HTTP 500")

    monkeypatch.setattr(kinds, "request", fake)
    yield {"calls": calls, "service": service, "vault": vault, "kinds": kinds, "tmp": tmp_path}
    config._config = None


def _app():
    from connectors.api import router
    app = FastAPI()
    app.include_router(router)

    async def from_loopback(scope, receive, send):
        scope["client"] = ("127.0.0.1", 50000)
        await app(scope, receive, send)
    return TestClient(from_loopback), TestClient(app)


# ── cofre ────────────────────────────────────────────────────────────────────

def test_cofre_cria_chave_protegida_e_cifra(conn):
    v = conn["vault"]
    blob = v.seal({"token": TOKEN, "vazio": ""})
    assert TOKEN not in blob and v.open_(blob) == {"token": TOKEN}
    key = v.key_file()
    assert key.exists() and (os.name == "nt" or stat.S_IMODE(os.stat(key).st_mode) == 0o600)
    assert v.key_source() == "arquivo"


def test_chave_do_env_tem_prioridade_e_chave_errada_falha(conn, monkeypatch):
    from cryptography.fernet import Fernet
    v = conn["vault"]
    blob = v.seal({"token": TOKEN})                       # com a chave do arquivo
    monkeypatch.setenv("JARVIS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    assert v.key_source() == "env"
    with pytest.raises(v.VaultError):
        v.open_(blob)


def test_segredo_nunca_sai_e_fica_cifrado_no_banco(conn):
    local, _ = _app()
    r = local.post("/api/connections", headers=CONFIRM,
                   json={"kind": "github", "name": "gh", "values": {"token": TOKEN}})
    assert r.status_code == 200, r.text
    assert TOKEN not in r.text and r.json()["segredos"] == {"token": "configurado"}
    assert TOKEN not in local.get("/api/connections").text
    from features import storage
    raw = sqlite3.connect(storage.db_path()).execute("SELECT config, secret FROM v6_connections").fetchone()
    assert TOKEN not in raw[0] and TOKEN not in raw[1]
    assert TOKEN not in json.dumps(local.get("/api/connections/log").json())


def test_validacao_e_edicao_mantem_segredo(conn):
    s = conn["service"]
    with pytest.raises(s.ConnectorError, match="Faltou: Token"):
        s.create("github", "gh", {})
    with pytest.raises(s.ConnectorError, match="desconhecidos"):
        s.create("github", "gh", {"token": "x", "hack": 1})
    with pytest.raises(s.ConnectorError, match="desconhecido"):
        s.create("telnet", "x", {})
    c = s.create("github", "gh", {"token": TOKEN})
    with pytest.raises(s.ConnectorError, match="já existe"):
        s.create("github", "GH", {"token": "y"})
    s.update(c["id"], {"token": ""}, name="GitHub pessoal")       # vazio = manter
    assert s.get(c["id"])["name"] == "GitHub pessoal"
    import asyncio
    assert asyncio.run(s.test(c["id"]))["mensagem"] == "conectado como luiz"


def test_gravar_credencial_exige_confirmacao_e_pc_local(conn):
    local, remote = _app()
    body = {"kind": "github", "values": {"token": TOKEN}}
    assert local.post("/api/connections", json=body).status_code == 403              # sem cabecalho
    assert remote.post("/api/connections", headers=CONFIRM, json=body).status_code == 403  # outro dispositivo
    cid = local.post("/api/connections", headers=CONFIRM, json=body).json()["id"]
    assert remote.post(f"/api/connections/{cid}/run/notifications", json={}).status_code == 403
    assert remote.delete(f"/api/connections/{cid}", headers=CONFIRM).status_code == 403
    assert local.delete(f"/api/connections/{cid}").status_code == 403
    assert local.delete(f"/api/connections/{cid}", headers=CONFIRM).json()["ok"]
    assert local.get(f"/api/connections/{cid}").status_code == 404


# ── leitura e erros ──────────────────────────────────────────────────────────

def test_github_leitura_e_erro_sem_vazar_token(conn):
    local, _ = _app()
    body = {"kind": "github", "values": {"token": TOKEN}}
    cid = local.post("/api/connections", headers=CONFIRM, json=body).json()["id"]
    r = local.post(f"/api/connections/{cid}/run/notifications", json={}).json()["result"]
    assert r[0]["titulo"] == "Fix bug" and r[0]["repo"] == "luiz/jarvis"
    assert conn["calls"][-1]["ttl"] == 60
    local.patch(f"/api/connections/{cid}", headers=CONFIRM, json={"values": {"token": "errado-123456"}})
    t = local.post(f"/api/connections/{cid}/test").json()
    assert t == {"ok": False, "mensagem": "credencial recusada pelo serviço"}
    assert "errado" not in local.get("/api/connections").text
    assert local.post(f"/api/connections/{cid}/run/nada", json={}).status_code == 400


def test_scrub_remove_segredo_de_qualquer_mensagem(conn):
    assert conn["service"]._scrub(f"falhou com {TOKEN} no meio", {"token": TOKEN}) == "falhou com ••• no meio"


# ── envio: preview + confirmacao ─────────────────────────────────────────────

def _wa(local):
    return local.post("/api/connections", headers=CONFIRM, json={
        "kind": "whatsapp", "name": "zap",
        "values": {"url": "http://localhost:8080", "instance": "eu", "apikey": "k-123456"}}).json()["id"]


def test_whatsapp_envio_so_com_preview_e_confirmacao(conn):
    local, _ = _app()
    cid = _wa(local)
    assert "preview" in local.post(f"/api/connections/{cid}/run/send_text", json={"args": {}}).json()["detail"]
    assert local.post(f"/api/connections/{cid}/preview/send_text",
                      json={"args": {"numero": "123", "texto": "oi"}}).status_code == 400
    p = local.post(f"/api/connections/{cid}/preview/send_text",
                   json={"args": {"numero": "+55 (11) 99999-8888", "texto": "Olá, chego às 8"}}).json()
    assert "+5511999998888" in p["preview"] and "«Olá, chego às 8»" in p["preview"]
    assert not [c for c in conn["calls"] if "sendText" in c["url"]]          # nada enviado ainda
    assert local.get("/api/connections/pending").json()["pending"][0]["token"] == p["token"]
    assert local.post(f"/api/connections/confirm/{p['token']}").status_code == 403   # sem confirmacao
    r = local.post(f"/api/connections/confirm/{p['token']}", headers=CONFIRM)
    assert r.json()["result"] == {"enviado": True}
    sent = [c for c in conn["calls"] if "sendText" in c["url"]]
    assert sent[0]["json_body"] == {"number": "5511999998888", "text": "Olá, chego às 8"}
    assert sent[0]["headers"]["apikey"] == "k-123456"
    assert local.post(f"/api/connections/confirm/{p['token']}", headers=CONFIRM).status_code == 400  # uso unico
    log = local.get("/api/connections/log").json()
    assert log[0]["action"] == "send_text" and not log[0]["dry_run"] and log[0]["detail"]["alvo"] == "+5511…88"
    assert "chego" not in json.dumps(log)                                     # conteudo nao vai para o log


def test_rascunho_descartado_e_expirado(conn, monkeypatch):
    local, _ = _app()
    cid = _wa(local)
    s = conn["service"]
    p = s.preview(cid, "send_text", {"numero": "5511999998888", "texto": "x"})
    assert s.discard(p["token"]) and not s.pending()
    p = s.preview(cid, "send_text", {"numero": "5511999998888", "texto": "x"})
    monkeypatch.setattr(s, "PREVIEW_TTL_S", -1)
    assert s.pending() == []


def test_email_preview_bloqueia_injecao_de_cabecalho(conn, monkeypatch):
    s, k = conn["service"], conn["kinds"]
    c = s.create("email", "mail", {"imap_host": "imap.x", "smtp_host": "smtp.x", "user": "eu@x.com",
                                   "password": "pw-123456"})
    assert c["config"]["imap_port"] == "993" and c["config"]["smtp_port"] == "465"
    with pytest.raises(k.ConnectorError, match="quebra de linha"):
        s.preview(c["id"], "send", {"para": "a@b.com", "assunto": "oi\nBcc: x@y.com", "texto": "t"})
    with pytest.raises(k.ConnectorError, match="destinatário"):
        s.preview(c["id"], "send", {"para": "a@b.com, c@d.com", "assunto": "oi", "texto": "t"})
    sent = []
    monkeypatch.setattr(k, "_send_sync", lambda cfg, sec, m: sent.append((sec["password"], m["To"], m["Subject"])))
    inbox = [{"de": "Ana <a@b.com>", "assunto": "Oi", "data": ""}]
    monkeypatch.setattr(k, "_unread_sync", lambda cfg, sec, n: inbox[:n])
    p = s.preview(c["id"], "send", {"para": "ana@b.com", "assunto": "Reunião", "texto": "amanhã"})
    import asyncio
    asyncio.run(s.confirm(p["token"]))
    assert sent == [("pw-123456", "ana@b.com", "Reunião")]
    assert asyncio.run(s.run(c["id"], "unread", {"limite": 5}))[0]["assunto"] == "Oi"


# ── pasta do PC ──────────────────────────────────────────────────────────────

def test_pasta_lista_busca_le_e_nao_sai_da_raiz(conn):
    import asyncio
    s, k = conn["service"], conn["kinds"]
    root = conn["tmp"] / "docs"
    (root / "sub").mkdir(parents=True)
    (root / "notas.txt").write_text("olá mundo", encoding="utf-8")
    (root / "sub" / "plano-notas.md").write_text("# plano")
    (root / "bin.dat").write_bytes(b"\x00\x01")
    (conn["tmp"] / "fora.txt").write_text("segredo")
    (root / "atalho").symlink_to(conn["tmp"] / "fora.txt")
    c = s.create("folder", "docs", {"path": str(root)})
    run = lambda a, args: asyncio.run(s.run(c["id"], a, args))  # noqa: E731
    assert [x["nome"] for x in run("list", {})][:1] == ["sub"]
    assert sorted(x["caminho"] for x in run("search", {"nome": "NOTAS"})) == ["notas.txt", "sub/plano-notas.md"]
    assert run("read", {"arquivo": "notas.txt"})["texto"] == "olá mundo"
    for bad in ("../fora.txt", "atalho", "/etc/passwd"):
        with pytest.raises(k.ConnectorError, match="fora da pasta"):
            run("read", {"arquivo": bad})
    with pytest.raises(k.ConnectorError, match="binário"):
        run("read", {"arquivo": "bin.dat"})
    for path in ("/", "~", "/etc", str(conn["tmp"] / "naoexiste")):
        with pytest.raises(k.ConnectorError):
            k._root({"path": path})


# ── MCP ──────────────────────────────────────────────────────────────────────

def test_mcp_lista_e_chama_com_confirmacao(conn, monkeypatch):
    import asyncio
    from connectors import mcp
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "DELETE":
            return httpx.Response(200)
        body = json.loads(req.content)
        seen.append((body["method"], req.headers.get("authorization"), req.headers.get("mcp-session-id")))
        if body["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {}},
                                  headers={"Mcp-Session-Id": "s1"})
        if "id" not in body:
            return httpx.Response(202)
        if body["method"] == "tools/list":
            sse = "event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": {"tools": [
                {"name": "echo", "description": "repete", "inputSchema": {"properties": {"msg": {}}}}]}}) + "\n\n"
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {
            "content": [{"type": "text", "text": body["params"]["arguments"]["msg"]}]}})

    real = httpx.AsyncClient
    monkeypatch.setattr(mcp.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    s = conn["service"]
    c = s.create("mcp", "meu-mcp", {"url": "http://localhost:3001/mcp", "token": "tok-123456"})
    assert asyncio.run(s.test(c["id"])) == {"ok": True, "mensagem": "1 ferramentas"}
    assert asyncio.run(s.run(c["id"], "tools", {}))[0] == {"nome": "echo", "descricao": "repete", "parametros": ["msg"]}
    assert seen[0] == ("initialize", "Bearer tok-123456", None) and seen[2][2] == "s1"
    with pytest.raises(conn["kinds"].ConnectorError, match="JSON"):
        s.preview(c["id"], "call", {"ferramenta": "echo", "argumentos": "{nao json"})
    p = s.preview(c["id"], "call", {"ferramenta": "echo", "argumentos": '{"msg": "oi"}'})
    assert asyncio.run(s.confirm(p["token"])) == {"erro": False, "texto": "oi"}


def test_mcp_fora_do_ar_vira_mensagem(conn):
    import asyncio
    s = conn["service"]
    c = s.create("mcp", "off", {"url": "http://127.0.0.1:9/mcp"})
    r = asyncio.run(s.test(c["id"]))
    assert r["ok"] is False and "inacessível" in r["mensagem"]


# ── ferramentas e voz ────────────────────────────────────────────────────────

def test_ferramentas_leem_mas_nunca_enviam(conn):
    from core.tool_registry import get_tool
    local, _ = _app()
    _wa(local)
    local.post("/api/connections", headers=CONFIRM, json={"kind": "github", "values": {"token": TOKEN}})
    for name in ("connection_list", "connection_read", "connection_draft"):
        assert get_tool(name).read_only, name
    lst = json.loads(get_tool("connection_list").handler())
    assert {x["name"] for x in lst} == {"zap", "GitHub"}
    out = json.loads(get_tool("connection_read").handler(connection="github", action="notifications"))
    assert out[0]["titulo"] == "Fix bug"
    args = {"numero": "5511999998888", "texto": "x"}
    out = json.loads(get_tool("connection_read").handler(connection="zap", action="send_text", args=args))
    assert "preview" in out["erro"]
    out = json.loads(get_tool("connection_draft").handler(connection="zap", action="send_text", args=args))
    assert "NAO foi enviado" in out["status"]
    assert not [c for c in conn["calls"] if "sendText" in c["url"]]
    assert conn["service"].pending()[0]["origem"] == "agente"


def test_voz(conn):
    r = commands.interceptar("minhas notificações do github")
    assert r.comando == "conexoes_github" and "Nenhuma conexão de github" in r.texto
    conn["service"].create("github", "gh", {"token": TOKEN})
    r = commands.interceptar("Sexta-Feira, minhas notificações do github")
    assert r.texto == "1 notificações no GitHub. As mais recentes: Fix bug em jarvis."
    assert r.ui == {"type": "navigate", "page": "connections"}
    assert commands.interceptar("abrir as conexões").comando == "conexoes_abrir"
    assert commands.interceptar("tenho e-mails novos?").comando == "conexoes_email"


def test_exemplos_nao_colidem_com_a_v5(conn):
    for c in commands.registrados():
        if c.flag == "connectors":
            for ex in c.exemplos:
                assert any(p.fullmatch(commands.normalizar(ex)) for p in c.padroes), ex
                assert commands.colide_com_v5(ex) is None, ex


def test_flag_desligada(monkeypatch):
    monkeypatch.delenv("FEATURE_CONNECTORS", raising=False)
    monkeypatch.delenv("JARVIS_FEATURE_CONNECTORS", raising=False)
    config._config = None
    assert commands.interceptar("minhas notificações do github") is None
