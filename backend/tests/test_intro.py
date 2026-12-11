"""Musica de abertura e saudacao (routes/intro.py)."""
from datetime import datetime

import pytest

from routes import intro


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    c = intro.get_config()  # o mesmo modulo de config que a rota usa
    monkeypatch.setattr(c, "intro_enabled", True)
    monkeypatch.setattr(c, "intro_arquivo", "")
    monkeypatch.setattr(c, "intro_saudacao", True)
    monkeypatch.setattr(c, "intro_segundos", 15.0)
    monkeypatch.setattr(intro, "PASTA", tmp_path / "intro")
    return c


def test_sem_arquivo_so_saudacao(client, cfg):
    d = client.get("/intro").json()
    assert d["ativo"] is True and d["audio"] is None
    assert d["saudacao"].endswith("Todos os sistemas online.")
    assert client.get("/intro/audio").status_code == 404


def test_arquivo_da_pasta_e_servido(client, cfg, tmp_path):
    pasta = tmp_path / "intro"
    pasta.mkdir()
    (pasta / "leia-me.txt").write_text("nao e audio")
    (pasta / "tema.mp3").write_bytes(b"ID3" + b"\0" * 64)
    d = client.get("/intro").json()
    assert d["audio"] == "/intro/audio"
    r = client.get("/intro/audio")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"
    assert r.content.startswith(b"ID3") and "no-store" in r.headers["cache-control"]


def test_arquivo_configurado_precisa_ser_audio(client, cfg, tmp_path, monkeypatch):
    txt = tmp_path / "segredo.txt"
    txt.write_text("x")
    monkeypatch.setattr(cfg, "intro_arquivo", str(txt))
    assert client.get("/intro").json()["audio"] is None
    assert client.get("/intro/audio").status_code == 404


def test_desligada(client, cfg, monkeypatch):
    monkeypatch.setattr(cfg, "intro_enabled", False)
    assert client.get("/intro").json() == {"ativo": False}
    assert client.get("/intro/audio").status_code == 404


def test_limites(client, cfg, monkeypatch):
    monkeypatch.setattr(cfg, "intro_segundos", 999.0)
    monkeypatch.setattr(cfg, "intro_volume", 3.0)
    d = client.get("/intro").json()
    assert d["segundos"] == 120.0 and d["volume"] == 1.0


@pytest.mark.parametrize("hora,inicio", [(7, "Bom dia"), (13, "Boa tarde"), (21, "Boa noite"), (2, "Boa noite")])
def test_saudacao_pela_hora(cfg, hora, inicio):
    assert intro.saudacao(datetime(2026, 1, 1, hora)).startswith(inicio)
