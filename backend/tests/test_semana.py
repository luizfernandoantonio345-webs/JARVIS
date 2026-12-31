"""Resumo da semana do caderno: painel de saude e aviso na segunda-feira."""
from __future__ import annotations

from datetime import datetime

import pytest

from services import caderno, semana


@pytest.fixture
def cad(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    monkeypatch.setattr(semana, "ESTADO", tmp_path / "semana.json")
    monkeypatch.setattr(semana, "traducoes", lambda dias=7: 2)
    monkeypatch.setattr(semana, "_conhecimentos", lambda: 5)
    return caderno


def test_conta_lentas_e_resultados(cad):
    cad.registrar("s", "a", "ok", "modelo", "ollama:x", ms=31000)
    cad.registrar("s", "b", "ok", "comando", "regra", ms=100)
    cad.registrar("prova-x", "c", "ok", "modelo", "ollama:x", ms=90000)   # prova nao conta
    r = semana.resumo()
    assert r["conversas"] == 2 and r["lentas"] == 1 and r["traducoes"] == 2 and r["conhecimentos"] == 5
    assert "1 lentas (mais de 20 s)" in semana.texto(r) and "5 conhecimentos" in semana.texto(r)


def test_painel_acusa_muitas_lentas(cad):
    for i in range(4):
        cad.registrar("s", f"p{i}", "ok", "modelo", "ollama:x", ms=25000 if i < 2 else 2000)
    item = semana.item_de_saude()
    assert not item["ok"] and "2 lentas" in item["detalhe"]


def test_aviso_so_na_segunda_e_uma_vez(cad):
    enviados = []
    assert semana.enviar_se_segunda(datetime(2026, 12, 22, 2, 5), lambda t, c: enviados.append(c)) is None  # terca
    assert semana.enviar_se_segunda(datetime(2026, 12, 21, 2, 5), lambda t, c: enviados.append(c))           # segunda
    assert semana.enviar_se_segunda(datetime(2026, 12, 21, 9, 0), lambda t, c: enviados.append(c)) is None
    assert len(enviados) == 1 and enviados[0].startswith("Semana da Sexta-Feira")


def test_caderno_desligado(monkeypatch):
    monkeypatch.setenv("JARVIS_CADERNO", "0")
    assert semana.item_de_saude()["ok"]
    assert semana.enviar_se_segunda(datetime(2026, 12, 21, 2, 5), lambda t, c: pytest.fail("nao devia")) is None
