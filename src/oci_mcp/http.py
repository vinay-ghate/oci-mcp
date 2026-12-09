"""ASGI app: bearer-token authentication and rate limiting in front of the MCP endpoint."""

from __future__ import annotations

import json
from typing import Any

from starlette.types import ASGIApp, Receive, Scope, Send

from oci_mcp.errors import AuthenticationError
from oci_mcp.runtime import Runtime, current_principal


async def _respond(send: Send, status: int, body: dict[str, Any], headers: dict[str, str]) -> None:
    payload = json.dumps(body).encode()
    raw = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    raw += [(k.encode(), v.encode()) for k, v in headers.items()]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": payload})


class AuthMiddleware:
    def __init__(self, app: ASGIApp, rt: Runtime) -> None:
        self.app = app
        self.rt = rt

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        auth = headers.get("authorization", "")
        scheme, _, token = auth.partition(" ")
        try:
            if scheme.lower() != "bearer" or not token:
                raise AuthenticationError("missing")
            principal = self.rt.keys.verify(token.strip())
        except AuthenticationError as exc:
            self.rt.metrics.auth_failure(exc.reason)
            self.rt.log.warning("auth_failed", reason=exc.reason)
            await _respond(send, 401, {"error": "unauthorized"}, {"www-authenticate": "Bearer"})
            return
        if not self.rt.limiter.allow(principal.key_id):
            self.rt.metrics.rate_limited()
            self.rt.log.warning("rate_limited", user=principal.user, key_id=principal.key_id)
            await _respond(send, 429, {"error": "rate limited"}, {"retry-after": "60"})
            return
        reset = current_principal.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            current_principal.reset(reset)


def build_http_app(rt: Runtime, mcp: Any) -> ASGIApp:
    """Stateless streamable HTTP, so the caller identity is set per request."""
    security = None
    if rt.settings.allowed_hosts:
        from mcp.server.transport_security import TransportSecuritySettings

        hosts = ["127.0.0.1:*", "localhost:*"]
        for name in rt.settings.allowed_hosts:
            hosts += [name, f"{name}:*"]
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=[]
        )
    inner = mcp.streamable_http_app(
        stateless_http=True, host=rt.settings.host, transport_security=security
    )
    return AuthMiddleware(inner, rt)
