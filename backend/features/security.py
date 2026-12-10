"""
Autorizacao compartilhada pelos recursos da v6.

HTTP: as rotas /api/* ja passam pelos middlewares da v5 (Guardian quando
JARVIS_SECRET_KEY esta definida, Bearer JARVIS_API_KEY no modo legado).

WebSocket: middleware HTTP nao roda em WebSocket, entao /ws/v6 checa aqui,
com as mesmas regras: o guard de IP/origem da v5 e, se houver autenticacao
configurada, o token na query (?auth= ou ?token=).
"""
from __future__ import annotations

import hmac
import logging
import os

from fastapi import WebSocket

log = logging.getLogger("jarvis.features.security")


def _guardian():
    if not os.getenv("JARVIS_SECRET_KEY", ""):
        return None
    try:
        from security.guardian import get_guardian
        return get_guardian()
    except Exception:
        return None


def ws_authorized(ws: WebSocket) -> tuple[bool, str]:
    ip = ws.client.host if ws.client else "unknown"
    try:
        from middleware.ws_guard import check_ws_allowed
        ok, reason = check_ws_allowed(ip, ws.headers.get("origin"))
        if not ok:
            return False, reason
    except Exception:
        pass  # mesmo comportamento fail-open do /ws/jarvis

    token = ws.query_params.get("auth") or ws.query_params.get("token") or ""

    guardian = _guardian()
    if guardian is not None:
        allowed, _status, detail = guardian.check_request(
            ip=ip, path=ws.url.path, method="GET", body="",
            user_agent=ws.headers.get("user-agent", ""), token=token)
        return (True, "") if allowed else (False, str(detail))

    api_key = os.getenv("JARVIS_API_KEY", "").strip()
    if api_key and not hmac.compare_digest(token, api_key):
        return False, "token invalido"
    return True, ""


def bearer_matches(header_value: str, expected: str) -> bool:
    """Compara 'Bearer <token>' em tempo constante."""
    if not expected or not header_value.startswith("Bearer "):
        return False
    return hmac.compare_digest(header_value[7:].strip(), expected)
