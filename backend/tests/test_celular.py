"""Aviso de celular fora do Tailscale."""
from __future__ import annotations

import time

import pytest

from services import celular


def _status(online=False, visto="2026-11-30T22:04:09.1Z", os_="iOS"):
    return {"Peer": {"x": {"HostName": "localhost", "OS": os_, "Online": online, "LastSeen": visto}},
            "Self": {"HostName": "pc", "OS": "linux"}}


@pytest.fixture(autouse=True)
def _estado(tmp_path, monkeypatch):
    monkeypatch.setattr(celular, "ESTADO", tmp_path / "celular.json")
    monkeypatch.delenv("JARVIS_AVISO_CELULAR", raising=False)


AGORA = 1796947200.0   # 2026-12-11 00:00 UTC


def test_dias_fora():
    (a,) = celular.aparelhos(_status(), AGORA)
    assert a["sistema"] == "iOS" and not a["online"] and 10 < a["dias_fora"] < 11
    assert celular.aparelhos(_status(online=True), AGORA)[0]["dias_fora"] == 0
    assert celular.aparelhos(_status(os_="linux"), AGORA) == []


def test_avisa_uma_vez_por_dia():
    enviados = []
    env = lambda t, c: enviados.append(c)
    assert "10 dias" in celular.verificar(AGORA, _status(), env)
    assert celular.verificar(AGORA + 3600, _status(), env) is None
    assert celular.verificar(AGORA + 86400 + 1, _status(), env)
    assert len(enviados) == 2


def test_nao_avisa_conectado_ou_recente_ou_desligado(monkeypatch):
    env = lambda t, c: pytest.fail("nao devia avisar")
    assert celular.verificar(AGORA, _status(online=True), env) is None
    assert celular.verificar(AGORA, _status(visto="2026-12-10T22:00:00Z"), env) is None
    monkeypatch.setenv("JARVIS_AVISO_CELULAR", "0")
    assert celular.verificar(AGORA, _status(), env) is None


def test_sem_tailscale(monkeypatch):
    monkeypatch.setattr(celular, "_status", lambda: None)
    assert celular.aparelhos() is None
    assert celular.item_de_saude()["ok"]


def test_painel_de_saude(monkeypatch):
    monkeypatch.setattr(celular, "_status", lambda: _status())
    i = celular.item_de_saude()
    assert not i["ok"] and "Tailscale" in i["detalhe"]
