from collections.abc import Callable

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from oci_mcp.runtime import Runtime
from oci_mcp.server import build_server
from tests.conftest import call
from tests.fakes import FakeExecutor

SS = (
    "tcp LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*\n"
    "tcp LISTEN 0 511 *:8080 *:*\n"
    "udp UNCONN 0 0 0.0.0.0:53 0.0.0.0:*\n"
)
RULE = (
    "-A MCP-INPUT -s 10.0.0.0/8 -p tcp -m tcp --dport 8080 "
    '-m comment --comment "oci-mcp:bob:web ui" -j ACCEPT'
)
NO_CHAIN = "iptables: No chain/target/match by that name."


async def test_list_listening(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["ss"], stdout=SS)
    as_user({"read"})
    out = await call(build_server(rt), "firewall_list_listening")
    assert {"protocol": "tcp", "address": "*", "port": "8080"} in out
    assert len(out) == 3


async def test_list_rules_when_chain_missing(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["iptables", "-S"], stderr=NO_CHAIN, returncode=1)
    as_user({"read"})
    out = await call(build_server(rt), "firewall_list_rules")
    assert out == {"chain": "MCP-INPUT", "chain_exists": False, "rules": []}
    assert executor.calls[0][1] is True  # iptables always runs with sudo


async def test_list_rules_parses_chain(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["iptables", "-S"], stdout="-N MCP-INPUT\n" + RULE + "\n")
    as_user({"read"})
    out = await call(build_server(rt), "firewall_list_rules")
    assert out["rules"] == [
        {"protocol": "tcp", "port": 8080, "source": "10.0.0.0/8", "target": "ACCEPT"}
    ]


async def test_open_port_dry_run_changes_nothing(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["ss"], stdout=SS)
    executor.on(["iptables", "-S"], stderr=NO_CHAIN, returncode=1)
    as_user({"write"}, user="alice")
    out = await call(build_server(rt), "firewall_open_port", port=8080, reason="web ui")
    assert out["dry_run"] is True and out["service_listening"] is True and out["warning"] is None
    assert "oci-mcp:alice:web ui" in out["would_run"]
    assert all(c[0][1] == "-S" or c[0][0] == "ss" for c in executor.calls)


async def test_open_port_warns_when_nothing_listens(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["ss"], stdout=SS)
    executor.on(["iptables", "-S"], stderr=NO_CHAIN, returncode=1)
    as_user({"write"})
    out = await call(build_server(rt), "firewall_open_port", port=9999, reason="test port")
    assert out["service_listening"] is False and "no service" in out["warning"]


async def test_open_port_creates_chain_jump_and_rule(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["iptables", "-S"], stderr=NO_CHAIN, returncode=1)
    executor.on(["iptables", "-C"], stderr="Bad rule", returncode=1)
    as_user({"write"}, user="alice")
    out = await call(
        build_server(rt),
        "firewall_open_port",
        port=8080,
        reason="web ui",
        source="10.0.0.5",
        dry_run=False,
        confirm=True,
    )
    assert out["opened"] is True
    cmds = executor.commands()
    assert ("iptables", "-N", "MCP-INPUT") in cmds
    assert ("iptables", "-I", "INPUT", "1", "-j", "MCP-INPUT") in cmds
    assert cmds[-1] == (
        "iptables",
        "-A",
        "MCP-INPUT",
        "-p",
        "tcp",
        "--dport",
        "8080",
        "-s",
        "10.0.0.5/32",
        "-m",
        "comment",
        "--comment",
        "oci-mcp:alice:web ui",
        "-j",
        "ACCEPT",
    )
    assert all(sudo for argv, sudo in executor.calls if argv[0] == "iptables")


async def test_open_port_is_idempotent(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["iptables", "-S"], stdout=RULE + "\n")
    as_user({"write"})
    out = await call(
        build_server(rt),
        "firewall_open_port",
        port=8080,
        reason="web ui",
        source="10.0.0.0/8",
        dry_run=False,
        confirm=True,
    )
    assert out["already_open"] is True
    assert not any(c[0][1] in {"-A", "-N", "-I"} for c in executor.calls)


async def test_open_port_requires_confirm(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    with pytest.raises(ToolError, match="confirm=true"):
        await call(
            build_server(rt), "firewall_open_port", port=80, reason="web server", dry_run=False
        )
    assert executor.calls == []


@pytest.mark.parametrize("reason", ["", "abc", 'x" -j DROP #  ', "a" * 61, "semi;colon here"])
async def test_open_port_rejects_bad_reason(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object], reason: str
) -> None:
    as_user({"write"})
    with pytest.raises(ToolError, match="reason"):
        await call(build_server(rt), "firewall_open_port", port=80, reason=reason)
    assert executor.calls == []


@pytest.mark.parametrize("source", ["not-an-ip", "10.0.0.0/99", "::1", "10.0.0.1; reboot"])
async def test_open_port_rejects_bad_source(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object], source: str
) -> None:
    as_user({"write"})
    with pytest.raises(ToolError, match="source"):
        await call(build_server(rt), "firewall_open_port", port=80, reason="web ui", source=source)
    assert executor.calls == []


@pytest.mark.parametrize("port", [0, 65536, -1])
async def test_open_port_rejects_bad_port(
    rt: Runtime, as_user: Callable[..., object], port: int
) -> None:
    as_user({"write"})
    with pytest.raises(ToolError):
        await call(build_server(rt), "firewall_open_port", port=port, reason="web ui")


async def test_close_port_removes_matching_rule(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["iptables", "-S"], stdout=RULE + "\n")
    as_user({"write"})
    mcp = build_server(rt)
    out = await call(mcp, "firewall_close_port", port=8080)
    assert out == {"dry_run": True, "would_remove": 1}
    out = await call(mcp, "firewall_close_port", port=8080, dry_run=False, confirm=True)
    assert out["removed"] == 1
    assert executor.commands()[-1] == (
        "iptables",
        "-D",
        "MCP-INPUT",
        "-s",
        "10.0.0.0/8",
        "-p",
        "tcp",
        "-m",
        "tcp",
        "--dport",
        "8080",
        "-m",
        "comment",
        "--comment",
        "oci-mcp:bob:web ui",
        "-j",
        "ACCEPT",
    )


async def test_close_port_source_filter(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["iptables", "-S"], stdout=RULE + "\n")
    as_user({"write"})
    with pytest.raises(ToolError, match="no matching rule"):
        await call(
            build_server(rt),
            "firewall_close_port",
            port=8080,
            source="192.168.0.0/16",
            dry_run=False,
            confirm=True,
        )


async def test_protected_ports_cannot_be_closed(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"admin"})
    mcp = build_server(rt)
    for port in (22, rt.settings.mcp_port):
        with pytest.raises(ToolError, match="protected"):
            await call(mcp, "firewall_close_port", port=port, dry_run=False, confirm=True)
    assert executor.calls == []


async def test_other_chains_are_never_touched(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(
        ["iptables", "-S"],
        stdout="-A INPUT -p tcp --dport 8080 -j ACCEPT\n-A OTHER -p tcp --dport 8080 -j ACCEPT\n",
    )
    as_user({"write"})
    with pytest.raises(ToolError, match="no matching rule"):
        await call(build_server(rt), "firewall_close_port", port=8080, dry_run=False, confirm=True)
    assert not any(c[0][1] == "-D" for c in executor.calls)


async def test_read_scope_cannot_open(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="lacks the 'write' scope"):
        await call(build_server(rt), "firewall_open_port", port=80, reason="web ui")
