"""Quem pode comandar o JARVIS pelo navegador.

Navegadores NAO aplicam CORS a WebSocket nem a POST "simples" (formulario,
multipart, sem corpo). Sem esta checagem, qualquer site aberto no Chrome do
dono podia conectar em ws://127.0.0.1:8000/ws/jarvis e pedir ao agente (que tem
terminal, arquivos e desktop) para agir — e aprovar a propria confirmacao —
ou enviar um audio para /voice/command.

Regra (fail-closed):
  - mesma origem (Origin == http(s)://<Host do pedido>)  -> permitido
  - origem listada em JARVIS_CORS_ORIGINS                -> permitido
  - "*" NAO libera: nenhum site arbitrario comanda o agente
  - sem Origin (curl, scripts, testes): so do proprio PC (loopback)
  - "null" (iframe sandbox, file://) e qualquer outra    -> recusado
"""
from __future__ import annotations

from urllib.parse import urlsplit

_LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}


def _origens_configuradas() -> set[str]:
    try:
        from config import get_config
        raw = get_config().cors_origins
    except Exception:
        raw = "http://localhost:8000,http://127.0.0.1:8000"
    return {o.strip().rstrip("/") for o in raw.split(",") if o.strip() and o.strip() != "*"}


def origem_permitida(origin: str | None, host: str | None, client_ip: str | None) -> bool:
    if not origin:
        return (client_ip or "") in _LOOPBACK
    origin = origin.strip().rstrip("/")
    if origin == "null":
        return False
    partes = urlsplit(origin)
    if partes.scheme not in ("http", "https") or not partes.netloc:
        return False
    if host and partes.netloc.lower() == host.strip().lower():
        return True
    return origin in _origens_configuradas()


def pedido_cruzado(headers, client_ip: str | None) -> bool:
    """True se um POST/PUT/DELETE veio de outro site (deve ser recusado)."""
    origin = headers.get("origin")
    if origin is not None:
        return not origem_permitida(origin, headers.get("host"), client_ip)
    # Navegadores antigos sem Origin, mas com Fetch Metadata
    return headers.get("sec-fetch-site") == "cross-site"
