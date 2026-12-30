"""Prova fixa toda noite: avisa quando um caso que passava passa a falhar."""
from __future__ import annotations

import json

import pytest

from services import prova_noturna as pn


def _prova(pasta, quando, oks):
    casos = [{"id": f"c{i}", "ok": ok} for i, ok in enumerate(oks)]
    dado = {"quando": quando, "acertos": sum(oks), "total": len(oks), "casos": casos}
    (pasta / f"prova-{quando.replace(' ', '-').replace(':', '')}.json").write_text(json.dumps(dado))


@pytest.fixture
def pasta(tmp_path, monkeypatch):
    monkeypatch.setattr(pn, "PASTA", tmp_path)
    monkeypatch.setattr(pn, "ESTADO", tmp_path / "estado.json")
    return tmp_path


def test_aviso_quando_um_caso_piora(pasta):
    _prova(pasta, "2026-12-18 02:00:00", [True, True, True])
    _prova(pasta, "2026-12-19 02:00:00", [True, False, True])
    enviados = []
    texto = pn.avaliar(enviar=lambda t, c: enviados.append(c))
    assert enviados == [texto] and "2 de 3" in texto and "c1" in texto


def test_sem_piora_nao_avisa(pasta):
    _prova(pasta, "2026-12-18 02:00:00", [True, False, True])
    _prova(pasta, "2026-12-19 02:00:00", [True, True, True])
    assert pn.avaliar(enviar=lambda t, c: pytest.fail("nao devia avisar")) is None


def test_mesma_prova_avisa_uma_vez_so(pasta):
    _prova(pasta, "2026-12-18 02:00:00", [True, True])
    _prova(pasta, "2026-12-19 02:00:00", [True, False])
    enviados = []
    pn.avaliar(enviar=lambda t, c: enviados.append(c))
    pn.avaliar(enviar=lambda t, c: enviados.append(c))
    assert len(enviados) == 1


def test_noites_seguidas_no_minimo(pasta):
    for dia, oks in ((14, [False, False, True]), (15, [True, True, False]), (16, [True, True, True])):
        _prova(pasta, f"2026-12-{dia} 02:00:00", oks)
    assert pn.noites_no_minimo(pn.provas()) == 2   # minimo = total - 1


def test_painel(pasta):
    assert pn.item_de_saude()["ok"] and "ainda" in pn.item_de_saude()["detalhe"]
    _prova(pasta, "2026-12-18 02:00:00", [True, True, True])
    _prova(pasta, "2026-12-19 02:00:00", [True, False, True])
    item = pn.item_de_saude()
    assert not item["ok"] and "2/3" in item["detalhe"] and "c1" in item["detalhe"]


def test_desligado(monkeypatch):
    monkeypatch.setenv("JARVIS_PROVA_NOTURNA", "0")
    assert not pn.ligado()
