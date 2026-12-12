"""Atalhos aprendidos por voz e sugeridos pelo caderno."""
from __future__ import annotations

import json
import time

import pytest

from services import caderno, habilidades as hb


@pytest.fixture
def hab(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "1")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    return hb


@pytest.mark.parametrize("frase,gatilho,alvo", [
    ("Jarvis, quando eu disser modo foco, toca lo-fi no YouTube", "modo foco", "toca lo-fi no YouTube"),
    ("quando eu falar bom dia é pra tocar minha playlist Bom Dia", "bom dia", "tocar minha playlist Bom Dia"),
    ("quando eu disser academia quer dizer qual a minha rotina de hoje", "academia", "qual a minha rotina de hoje"),
    ("quando eu disser hora do inglês, faça abrir o Duolingo", "hora do inglês", "abrir o Duolingo"),
])
def test_ensinar_por_voz(hab, frase, gatilho, alvo):
    fala = hab.comando(frase)
    assert fala and gatilho in fala
    assert hab.traduzir(f"Jarvis, {gatilho}!") == alvo


def test_frase_normal_nao_e_atalho(hab):
    hab.comando("quando eu disser modo foco, toca lo-fi")
    assert hab.traduzir("modo foco agora") is None
    assert hab.comando("quando eu era criança eu gostava de futebol") is None


def test_listar_e_esquecer(hab):
    assert "Ainda não aprendi" in hab.comando("quais atalhos você aprendeu")
    hab.comando("quando eu disser modo foco, toca lo-fi")
    assert "modo foco" in hab.comando("quais são os atalhos")
    assert "esquecido" in hab.comando("esquece o atalho modo foco")
    assert hab.traduzir("modo foco") is None


def test_sugestao_do_caderno_so_vale_depois_de_aprovada(hab):
    caderno.registrar("s", "me mande um lembrete do horário certo da academia",
                      "Quando devo lembrar o senhor de me mande...?", "comando", "regra")
    caderno.registrar("s", "qual a minha rotina de hoje", "Hoje o senhor tem: academia às 19h.", "comando", "regra")
    assert hab.sugerir() == 1
    assert hab.traduzir("me mande um lembrete do horário certo da academia") is None
    assert "sugest" in hab.comando("quais atalhos você aprendeu")
    assert "1 atalho" in hab.comando("aprova os atalhos")
    assert hab.traduzir("me mande um lembrete do horário certo da academia") == "qual a minha rotina de hoje"


def test_sugestao_ignora_sessoes_e_intervalos_diferentes(hab, monkeypatch):
    caderno.registrar("a", "xyz", "Não entendi.", "modelo")
    caderno.registrar("b", "que horas são", "São 15h.", "comando")
    agora = time.time()
    monkeypatch.setattr(caderno.time, "time", lambda: agora + 1000)
    caderno.registrar("b", "abc", "Não entendi.", "modelo")
    monkeypatch.setattr(caderno.time, "time", lambda: agora + 1000 + hb.JANELA_SUGESTAO_S + 5)
    caderno.registrar("b", "que horas são", "São 15h.", "comando")
    assert hb.sugerir() == 0


def test_rota_usa_o_atalho_e_anota_a_frase_original(client, hab, monkeypatch):
    from routes import chat as chat_mod
    monkeypatch.setattr(chat_mod, "_with_memory_context", lambda m: m)
    monkeypatch.setattr(chat_mod, "_comando_v6", lambda m: None)
    monkeypatch.setattr(chat_mod, "_modo_dono", lambda m: None)
    vistos = []
    monkeypatch.setattr(chat_mod, "try_command", lambda m, s: vistos.append(m) or {"reply": "ok"})
    monkeypatch.setattr(chat_mod, "_instant_para_resposta", lambda i: ("Tocando lo-fi.", "Tocando lo-fi."))
    client.post("/chat/stream", json={"message": "quando eu disser modo foco, toca lo-fi", "session_id": "s"})
    r = client.post("/chat/stream", json={"message": "Jarvis, modo foco", "session_id": "s"})
    assert vistos == ["toca lo-fi"]
    assert json.loads(r.text.splitlines()[0][6:])["response"] == "Tocando lo-fi."
    c = caderno._conn()
    assert c.execute("SELECT pergunta FROM experiencias").fetchall() == [("Jarvis, modo foco",)]
    c.close()
