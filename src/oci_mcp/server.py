"""Builds the MCP server from the runtime and the adapter modules."""

from mcp.server.mcpserver import MCPServer

from oci_mcp import prompts, resources
from oci_mcp.adapters import app, apt, config, core, docker, firewall, host, k8s, oci
from oci_mcp.runtime import Runtime

INSTRUCTIONS = (
    "Server management tools. Call whoami and list_adapters first to see what your key may do. "
    "Tools that change state need the write scope, a dry run first where available, and an "
    "explicit confirm=true."
)


def build_server(rt: Runtime) -> MCPServer:
    mcp = MCPServer("oci-mcp", instructions=INSTRUCTIONS)
    core.register(mcp, rt)
    host.register(mcp, rt)
    apt.register(mcp, rt)
    docker.register(mcp, rt)
    k8s.register(mcp, rt)
    firewall.register(mcp, rt)
    config.register(mcp, rt)
    oci.register(mcp, rt)
    app.register(mcp, rt)
    resources.register(mcp, rt)
    prompts.register(mcp)
    return mcp
