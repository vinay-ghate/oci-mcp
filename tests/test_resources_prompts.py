import json
from collections.abc import Callable

import pytest
from mcp.server.mcpserver import MCPServer

from oci_mcp.runtime import Runtime, current_principal


def text_of(result: object) -> str:
    return "".join(str(c.content) for c in result)  # type: ignore[attr-defined]


async def test_prompts_are_registered(mcp: MCPServer) -> None:
    names = {p.name for p in await mcp.list_prompts()}
    assert names >= {
        "safe_install", "safe_remove", "open_port_checklist", "disk_cleanup_report",
        "find_and_summarize", "deploy_pod", "restart_service", "config_change",
        "server_health_check", "cost_review", "audit_review",
    }  # fmt: skip


async def test_every_prompt_only_references_real_tools(mcp: MCPServer, rt: Runtime) -> None:
    import re

    tools = {t.name for t in await mcp.list_tools()}
    pattern = re.compile(
        r"\b((?:apt|host|docker|k8s|firewall|app|config|oci|server|audit)_[a-z_]+)\b"
    )
    args = {
        "safe_install": {"package": "curl"},
        "safe_remove": {"package": "curl"},
        "open_port_checklist": {"port": 80, "reason": "web"},
        "disk_cleanup_report": {"path": "/srv"},
        "find_and_summarize": {"path": "/srv", "topic": "x"},
        "deploy_pod": {"image": "nginx", "name": "n", "namespace": "apps"},
        "restart_service": {"service": "nginx"},
        "config_change": {"path": "/etc/x", "change": "y"},
        "server_health_check": {},
        "cost_review": {"tenant_id": "t", "start_date": "2026-01-01", "end_date": "2026-02-01"},
        "audit_review": {},
    }
    for name, arguments in args.items():
        result = await mcp.get_prompt(name, arguments)
        body = " ".join(getattr(getattr(m, "content", None), "text", "") for m in result.messages)
        assert body, name
        for tool in set(pattern.findall(body)):
            assert tool in tools, f"prompt {name} mentions unknown tool {tool}"


async def test_resource_requires_authentication(mcp: MCPServer, rt: Runtime) -> None:
    current_principal.set(None)
    with pytest.raises(Exception, match="Error reading resource"):
        await mcp.read_resource("server://health")
    assert rt.metrics.snapshot()["denied"] == 1


async def test_health_resource(mcp: MCPServer, as_user: Callable[..., object]) -> None:
    as_user({"read"})
    body = json.loads(text_of(await mcp.read_resource("server://health")))
    assert body["health"] == "ok" and "total_calls" in body


async def test_tools_resource_respects_scope(
    mcp: MCPServer, as_user: Callable[..., object]
) -> None:
    as_user({"read"}, adapters={"host"})
    tools = json.loads(text_of(await mcp.read_resource("server://tools")))
    names = {t["tool"] for t in tools}
    assert "host_read_file" in names and "whoami" in names
    assert "apt_install" not in names and "apt_search" not in names
    assert not any(n.startswith("resource:") for n in names)
    as_user({"write"}, adapters={"apt"})
    names = {t["tool"] for t in json.loads(text_of(await mcp.read_resource("server://tools")))}
    assert "apt_install" in names and "host_read_file" not in names


async def test_audit_resource_is_scoped_to_user(
    mcp: MCPServer, as_user: Callable[..., object]
) -> None:
    as_user({"read"}, user="alice")
    await mcp.read_resource("server://health")
    as_user({"read"}, user="bob")
    rows = json.loads(text_of(await mcp.read_resource("server://audit/recent")))
    assert {r["user"] for r in rows} <= {"bob"}
