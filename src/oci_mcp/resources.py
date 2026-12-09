"""Read-only MCP resources. They go through the same guard as tools."""

import json

from mcp.server.mcpserver import MCPServer

from oci_mcp.runtime import CORE_ADAPTER, Runtime, require_principal


def register(mcp: MCPServer, rt: Runtime) -> None:
    @mcp.resource("server://health", mime_type="application/json")
    @rt.guarded("resource:server_health", scope="read", adapter=CORE_ADAPTER)
    async def health() -> str:
        """Live health summary: error rate, denied calls, auth failures, slowest tools."""
        return json.dumps(rt.metrics.snapshot(), indent=2)

    @mcp.resource("server://tools", mime_type="application/json")
    @rt.guarded("resource:server_tools", scope="read", adapter=CORE_ADAPTER)
    async def tools() -> str:
        """The tools this key can call, with the scope each needs and whether it changes state."""
        p = require_principal()
        visible = [
            {"tool": i.name, "adapter": i.adapter, "scope": i.scope, "changes_state": i.mutating}
            for i in sorted(rt.catalog.values(), key=lambda i: (i.adapter, i.name))
            if not i.name.startswith("resource:")
            and (i.adapter == CORE_ADAPTER or p.allows_adapter(i.adapter))
            and p.has_scope(i.scope)
        ]
        return json.dumps(visible, indent=2)

    @mcp.resource("server://audit/recent", mime_type="application/json")
    @rt.guarded("resource:audit_recent", scope="read", adapter=CORE_ADAPTER)
    async def audit_recent() -> str:
        """Your 50 most recent actions (admin keys see everyone's)."""
        p = require_principal()
        user = None if "admin" in p.scopes else p.user
        return json.dumps(rt.audit.recent(user=user, limit=50), indent=2)
