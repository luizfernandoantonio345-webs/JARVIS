"""TI e seguranca: entendimento, leitura do ss/apt, limites da varredura e o
relatorio. Nada aqui varre a rede nem acessa a internet."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import command_agent as ca  # noqa: E402
from services import ti                    # noqa: E402


@pytest.mark.parametrize("msg,intent,alvo", [
    ("JARVIS, verifica a segurança do PC", "ti_auditoria", None),
    ("meu computador está seguro?", "ti_auditoria", None),
    ("quem está na minha rede?", "ti_rede", None),
    ("quais aparelhos estão conectados no wifi", "ti_rede", None),
    ("verifica as portas abertas do 192.168.0.1", "ti_portas", "192.168.0.1"),
    ("quais portas estão abertas no roteador", "ti_portas", "roteador"),
    ("quais portas estão abertas no meu pc", "ti_portas", "localhost"),
    ("verifica a segurança do site github.com", "ti_site", "github.com"),
    ("checa o certificado do site https://www.gov.br/receita", "ti_site", "www.gov.br"),
    ("como está a saúde do sistema", "ti_saude", None),
    ("tem algum erro no sistema?", "ti_saude", None),
])
def test_entende_os_pedidos(msg, intent, alvo):
    i = ca.entender(msg, usar_llm=False)
    assert i["intent"] == intent and i.get("alvo") == alvo


@pytest.mark.parametrize("msg", ["toca rede de intrigas", "o que é uma rede neural", "abre o github"])
def test_nao_rouba_outros_pedidos(msg):
    i = ca.entender(msg, usar_llm=False)
    assert not (i and i["intent"].startswith("ti_"))


SS = """udp   UNCONN 0 0 0.0.0.0:41641 0.0.0.0:*
udp   UNCONN 0 0 0.0.0.0:5353 0.0.0.0:* users:(("spotify",pid=1,fd=193))
udp   UNCONN 0 0 0.0.0.0:45991 0.0.0.0:*
tcp   LISTEN 0 4096 127.0.0.1:8000 0.0.0.0:* users:(("python",pid=2,fd=28))
tcp   LISTEN 0 4096 [::ffff:127.0.0.1]:64120 *:* users:(("java",pid=3,fd=1))
tcp   LISTEN 0 4096 100.94.227.47%tailscale0:443 0.0.0.0:*
tcp   LISTEN 0 4096 [fd7a:115c:a1e0::d037:e330]%tailscale0:8443 [::]:*
tcp   LISTEN 0 128 0.0.0.0:5900 0.0.0.0:* users:(("x11vnc",pid=4,fd=5))
"""


def test_portas_expostas_ignora_local_e_tailscale():
    expostas = {(p["proto"], p["porta"], p["processo"]) for p in ti.portas_expostas(SS)}
    assert expostas == {("udp", 41641, "tailscaled"), ("udp", 5353, "spotify"), ("udp", 45991, "?"),
                        ("tcp", 5900, "x11vnc")}


def test_atualizacoes_de_seguranca():
    apt = ("Listing...\nopenssl/noble-security 3.0.13-0ubuntu3.5 amd64 [upgradable from: 3.0.13-0ubuntu3.4]\n"
           "vim/noble-updates 2:9.1 amd64 [upgradable from: 2:9.0]\n")
    seg, todas = ti.atualizacoes(apt)
    assert seg == ["openssl"] and todas == ["openssl", "vim"]


@pytest.mark.parametrize("ip,ok", [("127.0.0.1", True), ("192.168.0.10", True), ("10.0.0.1", True),
                                   ("100.94.227.47", True), ("8.8.8.8", False), ("142.250.0.1", False)])
def test_varredura_so_em_endereco_do_dono(ip, ok):
    assert ti.permitido(ip) is ok


def test_varredura_recusa_endereco_de_terceiro(monkeypatch):
    monkeypatch.setattr(ti.socket, "gethostbyname", lambda h: "142.250.0.1")
    chamou = []
    monkeypatch.setattr(ti, "_aberta", lambda ip, p: chamou.append(p) or False)
    assert "não é seu" in ti.executar({"intent": "ti_portas", "alvo": "google.com"})
    assert chamou == []


def test_auditoria_acha_firewall_desligado_e_relatorio_traz_a_correcao(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_RELATORIOS", str(tmp_path))
    arquivos = {"/etc/ufw/ufw.conf": "ENABLED=no\n", "/etc/apt/apt.conf.d/20auto-upgrades": 'APT::Periodic::Unattended-Upgrade "1";'}
    monkeypatch.setattr(ti, "_ler", lambda c: arquivos.get(c, ""))
    saidas = {"ss": SS, "apt": "Listing...\n", "systemctl": "inactive\n", "getent": "sudo:x:27:luiz\n"}
    monkeypatch.setattr(ti, "_rodar", lambda cmd, segundos=20: saidas.get(cmd[0], ""))
    r = ti.executar({"intent": "ti_auditoria"})
    assert r.startswith("Verifiquei a segurança do PC: ") and "Alto: o firewall está desligado" in r
    relatorio = next(tmp_path.glob("*auditoria.md")).read_text()
    assert "sudo ufw allow in on tailscale0" in relatorio          # nao corta o acesso do iPhone
    assert "porta 5900 (x11vnc)" in relatorio
