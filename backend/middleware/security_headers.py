"""
Security headers middleware for JARVIS.
Adds standard HTTP security headers to all responses.
"""
from fastapi import FastAPI
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers to all responses."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)

        # Prevent MIME type sniffing
        response.headers["X-Content-Type-Options"] = "nosniff"

        # Prevent clickjacking
        response.headers["X-Frame-Options"] = "DENY"

        # Enable XSS protection (older browsers)
        response.headers["X-XSS-Protection"] = "1; mode=block"

        # Content Security Policy (restrictive)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            # Allow inline for dashboard + mermaid (diagramas), so o caminho dele no CDN
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net/npm/mermaid@10/; "
            "style-src 'self' 'unsafe-inline'; "  # Allow inline CSS
            # https: so para imagens das fontes pesquisadas (cards da resposta);
            # script/connect continuam so locais
            "img-src 'self' data: https:; "
            # Audio silencioso (keep-alive do MediaSession) e data: no app.js
            "media-src 'self' data: blob:; "
            "font-src 'self'; "
            # data:: audio silencioso que mantem a MediaSession (botao do headset)
            "media-src 'self' data: blob:; "
            "connect-src 'self' ws: wss:; "  # Allow WebSocket
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'"
        )

        # Referrer policy
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

        # Permissions policy
        response.headers["Permissions-Policy"] = (
            "accelerometer=(), "
            "camera=(), "
            "geolocation=(), "
            "gyroscope=(), "
            "magnetometer=(), "
            "microphone=(self), "  # entrada de voz da interface; () bloqueava o getUserMedia
            "payment=(), "
            "usb=()"
        )

        # HSTS (only in production with HTTPS)
        # response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        return response


def setup_security_headers(app: FastAPI) -> None:
    """Setup security headers middleware on app."""
    app.add_middleware(SecurityHeadersMiddleware)
