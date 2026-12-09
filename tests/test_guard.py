from collections.abc import Callable
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from oci_mcp.errors import ToolFailure
from oci_mcp.runtime import Runtime
from tests.conftest import call


def add_tools(mcp: MCPServer, rt: Runtime) -> None:
    @mcp.tool(name="t_write")
    @rt.guarded("t_write", scope="write", adapter="demo", mutating=True)
    async def t_write(password: str = "x") -> str:
        return "wrote"

    @mcp.tool(name="t_read")
    @rt.guarded("t_read", scope="read", adapter="demo")
    async def t_read() -> str:
        return "read"

    @mcp.tool(name="t_fail")
    @rt.guarded("t_fail", scope="read", adapter="demo")
    async def t_fail() -> str:
        raise ToolFailure("boom", "visible message")

    @mcp.tool(name="t_crash")
    @rt.guarded("t_crash", scope="read", adapter="demo")
    async def t_crash() -> str:
        raise RuntimeError("secret internal detail")


async def test_missing_scope_denied(
    mcp: MCPServer, rt: Runtime, as_user: Callable[..., object]
) -> None:
    add_tools(mcp, rt)
    as_user({"read"})
    with pytest.raises(ToolError, match="lacks the 'write' scope"):
        await call(mcp, "t_write")
    assert rt.audit.recent()[0]["status"] == "denied"


async def test_adapter_not_allowed_denied(
    mcp: MCPServer, rt: Runtime, as_user: Callable[..., object]
) -> None:
    add_tools(mcp, rt)
    as_user({"admin"}, adapters={"host"})
    with pytest.raises(ToolError, match="'demo' adapter"):
        await call(mcp, "t_read")


async def test_read_only_mode_blocks_mutating_tools(
    make_rt: Callable[..., Runtime], as_user: Callable[..., object]
) -> None:
    from oci_mcp.server import build_server

    rt = make_rt(read_only=True)
    mcp = build_server(rt)
    add_tools(mcp, rt)
    as_user({"admin"})
    with pytest.raises(ToolError, match="read-only"):
        await call(mcp, "t_write")
    assert await call(mcp, "t_read") == "read"


async def test_write_scope_allows_mutation_and_audit_redacts(
    mcp: MCPServer, rt: Runtime, as_user: Callable[..., object]
) -> None:
    add_tools(mcp, rt)
    as_user({"write"})
    assert await call(mcp, "t_write", password="hunter2") == "wrote"
    entry = rt.audit.recent()[0]
    assert entry["args"] == {"password": "***"}
    assert "hunter2" not in str(rt.audit.recent())
    assert all("hunter2" not in str(e) for e in rt.logs.recent())


async def test_tool_failure_message_is_visible(
    mcp: MCPServer, rt: Runtime, as_user: Callable[..., object]
) -> None:
    add_tools(mcp, rt)
    as_user({"read"})
    with pytest.raises(ToolError, match="visible message"):
        await call(mcp, "t_fail")


async def test_unexpected_crash_hides_details(
    mcp: MCPServer, rt: Runtime, as_user: Callable[..., object]
) -> None:
    add_tools(mcp, rt)
    as_user({"read"})
    with pytest.raises(ToolError) as exc:
        await call(mcp, "t_crash")
    assert "secret internal detail" not in str(exc.value)
    assert rt.metrics.snapshot()["by_tool"]["t_crash"]["errors"] == 1


def test_rate_limiter() -> None:
    from oci_mcp.runtime import RateLimiter

    limiter = RateLimiter(2)
    assert limiter.allow("k") and limiter.allow("k")
    assert not limiter.allow("k")
    assert limiter.allow("other")


def _unused(_: Any) -> None: ...
