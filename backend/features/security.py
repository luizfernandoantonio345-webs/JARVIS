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

from fastapi import HTTPException, Request, WebSocket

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
        # o Host e obrigatorio: a origem da propria pagina e comparada com ele
        # (sem ele toda conexao do navegador era recusada com 403)
        ok, reason = check_ws_allowed(ip, ws.headers.get("origin"), ws.headers.get("host"))
    except Exception as exc:
        ok, reason = False, f"guard indisponivel: {exc}"  # fail-closed, como o /ws/jarvis
    if not ok:
        return False, reason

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


# ── acoes no sistema operacional (apagar, encerrar, desativar) ──────────────
CONFIRM_HEADER = "x-jarvis-confirm"
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def auth_configured() -> bool:
    return bool(os.getenv("JARVIS_SECRET_KEY", "").strip() or os.getenv("JARVIS_API_KEY", "").strip())


def require_os_action(request: Request) -> None:
    """
    Dependencia das rotas que mexem no SO. Alem do dry-run + confirmacao:
    - cabecalho X-Jarvis-Confirm: 1 (forca preflight de CORS: outro site
      aberto no navegador nao consegue disparar a acao);
    - sem autenticacao configurada (modo aberto da v5), so do proprio PC.
    """
    if request.headers.get(CONFIRM_HEADER) != "1":
        raise HTTPException(403, "confirmacao ausente (cabecalho X-Jarvis-Confirm)")
    host = request.client.host if request.client else ""
    if not auth_configured() and host not in _LOOPBACK:
        raise HTTPException(
            403, "acoes no sistema so a partir deste PC; defina JARVIS_API_KEY para liberar outros dispositivos")


def require_trusted_client(request: Request) -> None:
    """
    Leitura de dado pessoal (e-mails, arquivos, notificacoes): sem
    autenticacao configurada, so do proprio PC. Nao exige o cabecalho de
    confirmacao (nao muda nada).
    """
    host = request.client.host if request.client else ""
    if not auth_configured() and host not in _LOOPBACK:
        raise HTTPException(
            403, "dados pessoais so a partir deste PC; defina JARVIS_API_KEY para liberar outros dispositivos")
