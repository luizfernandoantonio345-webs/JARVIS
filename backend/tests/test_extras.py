"""O encaixe dos extras: um arquivo por melhoria, e a falha de um nao derruba nada."""
import types

import pytest

import extras
from services import agir, chat_service as cs, ferramentas as fx


@pytest.fixture
def com(monkeypatch):
    def usar(**ganchos):
        m = types.ModuleType("extras.falso")
        m.NOME = "falso"
        for k, v in ganchos.items():
            setattr(m, k, v)
        monkeypatch.setattr(extras, "_modulos", [m])
        return m
    monkeypatch.setattr(extras, "_falhas", {})
    return usar


def resposta(q, s="s1"):
    return list(cs.responder(q, s))


def test_todos_os_extras_carregam():
    extras.modulos()
    assert [f for f in extras.estado() if f["falha"]] == []


def test_direto_e_traduzir(com):
    com(traduzir=lambda p, s: p.replace("isso", "o relatório"), direto=lambda p, s: (f"card {p}", "fala") if "relatório" in p else None)
    ev = resposta("resume isso")[0]
    assert ev["response"] == "card resume o relatório" and ev["fala"] == "fala" and ev["tier"] == "acao"


def test_responder_mostra_o_passo_so_quando_serve(com):
    com(PASSO="Olhando", serve=lambda p, s: "tela" in p, responder=lambda p, s: ("vi um erro", "vi"))
    evs = resposta("o que tem na tela")
    assert [e.get("estado") for e in evs if e["type"] == "step"] == ["ativo", "ok"] and evs[-2]["response"] == "vi um erro"
    assert not list(cs._com_extras("bom dia", "s1"))


def test_extra_quebrado_nao_derruba(com, monkeypatch):
    def quebra(*a):
        raise RuntimeError("x")
    com(traduzir=quebra, direto=quebra, serve=quebra, responder=quebra, contexto=quebra, ao_falar=quebra, voz=quebra, ligado=lambda: True)
    monkeypatch.setattr(cs, "call_llm_stream", lambda m, **k: iter(["ola"]))
    assert any(e.get("content") == "ola" for e in resposta("bom dia, tudo certo por ai?"))
    assert extras.ao_falar("oi") == "oi" and extras.voz({"rate": "+0%"}) == {"rate": "+0%"} and extras.estado()[0]["falha"]


def test_desligado_nao_roda(com):
    com(ligado=lambda: False, direto=lambda p, s: ("x", "x"))
    assert extras.direto("oi", "s") is None


def test_ferramenta_especial_so_aparece_quando_casa(monkeypatch):
    f = fx.Ferramenta("enviar_email", "Envia", {"para": {"type": "string"}}, lambda para: fx.Resultado(True, "foi"), True, "Enviando",
                      obrigatorios=("para",), quando=r"\be-?mails?\b", confirma=True)
    monkeypatch.setitem(fx.CATALOGO, "enviar_email", f)
    nomes = lambda q: [s["function"]["name"] for s in fx.schemas(q)]
    assert "enviar_email" not in nomes("abre o spotify") and nomes("manda um e-mail")[0] == "enviar_email"
    falas = iter([{"tool_calls": [{"function": {"name": "enviar_email", "arguments": {"para": "João"}}}]}, {"content": ""}])
    monkeypatch.setattr(agir, "_turno", lambda *a: next(falas))
    g = agir.agir("manda um e-mail pro João", "s7")
    try:
        while True:
            next(g)
    except StopIteration as e:
        assert "Posso" in e.value.card and not e.value.feitas
    assert agir.responder_confirmacao("sim", "s7")[0] == "foi"


def test_tela_e_rotas(client=None):
    from fastapi.testclient import TestClient
    import main
    c = TestClient(main.app)
    assert "extras" in c.get("/x").json()
    assert "</body>" in c.get("/").text


def test_banco_fica_na_pasta_dos_extras(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path))
    with extras.banco("t", "CREATE TABLE IF NOT EXISTS a (x)") as c:
        c.execute("INSERT INTO a VALUES (1)")
    assert (tmp_path / "t.db").exists()


def test_ws_nao_executa_duas_vezes(monkeypatch):
    """etapas_rapidas ja executou o comando: o socket so mostra a resposta."""
    import asyncio
    import main

    class WS:
        async def send_json(self, m):
            pass
    monkeypatch.setattr(cs, "eventos", lambda *a: pytest.fail("rodou de novo"))
    r = asyncio.run(main._responder_ws(WS(), "abre o spotify", "s1", ("instant", "Abrindo.", None)))
    assert r["response"] == "Abrindo."


def test_site_nao_redireciona_para_dentro_da_rede(monkeypatch):
    import socket
    import httpx
    from services import internet
    ips = {"loja.com": "93.184.216.34", "roteador": "192.168.0.1", "tail": "100.100.1.1"}
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, *a, **k: [(2, 1, 6, "", (ips[h], 0))])
    pedidos = []

    def responde(req):
        pedidos.append(req.url.host)
        return httpx.Response(302, headers={"location": "http://roteador/admin"})
    original = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **k: original(transport=httpx.MockTransport(responde), **k))
    assert internet.ler_pagina("http://loja.com/x") is None and pedidos == ["loja.com"]
    assert not internet.endereco_publico("http://tail/")


def test_celular_pelo_tailscale_nao_passa_por_pc():
    from services import permissoes
    from types import SimpleNamespace as N
    pc = N(client=N(host="127.0.0.1"), headers={})
    celular = N(client=N(host="127.0.0.1"), headers={"x-forwarded-for": "100.1.2.3"})
    assert permissoes.veio_do_pc(pc) and not permissoes.veio_do_pc(celular)
    with pytest.raises(Exception):
        extras.so_deste_pc(celular)
