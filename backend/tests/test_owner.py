"""Modo Dono: hash da senha, elevação e bypass do WAF para o dono."""
from __future__ import annotations

import importlib

import pytest


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_OWNER_HASH_FILE", str(tmp_path / "owner.hash"))
    monkeypatch.delenv("JARVIS_OWNER_ELEVATION_MIN", raising=False)
    from security import owner as mod
    importlib.reload(mod)
    mod.revoke()
    yield mod
    mod.revoke()


def test_senha_nao_fica_em_texto(owner, tmp_path):
    owner.set_passphrase("Santoss14!@@")
    conteudo = (tmp_path / "owner.hash").read_text()
    assert "Santoss" not in conteudo and "14!@@" not in conteudo
    assert owner.is_configured()


def test_verify_constante(owner):
    owner.set_passphrase("segredo-do-dono")
    assert owner.verify("segredo-do-dono") is True
    assert owner.verify("segredo-do-don") is False
    assert owner.verify("") is False
    assert owner.verify("SEGREDO-DO-DONO") is False


def test_senha_curta_recusada(owner):
    with pytest.raises(ValueError):
        owner.set_passphrase("ab")


def test_elevacao_expira(owner, monkeypatch):
    owner.set_passphrase("minha-senha")
    assert owner.is_elevated() is False
    owner.grant("teste")
    assert owner.is_elevated() is True and owner.segundos_restantes() > 0
    # força o tempo para frente
    monkeypatch.setattr(owner.time, "time", lambda: owner._elevated_until + 1)
    assert owner.is_elevated() is False


def test_try_authorize(owner):
    owner.set_passphrase("abre-te-sesamo")
    assert owner.try_authorize("nao e a senha") is False
    assert owner.is_elevated() is False
    assert owner.try_authorize("  abre-te-sesamo  ") is True   # ignora espaços
    assert owner.is_elevated() is True


def test_revoke(owner):
    owner.set_passphrase("x12345")
    owner.grant()
    owner.revoke()
    assert owner.is_elevated() is False and owner.segundos_restantes() == 0


def test_janela_configuravel(owner, monkeypatch):
    monkeypatch.setenv("JARVIS_OWNER_ELEVATION_MIN", "1")
    assert owner._janela_s() == 60
    monkeypatch.setenv("JARVIS_OWNER_ELEVATION_MIN", "lixo")
    assert owner._janela_s() == 1800


# ── Bypass do WAF para o dono ─────────────────────────────────────────────────
class _FakeClient:
    def __init__(self, host): self.host = host


class _FakeReq:
    def __init__(self, host): self.client = _FakeClient(host)


def test_waf_bypass_loopback(monkeypatch):
    from middleware import input_guard as ig
    monkeypatch.delenv("JARVIS_WAF_SEM_BYPASS", raising=False)
    assert ig._dono_livre(_FakeReq("127.0.0.1")) is True
    assert ig._dono_livre(_FakeReq("::1")) is True
    assert ig._dono_livre(_FakeReq("192.168.0.50")) is False   # outro aparelho da rede não


def test_waf_bypass_por_elevacao(owner, monkeypatch):
    from middleware import input_guard as ig
    monkeypatch.delenv("JARVIS_WAF_SEM_BYPASS", raising=False)
    owner.set_passphrase("dono123")
    owner.grant()
    # mesmo vindo de outro IP, se o dono está elevado, passa
    assert ig._dono_livre(_FakeReq("192.168.0.50")) is True


def test_waf_sem_bypass_trava_ate_loopback(monkeypatch):
    from middleware import input_guard as ig
    monkeypatch.setenv("JARVIS_WAF_SEM_BYPASS", "1")
    assert ig._dono_livre(_FakeReq("127.0.0.1")) is False


# ── Fluxo do Modo Dono no chat ────────────────────────────────────────────────
def test_modo_dono_no_chat(owner, monkeypatch):
    from services import chat_service as chat
    senha = "senha-ficticia-de-teste"
    owner.set_passphrase(senha)
    r = chat._modo_dono(senha)
    assert r and "liberado" in r.lower() and owner.is_elevated()
    assert "ativo" in chat._modo_dono("modo dono").lower()
    assert "encerrado" in chat._modo_dono("sair do modo dono").lower()
    assert owner.is_elevated() is False
    assert chat._modo_dono("oi jarvis") is None
    assert chat._modo_dono("modo dono") == owner.CHALLENGE
