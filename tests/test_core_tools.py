from collections.abc import Callable

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from oci_mcp.runtime import Runtime, current_principal
from tests.conftest import call


async def test_whoami_returns_identity(mcp: MCPServer, as_user: Callable[..., object]) -> None:
    as_user({"read"}, ("/srv",))
    out = await call(mcp, "whoami")
    assert out["user"] == "tester"
    assert out["scopes"] == ["read"]
    assert out["allowed_paths"] == ["/srv"]


async def test_unauthenticated_call_is_denied(mcp: MCPServer, rt: Runtime) -> None:
    current_principal.set(None)
    with pytest.raises(ToolError, match="authentication required"):
        await call(mcp, "whoami")
    assert rt.metrics.snapshot()["denied"] == 1


async def test_list_adapters_respects_scope_and_adapter(
    mcp: MCPServer, as_user: Callable[..., object]
) -> None:
    as_user({"read"}, adapters={"host"})
    out = await call(mcp, "list_adapters")
    assert "core" in out
    assert {t["tool"] for t in out["core"]} >= {"whoami", "server_metrics", "server_logs"}


async def test_metrics_count_calls_and_errors(
    mcp: MCPServer, rt: Runtime, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    await call(mcp, "whoami")
    await call(mcp, "whoami")
    snap = await call(mcp, "server_metrics")
    assert snap["by_tool"]["whoami"]["calls"] == 2
    assert snap["total_calls"] >= 2
    assert snap["health"] == "ok"


async def test_audit_records_calls_and_is_scoped_to_user(
    mcp: MCPServer, as_user: Callable[..., object]
) -> None:
    as_user({"read"}, user="alice")
    await call(mcp, "whoami")
    as_user({"read"}, user="bob")
    await call(mcp, "whoami")
    rows = await call(mcp, "audit_search", user="alice")  # non-admin: filter is ignored
    assert {r["user"] for r in rows} == {"bob"}
    as_user({"admin"}, user="root")
    rows = await call(mcp, "audit_search", user="alice")
    assert {r["user"] for r in rows} == {"alice"}


async def test_server_logs_only_show_own_entries_unless_admin(
    mcp: MCPServer, as_user: Callable[..., object]
) -> None:
    as_user({"read"}, user="alice")
    await call(mcp, "whoami")
    as_user({"read"}, user="bob")
    await call(mcp, "whoami")
    own = await call(mcp, "server_logs", contains="tool_call")
    assert own and {e["user"] for e in own} == {"bob"}
    as_user({"admin"}, user="root")
    everyone = await call(mcp, "server_logs", contains="tool_call")
    assert {"alice", "bob"} <= {e["user"] for e in everyone}


async def test_server_logs_never_contain_arguments(
    mcp: MCPServer, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    await call(mcp, "audit_search", limit=3)
    entries = await call(mcp, "server_logs", contains="audit_search")
    assert entries and all("limit" not in e for e in entries)
