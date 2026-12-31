"""
Rate limiting middleware for Sexta-Feira.
Prevents abuse of API endpoints.
"""
import time
from typing import Callable, Dict, Optional, Tuple

from fastapi import Request
from fastapi.responses import JSONResponse
from slowapi.util import get_remote_address


class RateLimitConfig:
    """Configuration for rate limiting."""

    # Session-based limits
    SESSION_LIMITS = {
        "chat": (60, 60),  # por sessao; com 10, uma conversa normal parava com erro
        "autodev": (1, 300),  # 1 job per 5 minutes per session
        "autonomy": (1, 300),  # 1 start per 5 minutes
    }


class SessionRateLimiter:
    """Per-session rate limiter."""

    def __init__(self):
        self.sessions: Dict[str, Dict[str, list]] = {}
        self.cleanup_interval = 3600  # Cleanup old sessions every hour

    async def is_allowed(
        self, session_id: str, endpoint: str, limit: Tuple[int, int]
    ) -> Tuple[bool, Optional[str]]:
        """
        Check if request is allowed for session.

        Args:
            session_id: Session identifier
            endpoint: API endpoint
            limit: (max_requests, time_window_seconds)

        Returns:
            (is_allowed, error_message)
        """
        max_requests, window_seconds = limit
        now = time.time()

        if session_id not in self.sessions:
            self.sessions[session_id] = {}

        if endpoint not in self.sessions[session_id]:
            self.sessions[session_id][endpoint] = []

        # Remove old requests outside the window
        requests = self.sessions[session_id][endpoint]
        requests[:] = [ts for ts in requests if now - ts < window_seconds]

        # Check limit
        if len(requests) >= max_requests:
            retry_after = int(window_seconds - (now - requests[0]))
            return False, f"Rate limit exceeded. Retry after {retry_after}s"

        # Add current request
        requests.append(now)
        return True, None

# Global instance
session_limiter = SessionRateLimiter()


async def rate_limit_middleware(request: Request, call_next: Callable):
    """Middleware for rate limiting."""
    path = request.url.path

    # Get session ID
    session_id = request.query_params.get("session_id") or request.headers.get(
        "X-Session-ID"
    )
    if not session_id:
        # Try to get from request body
        try:
            if request.method == "POST":
                body = await request.body()
                if body:
                    import json

                    data = json.loads(body)
                    session_id = data.get("session_id")
        except:
            pass

    session_id = session_id or get_remote_address(request)

    # Check session rate limits for specific endpoints
    for endpoint, (max_req, window) in RateLimitConfig.SESSION_LIMITS.items():
        if endpoint in path:
            allowed, error = await session_limiter.is_allowed(
                session_id, endpoint, (max_req, window)
            )
            if not allowed:
                return JSONResponse(
                    {
                        "error": error,
                        "status": "rate_limited",
                        "retry_after": window,
                    },
                    status_code=429,
                    headers={"Retry-After": str(window)},
                )

    # Continue with request
    response = await call_next(request)
    return response
