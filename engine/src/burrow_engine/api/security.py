"""Only the desktop shell may talk to the engine.

The engine listens on 127.0.0.1 and checks two things on every request except
``/health``: the Host header names the loopback address (which blocks DNS
rebinding from a web page), and the request carries the per-session token the
shell generated, as ``Authorization: Bearer <token>``.
"""

from __future__ import annotations

import hmac

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
OPEN_PATHS = {"/health"}


def host_allowed(host_header: str | None) -> bool:
    if not host_header:
        return False
    if host_header.startswith("["):
        host = host_header.split("]")[0] + "]"
    else:
        host = host_header.rsplit(":", 1)[0] if ":" in host_header else host_header
    return host.lower() in ALLOWED_HOSTS


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token: str) -> None:
        super().__init__(app)
        self._token = token.encode()

    async def dispatch(self, request: Request, call_next):
        if not host_allowed(request.headers.get("host")):
            return JSONResponse({"error": "host_not_allowed"}, status_code=421)
        if request.method == "OPTIONS" or request.url.path in OPEN_PATHS:
            return await call_next(request)
        auth = request.headers.get("authorization", "")
        scheme, _, given = auth.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(given.encode(), self._token):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)
