"""Notificacoes (Web Push): inscricao, criptografia de ponta a ponta,
assinatura VAPID e limpeza de aparelho que saiu. Nada sai para a internet:
o POST para o servico de push e interceptado."""
from __future__ import annotations

import base64
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@pytest.fixture
def push(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_PUSH_DIR", str(tmp_path / "push"))
    monkeypatch.setenv("JARVIS_CORS_ORIGINS", "http://localhost:8000,https://pc.tail0.ts.net")
    from services import notificacoes
    return notificacoes


@pytest.fixture
def iphone():
    """Um 'iPhone' falso: par de chaves P-256 e segredo de autenticacao,
    exatamente como o navegador gera na inscricao."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = os.urandom(16)
    sub = {"endpoint": "https://web.push.apple.com/QGuL3abc", "keys": {"p256dh": _b64(pub), "auth": _b64(auth)}}
    return sub, priv, auth


class _Resp:
    def __init__(self, code):
        self.status_code = code
        self.text = ""
        self.headers = {}
        self.reason = "Gone" if code == 410 else "Created"


def test_chave_publica_e_ponto_ec_valido(push):
    k = _unb64(push.chave_publica())
    assert len(k) == 65 and k[0] == 4                  # ponto P-256 sem compressao
    assert push.chave_publica() == push.chave_publica()  # estavel (nao gera de novo)
    pem = next(p for p in os.listdir(os.environ["JARVIS_PUSH_DIR"]) if p.endswith(".pem"))
    modo = os.stat(os.path.join(os.environ["JARVIS_PUSH_DIR"], pem)).st_mode & 0o777
    assert os.name == "nt" or modo == 0o600                                 # chave privada so do dono


def test_inscricao_rejeita_lixo(push):
    assert not push.inscrever({"endpoint": "http://inseguro"}, "x")
    assert not push.inscrever({"endpoint": "https://a", "keys": {}}, "x")
    assert push.aparelhos() == []


def test_aviso_chega_cifrado_e_so_o_aparelho_le(push, iphone, monkeypatch):
    import http_ece
    import jwt  # noqa: F401  (vem com o py-vapid)
    sub, priv, auth = iphone
    assert push.inscrever(sub, "iPhone")
    pedidos = []

    def post(url, data=None, headers=None, timeout=None, **kw):
        pedidos.append((url, data, headers))
        return _Resp(201)

    monkeypatch.setattr("requests.post", post)
    assert push.enviar("Lembrete", "Senhor, lembrete: comprar pão.") == 1
    url, corpo, cab = pedidos[0]
    assert url == sub["endpoint"]
    assert b"comprar" not in corpo                       # nada em texto puro no caminho
    claro = http_ece.decrypt(corpo, private_key=priv, auth_secret=auth, version="aes128gcm")
    dados = json.loads(claro)
    assert dados["title"] == "Lembrete" and dados["body"] == "Senhor, lembrete: comprar pão."
    # assinatura VAPID com o contato https exigido pela Apple
    autorizacao = cab.get("Authorization") or cab.get("authorization")
    assert autorizacao.startswith("vapid t=") and ",k=" in autorizacao
    token = autorizacao.split("t=")[1].split(",")[0]
    claims = json.loads(_unb64(token.split(".")[1]))
    assert claims["sub"] == "https://pc.tail0.ts.net" and claims["aud"] == "https://web.push.apple.com"


def test_aparelho_que_saiu_e_removido(push, iphone, monkeypatch):
    sub, _, _ = iphone
    push.inscrever(sub, "iPhone")
    monkeypatch.setattr("requests.post", lambda *a, **k: _Resp(410))
    assert push.enviar("Sexta-Feira", "oi") == 0
    assert push.aparelhos() == []


def test_reinscrever_nao_duplica(push, iphone):
    sub, _, _ = iphone
    push.inscrever(sub, "iPhone")
    push.inscrever(sub, "iPhone")
    assert len(push.aparelhos()) == 1


def test_rotas(push, iphone, monkeypatch, client):
    sub, _, _ = iphone
    monkeypatch.setattr("requests.post", lambda *a, **k: _Resp(201))
    assert len(_unb64(client.get("/push/chave").json()["chave"])) == 65
    r = client.post("/push/inscrever", json={"subscription": sub}, headers={"user-agent": "Mozilla (iPhone)"})
    assert r.status_code == 200 and r.json()["aparelhos"] == 1
    assert push.aparelhos()[0]["nome"] == "iPhone"
    assert client.post("/push/teste").json()["entregues"] == 1
    assert client.post("/push/inscrever", json={"subscription": {"endpoint": "x"}}).status_code == 400


def test_outra_origem_nao_inscreve(push, iphone, client):
    """Um site qualquer aberto no navegador nao pode inscrever aparelho na Sexta-Feira."""
    sub, _, _ = iphone
    r = client.post("/push/inscrever", json={"subscription": sub}, headers={"origin": "https://site-malicioso.com"})
    assert r.status_code == 403
    assert push.aparelhos() == []
