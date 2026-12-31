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
    ("Sexta-Feira, verifica a segurança do PC", "ti_auditoria", None),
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
    # Agora devolve {fala, card}: fala curta para a voz, card com o relatório completo na tela.
    assert r["fala"].startswith("Verifiquei a segurança do PC: ") and "Alto: o firewall está desligado" in r["fala"]
    assert "sudo ufw allow in on tailscale0" in r["card"]          # o card mostra como corrigir
    relatorio = next(tmp_path.glob("*auditoria.md")).read_text(encoding="utf-8")
    assert "sudo ufw allow in on tailscale0" in relatorio          # nao corta o acesso do iPhone
    assert "porta 5900 (x11vnc)" in relatorio


def test_fabricante_por_mac(monkeypatch):
    monkeypatch.setattr(ti, "_oui_cache", None)
    monkeypatch.setattr(ti, "_OUI_BASES", (),)
    # base de teste em memoria, sem depender de arquivos do sistema
    monkeypatch.setattr(ti, "_carregar_oui", lambda: {"001451": "Apple", "482254": "TP-Link"})
    assert ti._fabricante("00:14:51:aa:bb:cc") == "Apple"
    assert ti._fabricante("48:22:54:59:a0:87") == "TP-Link"
    assert ti._fabricante("3e:8f:ca:12:f5:63") == "MAC aleatório (privacidade)"   # bit local
    assert ti._fabricante("aa:bb:cc:dd:ee:ff") == "MAC aleatório (privacidade)"   # 0xAA tem bit local
    assert ti._fabricante("f0:de:f1:00:00:00") == "fabricante desconhecido"        # universal, fora da base
    assert ti._fabricante("") == "" and ti._fabricante("sem-mac") == ""


def test_carregar_oui_le_formatos_nmap_e_ieee(monkeypatch, tmp_path):
    nmap = tmp_path / "nmap"; nmap.write_text("# cabecalho\n001451 Apple\n482254 TP-Link\n")
    ieee = tmp_path / "ieee"; ieee.write_text("00-21-9B   (hex)\t\tDell Inc.\n")
    monkeypatch.setattr(ti, "_oui_cache", None)
    monkeypatch.setattr(ti, "_OUI_BASES", (str(nmap), str(ieee)))
    db = ti._carregar_oui()
    assert db["001451"] == "Apple" and db["482254"] == "TP-Link" and db["00219B"] == "Dell Inc."


def test_rede_mostra_fabricante_quando_sem_nome(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_RELATORIOS", str(tmp_path))
    aparelhos = [
        {"ip": "192.168.0.110", "mac": "a4:b0:39:a5:8c:2a", "nome": "", "fabricante": "Shenzhen iComm",
         "novo": False, "este_pc": False, "roteador": False},
        {"ip": "192.168.0.108", "mac": "este PC", "nome": "luiz-pc", "fabricante": "",
         "novo": False, "este_pc": True, "roteador": False},
    ]
    monkeypatch.setattr(ti, "aparelhos_da_rede", lambda: (aparelhos, {"rede": "192.168.0.0/24"}))
    ti.executar({"intent": "ti_rede"})
    rel = next(tmp_path.glob("*rede.md")).read_text(encoding="utf-8")
    assert "Shenzhen iComm" in rel                # aparelho sem nome mostra o fabricante
    assert "(não identificado)" not in rel


def test_tipo_aparelho():
    assert ti._tipo_aparelho("", "", False, True) == "este PC"
    assert ti._tipo_aparelho("", "", True, False) == "roteador"
    assert ti._tipo_aparelho("MAC aleatório (privacidade)", "", False, False) == "celular/tablet (MAC privado)"
    assert ti._tipo_aparelho("AltoBeam Inc.", "", False, False).startswith("IoT")
    assert ti._tipo_aparelho("Apple", "", False, False).startswith("Apple")
    assert ti._tipo_aparelho("Intel Corporate", "", False, False) == "computador"
    assert ti._tipo_aparelho("Marca Nova XYZ", "", False, False) == "desconhecido"


def test_arp_vizinhos_ignora_failed(monkeypatch):
    import ipaddress
    net = ipaddress.ip_network("192.168.0.0/24")
    saida = ("192.168.0.1 dev wlan0 lladdr 48:22:54:59:a0:87 REACHABLE\n"
             "192.168.0.50 dev wlan0 lladdr aa:bb:cc:dd:ee:ff STALE\n"
             "192.168.0.60 dev wlan0  FAILED\n"
             "192.168.0.70 dev wlan0 lladdr 11:22:33:44:55:66 INCOMPLETE\n"
             "10.0.0.9 dev eth0 lladdr 99:99:99:99:99:99 REACHABLE\n")   # fora da rede
    monkeypatch.setattr(ti, "_rodar", lambda cmd, segundos=20: saida)
    v = ti._arp_vizinhos(net)
    assert v == {"192.168.0.1": "48:22:54:59:a0:87", "192.168.0.50": "aa:bb:cc:dd:ee:ff"}


def test_descobrir_usa_nmap_quando_existe(monkeypatch):
    import ipaddress
    chamadas = []
    monkeypatch.setattr(ti.shutil, "which", lambda b: "/usr/bin/nmap" if b == "nmap" else None)
    monkeypatch.setattr(ti, "_rodar", lambda cmd, segundos=20: chamadas.append(cmd) or "")
    ti._descobrir(ipaddress.ip_network("192.168.0.0/24"))
    assert chamadas and chamadas[0][0] == "nmap" and "-sn" in chamadas[0]


def test_descobrir_cai_no_ping_sem_nmap(monkeypatch):
    import ipaddress
    monkeypatch.setattr(ti.shutil, "which", lambda b: None)
    pingados = []
    monkeypatch.setattr(ti, "_ping", lambda ip: pingados.append(ip) or False)
    ti._descobrir(ipaddress.ip_network("192.168.0.0/30"))   # poucos IPs
    assert pingados   # usou ping como fallback
