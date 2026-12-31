"""TI e seguranca do ambiente do dono, por voz.

    "Sexta-Feira, verifica a segurança do PC"      auditoria (firewall, portas expostas,
                                              atualizacoes de seguranca, SSH...)
    "Sexta-Feira, quem está na minha rede?"        aparelhos na rede de casa (avisa os novos)
    "Sexta-Feira, quais portas estão abertas no 192.168.0.1?"
    "Sexta-Feira, verifica a segurança do site exemplo.com.br"
    "Sexta-Feira, como está a saúde do sistema?"   servicos com falha, erros, disco, memoria

Defensivo e sem filtro para o que e do dono: varredura de portas so em
enderecos dele (este PC, rede de casa, Tailscale). Site de terceiros: so o que
qualquer navegador ve (certificado e cabecalhos). Nada aqui muda o sistema: os
comandos de correcao (sudo) vao no relatorio para o dono rodar.

Relatorios: backend/data/relatorios/ (fora do git).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import ssl
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from utils.texto import sem_acento

log = logging.getLogger("jarvis.ti")

ALTO, MEDIO, BAIXO, OK = "alto", "médio", "baixo", "ok"
_PESO = {ALTO: 0, MEDIO: 1, BAIXO: 2, OK: 3}

# ── Entender ──────────────────────────────────────────────────────────────────

_RE_AUDITORIA = re.compile(
    r"\b(verifica|verifique|checa|cheque|analisa|analise|faz|faca|roda|rode|confere)\b.*\b(seguranca|auditoria|vulnerabilidades?)\b"
    r".*\b(pc|computador|maquina|sistema|notebook|linux|ubuntu)\b|\b(meu|o) (pc|computador|sistema) (esta|ta) seguro\b|"
    r"\bauditoria de seguranca\b|\b(verifica|verifique|checa) (a )?seguranca\b$")
_RE_REDE = re.compile(
    r"\b(quem|quantos|quais|que) (aparelhos|dispositivos|esta|estao|tem)\b.*\b(minha rede|na rede|rede de casa|wi-?fi|wifi)\b|"
    r"\b(escaneia|escaneie|varre|varra|verifica|verifique|lista|liste|mostra)\b.*\b(minha rede|a rede|rede de casa|rede local|wi-?fi|wifi)\b")
_RE_PORTAS = re.compile(r"\b(portas?)\b.*\b(abertas?|aberto|expostas?)\b|"
                        r"\b(escaneia|escaneie|varre|varra|verifica|verifique|checa|cheque|testa|teste)\b.*\bportas?\b")
_RE_SITE = re.compile(r"\b(seguranca|certificado|ssl|https|cabecalhos)\b.*\b(do |da |de )?(site|pagina|dominio)\b\s*(.+)?$")
_RE_SAUDE = re.compile(
    r"\b(saude|status|estado) do (sistema|pc|computador|linux)\b|\bcomo (esta|ta) o (sistema|pc|computador)\b|"
    r"\b(tem|ha) (algum )?(erro|problema|falha)s? no (sistema|pc|computador|linux)\b|\bservicos? (com falha|falhando|quebrados?)\b")
_RE_SPECS = re.compile(
    r"\b(especifica\w*|configurac\w*|config|hardware|ficha tecnica)\b.*\b(pc|computador|maquina|notebook|sistema)\b|"
    r"\b(qual|que|quais|marca|modelo|nome)\b.*\b(processador|cpu|disco\w*|ssd|hd|placa de video|gpu|memoria|ram)\b|"
    r"\bquanto (?:de )?(?:espaco|disco)\b.*\b(?:tenho|sobra|resta|pc|computador|livre)\b|\bcomo (?:esta|ta) o (?:disco|hd|ssd|armazenamento)\b|"
    r"\b(quanta|quanto) (memoria|ram)\b|\bo que (tem|roda) (nesse|neste|no) (pc|computador|notebook)\b")
_RE_ALVO = re.compile(r"\b((?:\d{1,3}\.){3}\d{1,3}|localhost|[a-z0-9-]+(?:\.[a-z0-9-]+)+)\b")


_CONCEITO = re.compile(r"(?:(?:me )?expli\w+|o que (?:e|eh|sao|significa|acontece|fazer|causa)|por ?que|pra que|para que|como (?:funciona|ver|evitar|resolver|se|faco|fazer|saber|diminuir|reduzir)|"
                       r"qual (?:e )?(?:(?:[oa] )?melhor|a diferenca|o cuidado|a funcao|o papel|a vantagem)|quais (?:sao )?(?:as etapas|os cuidados|as vantagens|as diferencas)|quando (?:usar|devo|vale))\b")
_DESTE_PC = re.compile(r"\b(?:meu|minha|meus|minhas|(?:desse|deste|nesse|neste|esse|este|do|no) (?:pc|computador|notebook)|de casa|daqui)\b")


def entender(t: str, original: str = "") -> dict | None:
    """t normalizado (minusculo, sem acento, sem pontuacao). O alvo (IP,
    site) sai do original: a normalizacao apaga os pontos."""
    if _CONCEITO.match(t) and not _DESTE_PC.search(t):
        return None                              # "o que fazer quando o disco do servidor enche?": e estudo
    o = sem_acento((original or t).lower())
    if _RE_REDE.search(t):
        return {"intent": "ti_rede"}
    if _RE_PORTAS.search(t):
        m = _RE_ALVO.search(o.split("porta", 1)[-1])
        alvo = m.group(1) if m else "localhost"
        if re.search(r"\b(roteador|modem)\b", t):
            alvo = "roteador"
        return {"intent": "ti_portas", "alvo": alvo}
    if _RE_SITE.search(t):
        alvo = _RE_ALVO.search(re.split(r"\b(?:site|pagina|dominio)\b", o, maxsplit=1)[-1])
        if alvo and "." in alvo.group(1):
            return {"intent": "ti_site", "alvo": alvo.group(1)}
    if _RE_SPECS.search(t):
        return {"intent": "ti_specs"}
    if _RE_AUDITORIA.search(t):
        return {"intent": "ti_auditoria"}
    if _RE_SAUDE.search(t):
        return {"intent": "ti_saude"}
    return None


# ── Utilitarios ───────────────────────────────────────────────────────────────

def _rodar(cmd: list[str], segundos: int = 20) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=segundos)
        return r.stdout
    except Exception as e:
        log.info("[TI] %s falhou: %s", cmd[0], e)
        return ""


def _ler(caminho: str) -> str:
    try:
        return Path(caminho).read_text(errors="replace")
    except OSError:
        return ""


def _achado(nivel: str, titulo: str, detalhe: str = "", correcao: str = "") -> dict:
    return {"nivel": nivel, "titulo": titulo, "detalhe": detalhe, "correcao": correcao}


def pasta_relatorios() -> Path:
    p = Path(os.getenv("JARVIS_RELATORIOS") or Path(__file__).resolve().parent.parent / "data" / "relatorios")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _montar_relatorio(titulo: str, achados: list[dict], extra: str = "") -> str:
    """Monta o markdown do relatório (o mesmo que vai pro card da tela)."""
    linhas = [f"# {titulo}", "", f"_{datetime.now():%d/%m/%Y %H:%M}_", ""]
    for a in sorted(achados, key=lambda a: _PESO[a["nivel"]]):
        marca = {ALTO: "🔴", MEDIO: "🟠", BAIXO: "🟡", OK: "🟢"}[a["nivel"]]
        linhas.append(f"## {marca} {a['titulo']}")
        if a["detalhe"]:
            linhas += ["", a["detalhe"]]
        if a["correcao"]:
            linhas += ["", "Como corrigir:", "", "```bash", a["correcao"], "```"]
        linhas.append("")
    if extra:
        linhas += [extra, ""]
    return "\n".join(linhas)


def _relatorio(nome: str, titulo: str, achados: list[dict], extra: str = "") -> Path:
    f = pasta_relatorios() / f"{datetime.now():%Y%m%d-%H%M}-{nome}.md"
    f.write_text(_montar_relatorio(titulo, achados, extra), encoding="utf-8")
    return f


def _resp(fala: str, card: str) -> dict:
    """Resposta com duas faces: 'fala' (TTS, curta) e 'card' (markdown completo na tela)."""
    return {"fala": fala, "card": card}


def _abrir(f: Path) -> None:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return
    cmd = ["code", str(f)] if shutil.which("code") else ["xdg-open", str(f)]
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception:
        pass


def _falar(abertura: str, achados: list[dict], na_tela: bool = True) -> str:
    """Fala curta: quantos pontos e os 3 mais graves. O relatório completo vai no card da tela."""
    graves = [a for a in sorted(achados, key=lambda a: _PESO[a["nivel"]]) if a["nivel"] != OK]
    if not graves:
        texto = f"{abertura}: tudo certo, senhor."
    else:
        n = len(graves)
        texto = f"{abertura}: {n} ponto{'s' if n > 1 else ''} de atenção. " + " ".join(
            f"{a['nivel'].capitalize()}: {a['titulo']}." for a in graves[:3])
    if na_tela:
        texto += (" Os detalhes e como corrigir estão no card na tela, senhor." if graves
                  else " O relatório completo está no card na tela.")
    return texto


# ── Auditoria do PC ───────────────────────────────────────────────────────────

_LOCAL = ("127.", "::1", "[::1]", "localhost")


def _tailscale(ip) -> bool:
    return ip in ipaddress.ip_network("100.64.0.0/10") if ip.version == 4 else ip in ipaddress.ip_network("fd7a:115c:a1e0::/48")


# porta conhecida quando o dono do processo e o sistema (sem sudo nao aparece)
_PORTAS_SISTEMA = {41641: "tailscaled", 5353: "avahi-daemon", 1900: "ssdp", 546: "dhcp", 68: "dhcp", 631: "cups"}


def portas_expostas(saida_ss: str) -> list[dict]:
    """`ss -tulnpH`: o que escuta para a rede (nao so para este PC)."""
    out = []
    for linha in saida_ss.splitlines():
        partes = linha.split()
        if len(partes) < 5:
            continue
        proto, local = partes[0], partes[4]
        endereco, _, porta = local.rpartition(":")
        endereco = endereco.split("%")[0].strip("[]")
        if endereco.startswith(_LOCAL) or endereco.startswith("fe80") or endereco.startswith("224."):
            continue
        try:
            ip = ipaddress.ip_address(endereco) if endereco not in ("*", "0.0.0.0", "::") else None
        except ValueError:
            ip = None
        if ip and getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if ip and (ip.is_loopback or _tailscale(ip)):
            continue   # so este PC / so o Tailscale (rede privada do dono) alcanca
        processo = m.group(1) if (m := re.search(r'users:\(\("([^"]+)"', linha)) else \
            _PORTAS_SISTEMA.get(int(porta) if porta.isdigit() else 0, "?")
        out.append({"proto": proto, "porta": int(porta) if porta.isdigit() else porta, "endereco": endereco or "*",
                    "processo": processo})
    vistos, unicos = set(), []
    for p in out:
        k = (p["proto"], p["porta"], p["processo"])
        if k not in vistos:
            vistos.add(k)
            unicos.append(p)
    return unicos


# servicos que escutam na rede por padrao no desktop e sao esperados
_ESPERADOS = {"avahi-daemon": "descoberta de aparelhos (mDNS)", "cups-browsed": "impressoras", "cups": "impressoras",
              "ssdp": "descoberta de aparelhos (SSDP)", "dhcp": "endereço da rede (DHCP)", "systemd-resolve": "DNS local",
              "tailscaled": "Tailscale", "kdeconnectd": "KDE Connect", "chrome": "Chrome (Cast/descoberta)",
              "spotify": "Spotify (Connect)"}


def atualizacoes(saida_apt: str) -> tuple[list[str], list[str]]:
    """(de seguranca, total) de `apt list --upgradable`."""
    pacotes = [l.split("/")[0] for l in saida_apt.splitlines() if "/" in l and "upgradable" in l]
    seguranca = [l.split("/")[0] for l in saida_apt.splitlines() if "/" in l and "-security" in l.split()[0]]
    return seguranca, pacotes


def auditoria() -> tuple[list[dict], dict]:
    achados: list[dict] = []
    # firewall
    ufw = _ler("/etc/ufw/ufw.conf")
    if re.search(r"^ENABLED=no", ufw, re.M):
        achados.append(_achado(ALTO, "o firewall está desligado",
                               "Sem firewall, qualquer serviço que escute na rede fica alcançável por outros aparelhos do "
                               "Wi-Fi. A Sexta-Feira escuta só neste PC; o acesso do iPhone vem pelo Tailscale, que precisa ser "
                               "liberado antes de ligar o firewall.",
                               "sudo ufw default deny incoming\nsudo ufw default allow outgoing\n"
                               "sudo ufw allow in on tailscale0   # mantém o acesso do iPhone pelo Tailscale\nsudo ufw enable"))
    elif ufw:
        achados.append(_achado(OK, "firewall ligado"))
    # portas expostas
    expostas = portas_expostas(_rodar(["ss", "-tulnpH"]))
    sem_firewall = "ENABLED=no" in ufw
    # TCP de programa desconhecido e o que importa; UDP sem dono visivel
    # (precisa sudo para ver) e quase sempre descoberta de aparelhos: so informa
    tcp = [p for p in expostas if p["processo"] not in _ESPERADOS and p["proto"] == "tcp"]
    udp = [p for p in expostas if p["processo"] not in _ESPERADOS and p["proto"] != "tcp"]
    if tcp:
        lista = "\n".join(f"- porta {p['porta']} ({p['processo']}) em {p['endereco']}" for p in tcp)
        achados.append(_achado(MEDIO if sem_firewall else BAIXO,
                               f"{len(tcp)} programa{'s' if len(tcp) > 1 else ''} aceitando conexões da rede",
                               "Outros aparelhos do Wi-Fi alcançam:\n" + lista,
                               "sudo ss -tlnp   # mostra o programa de cada porta; feche o que não usar"))
    if udp:
        achados.append(_achado(BAIXO if sem_firewall else OK, f"{len(udp)} portas UDP abertas (provável descoberta de aparelhos)",
                               ", ".join(str(p["porta"]) for p in udp) + " — para ver o programa: sudo ss -ulnp"))
    esperados: dict[str, list] = {}
    for p in expostas:
        if p["processo"] in _ESPERADOS:
            esperados.setdefault(p["processo"], []).append(str(p["porta"]))
    if esperados:
        achados.append(_achado(OK, "serviços de rede comuns do desktop",
                               "\n".join(f"- {_ESPERADOS[k]} ({k}): portas {', '.join(dict.fromkeys(v))}" for k, v in esperados.items())))
    # atualizacoes
    seg, todas = atualizacoes(_rodar(["apt", "list", "--upgradable"], 60))
    if seg:
        nvidia = [p for p in todas if "nvidia" in p]
        aviso = ("\n\nAtenção: há pacotes da NVIDIA na lista; depois de atualizar, reinicie o PC (o CUDA só volta a "
                 "funcionar depois do reinício)." if nvidia else "")
        achados.append(_achado(MEDIO if len(seg) < 20 else ALTO,
                               f"{len(seg)} atualizaç{'ão' if len(seg) == 1 else 'ões'} de segurança pendente{'s' if len(seg) > 1 else ''}",
                               "Pacotes: " + ", ".join(seg[:15]) + (" …" if len(seg) > 15 else "") + aviso,
                               "sudo apt update && sudo apt upgrade   # NÃO use full-upgrade"))
    elif todas:
        achados.append(_achado(BAIXO, f"{len(todas)} atualizações comuns pendentes", "", "sudo apt update && sudo apt upgrade"))
    else:
        achados.append(_achado(OK, "sistema atualizado"))
    auto = _ler("/etc/apt/apt.conf.d/20auto-upgrades")
    if 'Unattended-Upgrade "1"' not in auto:
        achados.append(_achado(MEDIO, "as atualizações automáticas de segurança estão desligadas", "",
                               "sudo apt install unattended-upgrades\nsudo dpkg-reconfigure -plow unattended-upgrades"))
    if Path("/var/run/reboot-required").exists():
        achados.append(_achado(BAIXO, "o sistema pede reinício para terminar uma atualização",
                               _ler("/var/run/reboot-required.pkgs").strip()))
    # SSH
    if _rodar(["systemctl", "is-active", "ssh"]).strip() == "active":
        cfg = _ler("/etc/ssh/sshd_config") + "".join(_ler(str(f)) for f in Path("/etc/ssh/sshd_config.d").glob("*.conf"))
        if re.search(r"^\s*PasswordAuthentication\s+yes", cfg, re.M | re.I):
            achados.append(_achado(MEDIO, "o SSH aceita login por senha", "Prefira chave SSH.",
                                   "echo 'PasswordAuthentication no' | sudo tee /etc/ssh/sshd_config.d/99-jarvis.conf\n"
                                   "sudo systemctl restart ssh"))
        if re.search(r"^\s*PermitRootLogin\s+yes", cfg, re.M | re.I):
            achados.append(_achado(ALTO, "o SSH aceita login direto como root", "",
                                   "echo 'PermitRootLogin no' | sudo tee -a /etc/ssh/sshd_config.d/99-jarvis.conf\n"
                                   "sudo systemctl restart ssh"))
        falhas = len(re.findall(r"Failed password|Invalid user", _rodar(
            ["journalctl", "-u", "ssh", "--since", "-24h", "--no-pager", "-q", "-o", "cat"])))
        if falhas:
            achados.append(_achado(ALTO if falhas > 20 else MEDIO, f"{falhas} tentativas de login no SSH falharam nas últimas 24 horas",
                                   "Alguém está tentando entrar.", "sudo apt install fail2ban"))
    else:
        achados.append(_achado(OK, "nenhum acesso remoto por SSH ligado"))
    # quem tem sudo
    sudo = _rodar(["getent", "group", "sudo"]).strip().rsplit(":", 1)[-1]
    if sudo and len(sudo.split(",")) > 1:
        achados.append(_achado(BAIXO, f"{len(sudo.split(','))} usuários podem usar sudo", sudo))
    return achados, {"expostas": expostas}


# ── Rede de casa ──────────────────────────────────────────────────────────────

def _minha_rede() -> tuple[str, ipaddress.IPv4Network] | None:
    """(meu IP, rede /24) da interface que sai para a internet."""
    rota = _rodar(["ip", "-4", "route", "get", "1.1.1.1"])
    m = re.search(r"\bsrc ((?:\d+\.){3}\d+)", rota)
    if not m:
        return None
    meu = m.group(1)
    return meu, ipaddress.ip_network(f"{meu}/24", strict=False)


def _ping(ip: str) -> bool:
    try:
        return subprocess.run(["ping", "-c", "1", "-W", "1", ip], capture_output=True, timeout=3).returncode == 0
    except Exception:
        return False


def _nome(ip: str) -> str:
    try:
        return socket.gethostbyaddr(ip)[0].split(".")[0]
    except Exception:
        return ""


# ── Fabricante pelo MAC (OUI) ─────────────────────────────────────────────────
# Bases locais (sem rede). nmap-mac-prefixes e mais limpa; oui.txt da IEEE e o
# fallback. Atualiza com: sudo update-ieee-data  (baixa a tabela publica da
# IEEE; nao envia nada do dono).
_OUI_BASES = (str(Path(__file__).resolve().parent.parent / "data" / "oui.txt"),  # atual, no projeto
              "/usr/share/nmap/nmap-mac-prefixes",
              "/usr/share/ieee-data/oui.txt", "/var/lib/ieee-data/oui.txt")
_oui_cache: dict[str, str] | None = None


def _carregar_oui() -> dict[str, str]:
    global _oui_cache
    if _oui_cache is not None:
        return _oui_cache
    db: dict[str, str] = {}
    for caminho in _OUI_BASES:
        txt = _ler(caminho)
        if not txt:
            continue
        for linha in txt.splitlines():
            if linha.startswith("#") or "(base 16)" in linha:
                continue
            if "(hex)" in linha:                       # IEEE: "48-22-54   (hex)  Vendor"
                pref = linha[:8].replace("-", "").upper()
                nome = linha.split("(hex)", 1)[1].strip()
            else:                                       # nmap: "482254 Vendor"
                p, _, nome = linha.partition(" ")
                pref, nome = p.upper(), nome.strip()
            if len(pref) == 6 and pref.isalnum() and nome:
                db.setdefault(pref, nome)
    _oui_cache = db
    return db


def _fabricante(mac: str) -> str:
    """Nome do fabricante pelo MAC, ou '' / 'MAC aleatório' / 'desconhecido'."""
    if not mac or ":" not in mac:
        return ""
    try:
        primeiro = int(mac[:2], 16)
    except ValueError:
        return ""
    if primeiro & 0x02:                   # bit administrado localmente = MAC trocado por privacidade
        return "MAC aleatório (privacidade)"
    return _carregar_oui().get(mac.replace(":", "").upper()[:6], "fabricante desconhecido")


def _conhecidos_arquivo() -> Path:
    return pasta_relatorios().parent / "rede_conhecidos.json"


def _descobrir(net: ipaddress.IPv4Network) -> None:
    """Força contato com todos os IPs para popular a tabela ARP.

    nmap -sn (varredura de descoberta) pega quem bloqueia ping — todo aparelho
    responde ao ARP na camada 2. Sem nmap, cai no ping (menos preciso).
    """
    if shutil.which("nmap"):
        _rodar(["nmap", "-sn", "-n", "--host-timeout", "3s", str(net)], segundos=40)
    else:
        ips = [str(h) for h in net.hosts()]
        with ThreadPoolExecutor(64) as ex:
            list(ex.map(_ping, ips))


def _arp_vizinhos(net: ipaddress.IPv4Network) -> dict[str, str]:
    """IP -> MAC da tabela de vizinhos (ip neigh), ignorando entradas sem MAC."""
    vizinhos: dict[str, str] = {}
    for linha in _rodar(["ip", "neigh", "show"]).splitlines():
        m = re.match(r"((?:\d+\.){3}\d+) .*lladdr ([0-9a-f:]{17}) (\w+)", linha)
        if m and m.group(3) not in ("FAILED", "INCOMPLETE") and ipaddress.ip_address(m.group(1)) in net:
            vizinhos[m.group(1)] = m.group(2)
    return vizinhos


def _tipo_aparelho(fabricante: str, nome: str, roteador: bool, este_pc: bool) -> str:
    """Palpite do que é o aparelho, para o dono saber quem é quem."""
    if este_pc:
        return "este PC"
    if roteador:
        return "roteador"
    f = (fabricante or "").lower()
    if "aleat" in f:
        return "celular/tablet (MAC privado)"
    if any(x in f for x in ("altobeam", "icomm", "espressif", "tuya", "sonoff", "shenzhen")):
        return "IoT (tomada/lâmpada/câmera)"
    if any(x in f for x in ("apple",)):
        return "Apple (iPhone/Mac)"
    if any(x in f for x in ("samsung", "xiaomi", "motorola", "oneplus", "huawei")):
        return "celular/TV"
    if any(x in f for x in ("intel", "realtek", "dell", "lenovo", "asus", "hp ")):
        return "computador"
    return "desconhecido"


def aparelhos_da_rede() -> tuple[list[dict], dict]:
    rede = _minha_rede()
    if not rede:
        return [], {"erro": "sem rede"}
    meu, net = rede
    _descobrir(net)                      # nmap/ping para popular o ARP
    vizinhos = _arp_vizinhos(net)
    todos = sorted(set(vizinhos) | {meu}, key=lambda x: int(x.rsplit(".", 1)[1]))
    with ThreadPoolExecutor(32) as ex:
        nomes = dict(zip(todos, ex.map(_nome, todos)))
    gateway = m.group(1) if (m := re.search(r"default via ((?:\d+\.){3}\d+)", _rodar(["ip", "-4", "route"]))) else ""
    try:
        conhecidos = json.loads(_conhecidos_arquivo().read_text())
    except Exception:
        conhecidos = {}
    primeira = not conhecidos
    aparelhos = []
    for ip in todos:
        este_pc, roteador = ip == meu, ip == gateway
        mac = vizinhos.get(ip, "este PC" if este_pc else "")
        fabricante = "" if este_pc else _fabricante(vizinhos.get(ip, ""))
        chave = mac if ":" in mac else ip
        novo = not primeira and chave not in conhecidos
        aparelhos.append({"ip": ip, "mac": mac,
                          "nome": nomes.get(ip) or ("roteador" if roteador else ""),
                          "fabricante": fabricante,
                          "tipo": _tipo_aparelho(fabricante, nomes.get(ip, ""), roteador, este_pc),
                          "novo": novo, "este_pc": este_pc, "roteador": roteador})
        conhecidos.setdefault(chave, {"ip": ip, "nome": nomes.get(ip, ""), "visto": time.strftime("%Y-%m-%d")})
    _conhecidos_arquivo().write_text(json.dumps(conhecidos, ensure_ascii=False, indent=1))
    return aparelhos, {"rede": str(net), "primeira_vez": primeira, "total": len(aparelhos)}


# ── Portas ────────────────────────────────────────────────────────────────────

PORTAS_COMUNS = [20, 21, 22, 23, 25, 53, 80, 81, 110, 111, 135, 139, 143, 161, 389, 443, 445, 465, 515, 548, 554, 587,
                 631, 993, 995, 1080, 1433, 1521, 1723, 1883, 1900, 2049, 2375, 3000, 3306, 3389, 5000, 5353, 5432, 5900,
                 6379, 7000, 8000, 8008, 8009, 8010, 8080, 8081, 8443, 8888, 9000, 9090, 9100, 9200, 11434, 27017, 32400,
                 49152, 62078]


def permitido(ip: str) -> bool:
    """So enderecos do dono: este PC, rede privada de casa, Tailscale."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_loopback or a.is_private or a in ipaddress.ip_network("100.64.0.0/10")


def _aberta(ip: str, porta: int) -> bool:
    try:
        with socket.create_connection((ip, porta), timeout=0.6):
            return True
    except OSError:
        return False


def varrer_portas(alvo: str) -> tuple[list[dict], dict]:
    if alvo == "roteador":
        m = re.search(r"default via ((?:\d+\.){3}\d+)", _rodar(["ip", "-4", "route"]))
        alvo = m.group(1) if m else ""
    try:
        ip = socket.gethostbyname(alvo or "localhost")
    except OSError:
        return [], {"erro": f"não encontrei o endereço {alvo}"}
    if not permitido(ip):
        return [], {"erro": "fora", "ip": ip}
    with ThreadPoolExecutor(64) as ex:
        abertas = [p for p, ok in zip(PORTAS_COMUNS, ex.map(lambda p: _aberta(ip, p), PORTAS_COMUNS)) if ok]

    def servico(p):
        try:
            return socket.getservbyport(p)
        except OSError:
            return {11434: "ollama", 8000: "jarvis/http", 8010: "criacoes da jarvis", 62078: "iphone-sync",
                    8008: "chromecast", 8009: "chromecast", 32400: "plex"}.get(p, "?")
    return [{"porta": p, "servico": servico(p)} for p in abertas], {"ip": ip, "alvo": alvo}


_ARRISCADAS = {21: "FTP (senha sem criptografia)", 23: "Telnet (senha sem criptografia)", 445: "compartilhamento Windows (SMB)",
               3389: "área de trabalho remota (RDP)", 5900: "VNC", 2375: "Docker sem senha", 6379: "Redis",
               27017: "MongoDB", 9200: "Elasticsearch", 1433: "SQL Server", 3306: "MySQL", 5432: "PostgreSQL"}


# ── Site ──────────────────────────────────────────────────────────────────────

_CABECALHOS = {"strict-transport-security": "HSTS (força HTTPS)", "content-security-policy": "CSP (contra injeção de script)",
               "x-content-type-options": "X-Content-Type-Options", "x-frame-options": "X-Frame-Options (contra clickjacking)",
               "referrer-policy": "Referrer-Policy"}


def verificar_site(alvo: str) -> list[dict]:
    import httpx
    host = re.sub(r"^https?://", "", alvo).split("/")[0]
    achados = []
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=8) as s, ctx.wrap_socket(s, server_hostname=host) as t:
            cert, versao = t.getpeercert(), t.version()
        vence = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z")
        dias = (vence - datetime.utcnow()).days
        emissor = dict(x[0] for x in cert.get("issuer", ())).get("organizationName", "?")
        achados.append(_achado(ALTO if dias < 7 else MEDIO if dias < 21 else OK,
                               f"certificado HTTPS válido, vence em {dias} dias" if dias >= 0 else "certificado HTTPS VENCIDO",
                               f"Emitido por {emissor}; protocolo {versao}."))
        if versao in ("TLSv1", "TLSv1.1"):
            achados.append(_achado(ALTO, f"usa {versao}, um protocolo antigo e inseguro"))
    except ssl.SSLCertVerificationError as e:
        achados.append(_achado(ALTO, "o certificado HTTPS é inválido", str(e)[:200]))
    except OSError as e:
        achados.append(_achado(ALTO, "o site não responde por HTTPS", str(e)[:200]))
    try:
        r = httpx.get(f"http://{host}/", follow_redirects=False, timeout=10)
        if not (300 <= r.status_code < 400 and str(r.headers.get("location", "")).startswith("https://")):
            achados.append(_achado(MEDIO, "o endereço http não redireciona para https"))
    except Exception:
        pass
    try:
        r = httpx.get(f"https://{host}/", follow_redirects=True, timeout=10)
        faltam = [nome for k, nome in _CABECALHOS.items() if k not in r.headers]
        if faltam:
            achados.append(_achado(BAIXO if len(faltam) < 3 else MEDIO,
                                   f"faltam {len(faltam)} cabeçalhos de segurança", ", ".join(faltam)))
        else:
            achados.append(_achado(OK, "cabeçalhos de segurança presentes"))
        servidor = r.headers.get("server", "") + " " + r.headers.get("x-powered-by", "")
        if re.search(r"\d+\.\d+", servidor):
            achados.append(_achado(BAIXO, "o servidor mostra a versão do software", servidor.strip()))
    except Exception as e:
        achados.append(_achado(MEDIO, "não consegui abrir a página por HTTPS", str(e)[:200]))
    return achados


# ── Saude do sistema ──────────────────────────────────────────────────────────

def saude() -> list[dict]:
    achados = []
    for escopo, cmd in (("sistema", ["systemctl", "--failed", "--no-legend", "--plain"]),
                        ("usuário", ["systemctl", "--user", "--failed", "--no-legend", "--plain"])):
        falhas = [l.split()[0] for l in _rodar(cmd).splitlines() if l.strip()]
        if falhas:
            achados.append(_achado(MEDIO, f"{len(falhas)} serviço{'s' if len(falhas) > 1 else ''} com falha ({escopo})",
                                   ", ".join(falhas),
                                   f"systemctl {'--user ' if escopo == 'usuário' else ''}status {falhas[0]}"))
    for nome, caminho in (("sistema", "/"), ("pasta pessoal", str(Path.home()))):
        u = shutil.disk_usage(caminho)
        uso = u.used / u.total
        livre = u.free / 1e9
        if uso > 0.9:
            achados.append(_achado(ALTO, f"disco do {nome} quase cheio: {livre:.0f} GB livres", "",
                                   "du -h --max-depth=1 ~ | sort -h | tail   # o que mais ocupa"))
        elif uso > 0.8:
            achados.append(_achado(MEDIO, f"disco do {nome} {uso:.0%} cheio ({livre:.0f} GB livres)"))
    mem = {k: int(v.split()[0]) for k, v in (l.split(":", 1) for l in _ler("/proc/meminfo").splitlines() if ":" in l)}
    if mem.get("MemTotal"):
        usada = 1 - mem.get("MemAvailable", 0) / mem["MemTotal"]
        if usada > 0.9:
            achados.append(_achado(MEDIO, f"memória {usada:.0%} usada"))
    temps = []
    for z in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            temps.append(int(z.read_text()) / 1000)
        except (OSError, ValueError):
            pass
    if temps and max(temps) > 90:
        achados.append(_achado(MEDIO, f"temperatura alta: {max(temps):.0f} °C"))
    erros = _rodar(["journalctl", "-p", "err", "--since", "-1h", "--no-pager", "-q", "-o", "cat"])
    n = len([l for l in erros.splitlines() if l.strip()])
    if n > 20:
        achados.append(_achado(BAIXO, f"{n} mensagens de erro no log na última hora", "\n".join(erros.splitlines()[-8:]),
                               "journalctl -p err --since -1h"))
    if not [a for a in achados if a["nivel"] != OK]:
        uptime = float(_ler("/proc/uptime").split()[0] or 0) / 3600 if _ler("/proc/uptime") else 0
        achados.append(_achado(OK, f"sistema saudável, ligado há {uptime:.0f} horas"))
    return achados


# ── Executar ──────────────────────────────────────────────────────────────────

def executar(i: dict) -> str:
    it = i["intent"]
    try:
        if it == "ti_auditoria":
            achados, _ = auditoria()
            card = _montar_relatorio("Auditoria de segurança do PC", achados)
            _relatorio("auditoria", "Auditoria de segurança do PC", achados)
            return _resp(_falar("Verifiquei a segurança do PC", achados), card)
        if it == "ti_saude":
            achados = saude()
            graves = [a for a in achados if a["nivel"] != OK]
            card = _montar_relatorio("Saúde do sistema", achados)
            if graves:
                _relatorio("saude", "Saúde do sistema", achados)
            return _resp(_falar("Verifiquei o sistema", achados), card)
        if it == "ti_specs":
            from services.hardware import especificacoes, resumo_falado
            specs = especificacoes()
            achados = []
            for d in specs.get("discos", []):
                t = f", {d['temperatura_c']:.0f}°C" if d.get("temperatura_c") else ""
                achados.append(_achado(OK, f"Disco {d['tipo']} {d['modelo']}", f"{d['tamanho_gb']:.0f} GB, {d['conexao']}{t}"))
            c = specs.get("cpu", {})
            if c.get("modelo"):
                achados.append(_achado(OK, f"Processador {c['modelo']}", f"{c.get('nucleos','?')} núcleos, {c.get('threads','?')} threads"))
            for g in specs.get("gpu", []):
                vram = f"{g['vram_total_mb']/1024:.0f} GB VRAM" if g.get("vram_total_mb") else ""
                achados.append(_achado(OK, f"Vídeo {g['nome']}", vram))
            m = specs.get("memoria", {})
            if m.get("total_gb"):
                achados.append(_achado(OK, f"Memória {m['total_gb']:.0f} GB", f"{m.get('percent','?')}% em uso"))
            card = _montar_relatorio("Especificações do PC", achados)
            _relatorio("specs", "Especificações do PC", achados)
            return _resp(resumo_falado(specs) + " Os detalhes estão no card na tela, senhor.", card)
        if it == "ti_rede":
            aparelhos, info = aparelhos_da_rede()
            if not aparelhos:
                return "Não encontrei a rede de casa, senhor. O PC está conectado ao Wi-Fi?"
            novos = [a for a in aparelhos if a["novo"]]
            def _quem(a: dict) -> str:
                base = a["nome"] or a.get("fabricante") or "(não identificado)"
                tipo = a.get("tipo", "")
                return f"{base}  [{tipo}]" if tipo and tipo not in ("este PC", "roteador") else base
            linhas = [f"- {a['ip']}  {a['mac'] or '?':17}  {_quem(a)}"
                      + ("  ← este PC" if a["este_pc"] else "") + ("  ← roteador" if a["roteador"] else "")
                      + ("  ← NOVO" if a["novo"] else "") for a in aparelhos]
            achados = [_achado(MEDIO if novos else OK, f"{len(aparelhos)} aparelhos na rede {info['rede']}", "\n".join(linhas))]
            card = _montar_relatorio("Aparelhos na rede de casa", achados)
            _relatorio("rede", "Aparelhos na rede de casa", achados)
            texto = f"Há {len(aparelhos)} aparelhos na rede de casa, senhor, contando este PC e o roteador."
            if info.get("primeira_vez"):
                texto += " Guardei a lista; da próxima vez aviso se aparecer algum novo."
            elif novos:
                texto += (f" Atenção: {len(novos)} aparelho{'s' if len(novos) > 1 else ''} novo{'s' if len(novos) > 1 else ''} "
                          "desde a última verificação. Estão marcados na tela.")
            else:
                texto += " Nenhum aparelho novo desde a última verificação."
            texto += " A lista completa está no card na tela, senhor."
            return _resp(texto, card)
        if it == "ti_portas":
            abertas, info = varrer_portas(i.get("alvo") or "localhost")
            if info.get("erro") == "fora":
                return ("Esse endereço não é seu, senhor: varredura de portas eu só faço no PC, na rede de casa e no "
                        "Tailscale. De um site eu posso verificar o certificado e a segurança; é só pedir.")
            if info.get("erro"):
                return info["erro"].capitalize() + ", senhor."
            quem = "neste PC" if info["ip"].startswith("127.") else f"em {info['alvo']}"
            if not abertas:
                return f"Nenhuma das portas comuns está aberta {quem}, senhor."
            arriscadas = [p for p in abertas if p["porta"] in _ARRISCADAS]
            nomes = ", ".join(f"{p['porta']} {p['servico']}" for p in abertas[:8])
            texto = f"{len(abertas)} porta{'s' if len(abertas) > 1 else ''} aberta{'s' if len(abertas) > 1 else ''} {quem}: {nomes}."
            if arriscadas:
                texto += " Atenção: " + "; ".join(f"{p['porta']} é {_ARRISCADAS[p['porta']]}" for p in arriscadas[:3]) + "."
            return texto
        if it == "ti_site":
            achados = verificar_site(i["alvo"])
            card = _montar_relatorio(f"Segurança do site {i['alvo']}", achados)
            _relatorio("site", f"Segurança do site {i['alvo']}", achados)
            return _resp(_falar(f"Verifiquei o site {i['alvo']}", achados), card)
    except Exception as e:
        log.exception("[TI] %s falhou", it)
        return f"Tive um problema na verificação, senhor: {str(e)[:80]}."
    return "Não entendi o que verificar, senhor."
