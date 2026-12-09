"""Core tools: identity, discovery, logs, metrics and audit. Available to every key."""

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from oci_mcp.runtime import CORE_ADAPTER, Runtime, require_principal

READ_ONLY = ToolAnnotations(read_only_hint=True)


def register(mcp: MCPServer, rt: Runtime) -> None:
    @mcp.tool(name="whoami", annotations=READ_ONLY)
    @rt.guarded("whoami", scope="read", adapter=CORE_ADAPTER)
    async def whoami() -> dict[str, Any]:
        """Show who you are: user, key id, scopes, allowed paths and adapters, and whether
        the server is in read-only mode. Use this first to learn what you may do."""
        p = require_principal()
        return {
            "user": p.user,
            "key_id": p.key_id,
            "scopes": sorted(p.scopes),
            "allowed_paths": list(p.paths),
            "allowed_adapters": sorted(p.adapters),
            "server_read_only": rt.settings.read_only,
        }

    @mcp.tool(name="list_adapters", annotations=READ_ONLY)
    @rt.guarded("list_adapters", scope="read", adapter=CORE_ADAPTER)
    async def list_adapters() -> dict[str, list[dict[str, Any]]]:
        """List the tools this key can actually call, grouped by adapter, with the scope
        each one needs and whether it changes state."""
        p = require_principal()
        out: dict[str, list[dict[str, Any]]] = {}
        for info in sorted(rt.catalog.values(), key=lambda i: (i.adapter, i.name)):
            if info.adapter != CORE_ADAPTER and not p.allows_adapter(info.adapter):
                continue
            if not p.has_scope(info.scope):
                continue
            out.setdefault(info.adapter, []).append(
                {
                    "tool": info.name,
                    "scope": info.scope,
                    "changes_state": info.mutating,
                    "available": not (info.mutating and rt.settings.read_only),
                }
            )
        return out

    @mcp.tool(name="server_logs", annotations=READ_ONLY)
    @rt.guarded("server_logs", scope="read", adapter=CORE_ADAPTER)
    async def server_logs(
        limit: int = 50, level: str | None = None, contains: str | None = None
    ) -> list[dict[str, Any]]:
        """Return recent server log entries, newest first. `level` is a minimum level
        (debug, info, warning, error). `contains` filters by text. Non-admin keys only see
        their own entries."""
        p = require_principal()
        user = None if "admin" in p.scopes else p.user
        return rt.logs.recent(limit=limit, level=level, contains=contains, user=user)

    @mcp.tool(name="server_metrics", annotations=READ_ONLY)
    @rt.guarded("server_metrics", scope="read", adapter=CORE_ADAPTER)
    async def server_metrics() -> dict[str, Any]:
        """Return a health summary and metrics: total calls, error rate, denied calls,
        auth failures, rate-limited requests, active requests, and the slowest tools."""
        return rt.metrics.snapshot()

    @mcp.tool(name="audit_search", annotations=READ_ONLY)
    @rt.guarded("audit_search", scope="read", adapter=CORE_ADAPTER)
    async def audit_search(limit: int = 50, user: str | None = None) -> list[dict[str, Any]]:
        """Return recent audit entries (who ran which tool, with what arguments and result).
        Non-admin keys only see their own entries. Admin keys may pass `user` to filter."""
        p = require_principal()
        target = user if "admin" in p.scopes else p.user
        return rt.audit.recent(user=target, limit=limit)
