"""Ler uma pagina publica sem virar porta para a rede de casa.

internet.ler_pagina confere o endereco e depois o httpx resolve o nome DE NOVO e
segue redirecionamentos sozinho. Aqui o pedido vem de um link qualquer e se repete
por dias, entao: o nome e resolvido uma vez, todos os IPs sao conferidos, a conexao
vai para o IP conferido (DNS que muda no meio nao engana) e cada redirecionamento
passa por tudo outra vez.

A Sexta-Feira se identifica e respeita o robots.txt. Captcha, login e bloqueio nunca sao
contornados: viram Falha com `definitiva=True`.
"""
from __future__ import annotations

import html as _html
import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.robotparser
import zlib
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

from services import internet

AGENTE = "Mozilla/5.0 (compatible; SextaFeiraAssistente/1.0; uso pessoal)"
MAX_BYTES = internet.MAX_BYTES
TEMPO_S = 6.0                 # sem receber nada
TOTAL_S = 15.0                # a leitura inteira, com redirecionamentos
MAX_SALTOS = 5
PORTAS = {80, 443, 8080, 8443}
ROBOTS_TTL_S = 24 * 3600

_robots: dict[str, tuple[float, urllib.robotparser.RobotFileParser]] = {}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_IPV4_VELHO = ipaddress.ip_network("::/96")
_NOME_INTERNO = re.compile(r"(?:^|\.)(?:localhost|local|localdomain|internal|intranet|lan|home|corp|arpa|ts\.net)$")


class Falha(Exception):
    """Nao deu para ler. `definitiva`: o site nao permite; insistir seria burlar."""

    def __init__(self, motivo: str, *, definitiva: bool = False, sumiu: bool = False, espera: float = 0):
        super().__init__(motivo)
        self.definitiva, self.sumiu, self.espera = definitiva, sumiu, espera


class Interno(Falha):
    def __init__(self):
        super().__init__("esse endereço não é público (é da rede de casa ou deste PC)", definitiva=True)


@dataclass
class Pagina:
    url: str                  # onde terminou, depois dos redirecionamentos
    html: str
    titulo: str = ""
    texto: str = ""


# ── Endereco publico ─────────────────────────────────────────────────────────

def ip_publico(texto: str) -> bool:
    try:
        ip = ipaddress.ip_address(texto.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6:                          # IPv4 escondido dentro de um IPv6
        dentro = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if dentro is None and (ip in _NAT64 or ip in _IPV4_VELHO):
            dentro = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
        if dentro is not None:
            return ip_publico(str(dentro))
    # is_global tambem recusa 100.64.0.0/10, a faixa do Tailscale
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def resolver(host: str, porta: int) -> list[str]:
    return list(dict.fromkeys(i[4][0] for i in socket.getaddrinfo(host, porta, type=socket.SOCK_STREAM)))


def _separar(url: str) -> tuple[urllib.parse.SplitResult, str, int]:
    """(partes, host, porta), so se o endereco pode ser de um site publico."""
    try:
        p = urllib.parse.urlsplit(url)
        host = p.hostname or ""
        if ":" not in host:                      # IPv6 nao passa pelo idna
            host = host.rstrip(".").encode("idna").decode("ascii").lower()
        porta = p.port or (443 if p.scheme == "https" else 80)
    except (ValueError, UnicodeError):
        raise Falha("esse link não é válido", definitiva=True) from None
    if p.scheme not in ("http", "https") or not host or re.search(r"[\s\\\x00-\x1f]", url):
        raise Falha("só abro links http ou https", definitiva=True)
    if p.username is not None or p.password is not None:
        raise Falha("esse link leva usuário ou senha; não abro assim", definitiva=True)
    if _NOME_INTERNO.search(host) or ("." not in host and ":" not in host) or porta not in PORTAS:
        raise Interno()
    return p, host, porta


def ips_de(url: str) -> list[str]:
    """Os IPs do site; um so que seja interno ja recusa todos."""
    _, host, porta = _separar(url)
    try:
        ips = resolver(host, porta)
    except (OSError, UnicodeError):
        raise Falha("não achei esse site (sem internet ou endereço errado)") from None
    if not ips or not all(ip_publico(i) for i in ips):
        raise Interno()
    return ips


def publico(url: str) -> bool:
    try:
        return bool(ips_de(url))
    except Falha:
        return False


# ── Uma requisicao, no IP conferido ──────────────────────────────────────────

def _conectar(ips: list[str], host: str, porta: int, tls: bool, prazo: float) -> socket.socket:
    erro: Exception = OSError("sem endereço")
    for ip in ips[:3]:
        resta = prazo - time.monotonic()
        if resta <= 0:
            break
        try:
            s = socket.create_connection((ip, porta), timeout=min(TEMPO_S, resta))
        except OSError as e:
            erro = e
            continue
        if not tls:
            return s
        try:                                     # certificado conferido pelo NOME, nao pelo IP
            return ssl.create_default_context().wrap_socket(s, server_hostname=host)
        except OSError as e:
            s.close()
            erro = e
    raise erro


def _cortar(s: socket.socket) -> None:
    try:
        s.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _pedir(url: str, prazo: float) -> tuple[int, dict[str, str], bytes]:
    p, host, porta = _separar(url)
    ips = ips_de(url)
    s = _conectar(ips, host, porta, p.scheme == "https", prazo)
    # o timeout do socket vale por pedaco; quem manda um byte por segundo cai aqui
    relogio = threading.Timer(max(0.1, prazo - time.monotonic()), _cortar, (s,))
    relogio.daemon = True
    relogio.start()
    try:
        c = http.client.HTTPConnection(host, porta, timeout=TEMPO_S)
        c.sock = s
        s.settimeout(TEMPO_S)
        caminho = urllib.parse.quote(p.path or "/", safe="/%:@!$&'()*+,;=~-._")
        if p.query:
            caminho += "?" + urllib.parse.quote(p.query, safe="/%:@!$&'()*+,;=~-._?")
        c.request("GET", caminho, headers={"Host": host if porta in (80, 443) else f"{host}:{porta}",
                                           "User-Agent": AGENTE, "Accept": "text/html,text/plain;q=0.8",
                                           "Accept-Language": "pt-BR,pt;q=0.9", "Accept-Encoding": "identity",
                                           "Connection": "close"})
        r = c.getresponse()
        cab = {k.lower(): v for k, v in r.getheaders()}
        corpo = bytearray()
        while len(corpo) < MAX_BYTES and (pedaco := r.read1(65536)):
            corpo.extend(pedaco)
        if time.monotonic() >= prazo:            # cortada no meio parece pagina inteira
            raise TimeoutError
        return r.status, cab, _aberto(bytes(corpo[:MAX_BYTES]), cab.get("content-encoding", ""))
    finally:
        relogio.cancel()
        s.close()


def _aberto(corpo: bytes, codificacao: str) -> bytes:
    """Ha site que comprime mesmo sem pedir. Limitado: 1 KB pode virar 1 GB."""
    if codificacao.strip().lower() not in ("gzip", "deflate"):
        return corpo
    try:
        return zlib.decompressobj(47).decompress(corpo, MAX_BYTES)
    except zlib.error:
        return b""


def _seguir(url: str, prazo: float) -> tuple[str, int, dict[str, str], bytes]:
    for _ in range(MAX_SALTOS + 1):
        try:
            status, cab, corpo = _pedir(url, prazo)
        except Falha:
            raise
        except ssl.SSLError:
            raise Falha("o certificado de segurança do site não confere") from None
        except (OSError, http.client.HTTPException, ValueError, AttributeError):
            raise Falha("o site não respondeu a tempo") from None
        if status not in (301, 302, 303, 307, 308) or not cab.get("location"):
            return url, status, cab, corpo
        url = urllib.parse.urljoin(url, cab["location"]).split("#")[0]
    raise Falha("o site fica redirecionando sem parar")


# ── O que o site permite ─────────────────────────────────────────────────────

def _permite(url: str, prazo: float) -> bool:
    p = urllib.parse.urlsplit(url)
    raiz = f"{p.scheme}://{p.netloc}"
    guardado = _robots.get(raiz)
    if not guardado or time.time() - guardado[0] > ROBOTS_TTL_S:
        regras = urllib.robotparser.RobotFileParser()
        _, status, _, corpo = _seguir(raiz + "/robots.txt", prazo)
        if status == 429 or status >= 500:
            raise Falha("o site está fora do ar ou sobrecarregado")
        regras.parse(corpo.decode("utf-8", "replace").splitlines() if status == 200 else [])
        if len(_robots) > 200:
            _robots.clear()
        guardado = _robots[raiz] = (time.time(), regras)
    return guardado[1].can_fetch("SextaFeiraAssistente", url)


_CAPTCHA = re.compile(r"captcha|verify (?:that )?you are (?:a )?human|are you a robot|n[aã]o sou um rob[oôó]|just a moment|"
                      r"checking your browser|attention required|unusual traffic|tr[aá]fego incomum|pardon our interruption", re.I)
_LOGIN = re.compile(r"/(?:login|log-in|signin|sign-in|sign_in|entrar|acessar|authwall|auth|sso|account/login)(?:[/?.]|$)", re.I)


def _espera(cab: dict[str, str]) -> float:
    v = cab.get("retry-after", "").strip()
    if v.isdigit():
        return float(min(int(v), 7 * 86400))
    try:
        return max(0.0, parsedate_to_datetime(v).timestamp() - time.time())
    except (TypeError, ValueError):
        return 0.0


def _conferir(pedida: str, url: str, status: int, cab: dict[str, str], html: str, visivel: str) -> None:
    # pagina normal com um captcha no rodape ou num script nao e bloqueio
    onde = html[:200_000] if status in (403, 429, 503) else visivel if len(visivel) < 1500 else ""
    if _CAPTCHA.search(onde) or cab.get("cf-mitigated"):
        raise Falha("o site pede captcha ou bloqueia robôs, e isso eu não contorno", definitiva=True)
    if status == 401 or (_LOGIN.search(url) and not _LOGIN.search(pedida)):
        raise Falha("a página só abre com login, e isso eu não faço", definitiva=True)
    if status in (403, 451):
        raise Falha("o site não permite que eu leia essa página", definitiva=True)
    if status in (404, 410):
        raise Falha("essa página não existe mais", sumiu=True)
    if status == 429:
        raise Falha("o site pediu para eu esperar antes de ler de novo", espera=_espera(cab))
    if status >= 400:
        raise Falha(f"o site respondeu com erro {status}", espera=_espera(cab))


def visivel(html: str) -> str:
    """Texto da pagina. Sem trafilatura: ele joga fora o preco como se fosse enfeite."""
    html = re.sub(r"(?s)<!--.*?-->", " ", html)
    t = _html.unescape(internet._strip_html(html)).replace("\xa0", " ").replace("\u202f", " ")
    return "\n".join(x for x in (re.sub(r"\s+", " ", li).strip() for li in t.split("\n")) if x)


def _codificacao(cab: dict[str, str], corpo: bytes) -> str:
    m = re.search(r"charset=[\"']?([\w-]+)", cab.get("content-type", ""), re.I) or \
        re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", corpo[:4096], re.I)
    nome = m.group(1) if m else "utf-8"
    nome = nome.decode("ascii", "replace") if isinstance(nome, bytes) else nome
    try:
        "".encode(nome)
        return nome
    except LookupError:
        return "utf-8"


def ler(url: str) -> Pagina:
    """A pagina, ou Falha com o motivo em portugues."""
    prazo = time.monotonic() + TOTAL_S
    url = url.split("#")[0]
    ips_de(url)                                  # recusa endereco interno antes de qualquer pedido
    if not _permite(url, prazo):
        raise Falha("o site pede, no robots.txt, que robôs não leiam essa página", definitiva=True)
    final, status, cab, corpo = _seguir(url, prazo)
    if final != url and not _permite(final, prazo):
        raise Falha("o site pede, no robots.txt, que robôs não leiam essa página", definitiva=True)
    tipo = cab.get("content-type", "text/html").lower()
    html = corpo.decode(_codificacao(cab, corpo), "replace")
    texto = visivel(html)
    _conferir(url, final, status, cab, html, texto)
    if "html" not in tipo and "text/plain" not in tipo:
        raise Falha("esse link não é uma página de texto (é arquivo ou imagem)", definitiva=True)
    t = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    return Pagina(final, html, visivel(t.group(1))[:200] if t else "", texto)
