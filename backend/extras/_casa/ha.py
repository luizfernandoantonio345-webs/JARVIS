"""Conversa com o Home Assistant pela API REST. So este arquivo toca na rede.

O token vai apenas ao endereco do .env: sem redirecionamento, sem proxy e sem
.netrc (que trocaria o cabecalho). Erro nunca carrega o texto da excecao, que em
alguns casos traz o cabecalho inteiro.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import threading
import time
from urllib.parse import urlsplit

import requests

import extras

log = logging.getLogger("jarvis.casa")

TEMPO = (2, 6)
COMODOS_S = 600
_LOCAL = re.compile(r"\.(?:local|lan|home|internal|localdomain|home\.arpa|ts\.net)$")
_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")

FALTA = ("Ainda não controlo a casa, senhor: falta ligar o Home Assistant, colocando o endereço em JARVIS_CASA_URL e um "
         "token de acesso de longa duração (no perfil dele, em Segurança) em JARVIS_CASA_TOKEN, no .env.")


class ErroCasa(Exception):
    """A mensagem ja e a frase para o Senhor."""


def configurada() -> bool:
    return bool(os.getenv("JARVIS_CASA_URL", "").strip() and os.getenv("JARVIS_CASA_TOKEN", "").strip())


def _na_rede_de_casa(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local or (ip.version == 4 and ip in _TAILSCALE)
    except ValueError:
        return "." not in host or bool(_LOCAL.search(host))


def endereco() -> str:
    bruto = os.getenv("JARVIS_CASA_URL", "").strip()
    try:
        u = urlsplit(bruto)
        host, porta = (u.hostname or "").lower(), u.port
    except ValueError:
        u, host, porta = None, "", None
    if u is None or u.scheme not in ("http", "https") or not host or u.username or u.password or u.query or u.fragment \
            or re.search(r"[\s\\]", bruto):
        raise ErroCasa("O endereço em JARVIS_CASA_URL não é válido, senhor. Use algo como http://homeassistant.local:8123.")
    if u.scheme == "http" and not _na_rede_de_casa(host):
        raise ErroCasa("O endereço em JARVIS_CASA_URL é da internet e sem criptografia, senhor. Use https ou o endereço da rede de casa.")
    caminho = re.sub(r"/(?:api/?)?$", "", u.path)
    return f"{u.scheme}://{f'[{host}]' if ':' in host else host}{f':{porta}' if porta else ''}{caminho}"


def _token() -> str:
    t = os.getenv("JARVIS_CASA_TOKEN", "").strip()
    if not re.fullmatch(r"[\w.\-~+/=]{8,}", t, re.ASCII):
        raise ErroCasa("O token em JARVIS_CASA_TOKEN não parece válido, senhor. Copie de novo do perfil do Home Assistant.")
    return t


def _pedir(metodo: str, caminho: str, corpo: dict | None = None) -> requests.Response:
    url, cab = f"{endereco()}/api/{caminho}", {"Authorization": f"Bearer {_token()}"}
    with requests.Session() as s:
        s.trust_env = False
        try:
            r = s.request(metodo, url, json=corpo, headers=cab, timeout=TEMPO, allow_redirects=False)
        except requests.exceptions.SSLError:
            raise ErroCasa("O certificado do Home Assistant não é confiável, senhor. Não mandei nada.") from None
        except requests.exceptions.ReadTimeout:
            raise Demorou("O Home Assistant demorou demais para responder, senhor.") from None
        except requests.RequestException as e:
            log.warning("[CASA] sem resposta: %s", type(e).__name__)
            raise ErroCasa("Não consegui falar com o Home Assistant, senhor. Ele está ligado e na mesma rede?") from None
    if 300 <= r.status_code < 400:
        raise ErroCasa("O Home Assistant tentou me mandar para outro endereço, senhor, e eu não levo o token para lá. Confira JARVIS_CASA_URL.")
    if r.status_code in (401, 403):
        raise ErroCasa("O Home Assistant recusou o token, senhor. Crie outro no perfil dele e troque JARVIS_CASA_TOKEN.")
    if r.status_code >= 400:
        log.warning("[CASA] %s respondeu %s", caminho.split("/")[0], r.status_code)
        raise ErroCasa(f"O Home Assistant não aceitou o pedido, senhor (erro {r.status_code}).")
    return r


class Demorou(ErroCasa):
    """Pode ter sido feito: quem decide e o estado lido depois."""


def estados() -> list[dict]:
    try:
        dados = _pedir("GET", "states").json()
    except ValueError:
        dados = None
    if not isinstance(dados, list):
        raise ErroCasa("O endereço em JARVIS_CASA_URL respondeu, senhor, mas não parece ser o Home Assistant.")
    return [d for d in dados if isinstance(d, dict) and isinstance(d.get("entity_id"), str) and "." in d["entity_id"]]


def servico(dominio: str, nome: str, ids: list[str], dados: dict | None = None) -> None:
    try:
        _pedir("POST", f"services/{dominio}/{nome}", {**(dados or {}), "entity_id": ids})
    except Demorou:
        pass


# ── Comodos ──────────────────────────────────────────────────────────────────
# A lista de estados nao diz o comodo; o modelo de texto do HA diz (exige usuario
# administrador). Sem isso valem os nomes dos aparelhos.

_MODELO = ("{% set ns = namespace(m=[]) %}{% for s in states %}{% set a = area_name(s.entity_id) %}"
           "{% if a %}{% set ns.m = ns.m + [[s.entity_id, a]] %}{% endif %}{% endfor %}{{ ns.m | to_json }}")
_comodos: tuple[float, str, dict[str, str]] = (0.0, "", {})
_trava = threading.Lock()


def comodos() -> dict[str, str]:
    global _comodos
    base = endereco()
    with _trava:
        if _comodos[1] == base and time.time() - _comodos[0] < COMODOS_S:
            return _comodos[2]
    try:
        achados = {str(i): str(a) for i, a in json.loads(_pedir("POST", "template", {"template": _MODELO}).text)}
    except (ErroCasa, ValueError, TypeError):
        achados = _comodos[2] if _comodos[1] == base else {}
    with _trava:
        _comodos = (time.time(), base, achados)
    return achados


# ── Nomes guardados, para entender a frase sem rede ──────────────────────────

_nomes: list[list[str]] | None = None            # [entity_id, nome, comodo]


def _arquivo():
    return extras.pasta_dados() / "casa.json"


def guardar_nomes(lista: list[list[str]]) -> None:
    global _nomes
    if lista == _nomes:
        return
    _nomes = lista
    try:
        _arquivo().write_text(json.dumps(lista, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        log.warning("[CASA] nao guardei os nomes: %s", type(e).__name__)


def nomes() -> list[list[str]]:
    global _nomes
    if _nomes is None:
        try:
            lido = json.loads(_arquivo().read_text(encoding="utf-8"))
            _nomes = [[str(c) for c in x] for x in lido if isinstance(x, list) and len(x) == 3]
        except (OSError, ValueError, TypeError):
            _nomes = []
    return _nomes
