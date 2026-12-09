import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx

from oci_mcp.http import AuthMiddleware, build_http_app
from oci_mcp.runtime import Runtime
from oci_mcp.server import build_server

HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}


def parse(resp: httpx.Response) -> dict[str, Any]:
    if resp.headers.get("content-type", "").startswith("text/event-stream"):
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:])  # type: ignore[no-any-return]
    return json.loads(resp.text)  # type: ignore[no-any-return]


@asynccontextmanager
async def http_client(rt: Runtime) -> AsyncIterator[httpx.AsyncClient]:
    app = build_http_app(rt, build_server(rt))
    assert isinstance(app, AuthMiddleware)
    inner: Any = app.app
    async with inner.router.lifespan_context(inner):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as c:
            yield c


async def call_whoami(client: httpx.AsyncClient, token: str | None) -> httpx.Response:
    headers = dict(HEADERS)
    if token:
        headers["authorization"] = f"Bearer {token}"
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "whoami", "arguments": {}},
    }
    return await client.post("/mcp", json=body, headers=headers)


async def test_missing_token_is_401(rt: Runtime) -> None:
    async with http_client(rt) as client:
        resp = await call_whoami(client, None)
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"
    assert rt.metrics.snapshot()["auth_failures"] == {"missing": 1}


async def test_bad_token_is_401(rt: Runtime) -> None:
    async with http_client(rt) as client:
        resp = await call_whoami(client, "ocimcp_" + "0" * 12 + "." + "a" * 43)
    assert resp.status_code == 401
    assert rt.metrics.snapshot()["auth_failures"] == {"unknown": 1}


async def test_valid_token_reaches_tool_with_right_identity(rt: Runtime) -> None:
    _, alice = rt.keys.create("alice", ["read"])
    _, bob = rt.keys.create("bob", ["admin"])
    async with http_client(rt) as client:
        for token, user in ((alice, "alice"), (bob, "bob")):
            resp = await call_whoami(client, token)
            assert resp.status_code == 200
            assert parse(resp)["result"]["structuredContent"]["user"] == user


async def test_revoked_key_is_rejected(rt: Runtime) -> None:
    key_id, token = rt.keys.create("alice", ["read"])
    rt.keys.revoke(key_id)
    async with http_client(rt) as client:
        assert (await call_whoami(client, token)).status_code == 401


async def test_rate_limit_returns_429(make_rt: Callable[..., Runtime]) -> None:
    rt = make_rt(rate_limit_per_minute=1)
    _, token = rt.keys.create("alice", ["read"])
    async with http_client(rt) as client:
        assert (await call_whoami(client, token)).status_code == 200
        assert (await call_whoami(client, token)).status_code == 429
    assert rt.metrics.snapshot()["rate_limited"] == 1


@asynccontextmanager
async def http_client_for(rt: Runtime, base_url: str) -> AsyncIterator[httpx.AsyncClient]:
    app = build_http_app(rt, build_server(rt))
    inner: Any = app.app  # type: ignore[attr-defined]
    async with inner.router.lifespan_context(inner):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=base_url) as c:
            yield c


async def test_public_host_is_rejected_unless_allowed(
    rt: Runtime, make_rt: Callable[..., Runtime]
) -> None:
    _, token = rt.keys.create("alice", ["read"])
    async with http_client_for(rt, "http://mcp.example.com") as client:
        assert (await call_whoami(client, token)).status_code == 421

    allowed = make_rt(allowed_hosts=["mcp.example.com"])
    _, token = allowed.keys.create("alice", ["read"])
    async with http_client_for(allowed, "http://mcp.example.com") as client:
        assert (await call_whoami(client, token)).status_code == 200
    async with http_client_for(allowed, "http://evil.example.org") as client:
        assert (await call_whoami(client, token)).status_code == 421
