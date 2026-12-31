"""Defeitos achados na revisao independente de 30/12: um "sim" so vale para a
ultima pergunta ouvida, site nao se passa por este PC, privado e privado."""
import logging
import time

import pytest

import extras
from extras import iniciativa as ini, rotinas as rt
from middleware.origin_policy import host_permitido, origem_permitida
from services import agir, ferramentas as fx, memory_service as ms, session_store as ss


@pytest.fixture
def feitas(monkeypatch):
    lista = []
    for nome in ("teste_enviar", "teste_apagar", "teste_oferta"):
        monkeypatch.setitem(fx.CATALOGO, nome, fx.Ferramenta(nome, "Teste.", {}, lambda n=nome: lista.append(n) or fx.Resultado(True, n), True, nome, quando="(?!)",
                                                             confirma=True))
    agir._pendentes.clear(); rt._esperando.clear(); ini._oferta.clear()
    yield lista
    agir._pendentes.clear(); rt._esperando.clear(); ini._oferta.clear()


def sim(sessao="s1"):
    r = agir.responder_confirmacao("sim", sessao)
    t = extras.traduzir("sim", sessao)
    return r or (extras.direto(t, sessao) if t == "sim" else (t, t))


def test_sim_responde_a_ultima_pergunta_e_so_a_ela(feitas):
    extras.confirmar("s1", "teste_enviar", {}, "Posso enviar, senhor?")
    time.sleep(0.01)
    rt._guardar_pergunta([("teste_apagar", {})], "Posso apagar?")
    sim()
    assert feitas == ["teste_apagar"]
    sim()
    assert feitas == ["teste_apagar"]


def test_a_acao_mais_nova_vence_a_rotina(feitas):
    rt._guardar_pergunta([("teste_apagar", {})], "Posso apagar?")
    time.sleep(0.01)
    extras.confirmar("s1", "teste_enviar", {}, "Posso enviar, senhor?")
    sim(); sim()
    assert feitas == ["teste_enviar"]


def test_duas_rotinas_um_sim(feitas):
    rt._guardar_pergunta([("teste_enviar", {})], "a")
    rt._guardar_pergunta([("teste_apagar", {})], "b")
    sim(); sim()
    assert feitas == ["teste_apagar"]


def test_oferta_mais_velha_que_a_rotina_nao_leva_o_sim(feitas):
    ini._oferta.update(tipo="x", oferta=ini.Oferta(*["x"] * len(ini.Oferta.__dataclass_fields__)), ts=time.time() - 5, envio=0, pedida=False, aberta=True)
    rt._guardar_pergunta([("teste_apagar", {})], "Posso apagar?")
    sim()
    assert feitas == ["teste_apagar"] and agir.ultima_pergunta("s1") == ""


def test_iniciativa_espera_a_pergunta_aberta(feitas):
    ini._estado["conversa"] = 0.0
    extras.confirmar("s1", "teste_enviar", {}, "Posso enviar, senhor?")
    assert ini._ocupado(time.time())


@pytest.mark.parametrize("host,ok", [
    ("localhost:8000", True), ("127.0.0.1:8000", True), ("[::1]:8000", True), ("192.168.0.10:8000", True), ("luiz-nitro:8000", True),
    ("luiz.tail1234.ts.net", True), ("pc.local:8000", True), ("testserver", True), (None, True),
    ("evil.example:8000", False), ("127.0.0.1.nip.io:8000", False), ("ts.net.evil.com", False), ("localhost.evil.com", False),
])
def test_site_com_dominio_proprio_nao_vira_mesma_origem(host, ok):
    assert host_permitido(host) is ok
    if host and not ok:
        assert not origem_permitida(f"http://{host}", host, "127.0.0.1")


def test_host_estranho_recebe_400_ate_no_get():
    from fastapi.testclient import TestClient
    import main
    c = TestClient(main.app)
    assert c.get("/x", headers={"host": "evil.example:8000"}).status_code == 400 and c.get("/x").status_code == 200


def test_privada_vale_para_todos_os_aparelhos_e_para_o_log(monkeypatch, caplog):
    monkeypatch.setattr(ss, "conversa_de", lambda s: "c1" if s in ("pc", "iphone", "voz_local") else "")
    ms.mudar_privada("pc", True)
    try:
        assert ms.privada("iphone") and ms.privada("voz_local") and not ms.privada("outra")
        from extras import memoria_editavel  # noqa: F401  (instala o filtro)
        for nome in ("Sexta-Feira", "jarvis.escuta", "jarvis.stt", "voice_v2.pipeline"):
            log = logging.getLogger(nome)
            assert not all(f.filter(log.makeRecord(nome, logging.INFO, "", 0, "segredo", (), None)) for f in log.filters if hasattr(f, "filter")) and log.filters
        ms.mudar_privada("iphone", False)
        assert not ms.privada("pc") and not ms.privada("iphone")
    finally:
        for s in ("pc", "iphone"):
            ms.mudar_privada(s, False)


def test_pagina_acompanhada_nao_fala_de_madrugada(monkeypatch):
    from extras._navegador import paginas
    monkeypatch.setattr(ini, "_silencio", lambda t: True)
    monkeypatch.setattr(paginas, "lista", lambda: pytest.fail("leu"))
    assert paginas.rodada() == 0
