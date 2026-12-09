"""Firewall adapter (iptables). Only touches its own MCP-INPUT chain."""

import ipaddress
import re
import shlex
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from oci_mcp.adapters.common import require_confirm
from oci_mcp.errors import AuthorizationError, ToolFailure
from oci_mcp.executor import ensure_ok
from oci_mcp.runtime import Runtime, require_principal

ADAPTER = "firewall"
CHAIN = "MCP-INPUT"
READ_ONLY = ToolAnnotations(read_only_hint=True)
CHANGES_STATE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
REASON_RE = re.compile(r"[A-Za-z0-9 .,_\-]{5,60}")
Port = Annotated[int, Field(ge=1, le=65535)]
Protocol = Literal["tcp", "udp"]


def _source(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        net = ipaddress.ip_network(value, strict=False)
    except ValueError:
        raise ToolFailure("invalid_input", f"invalid source address: {value!r}") from None
    if net.version != 4:
        raise ToolFailure("invalid_input", "only IPv4 sources are supported")
    return str(net)


def _parse_rule(line: str) -> dict[str, Any] | None:
    """Parse one `iptables -S MCP-INPUT` line into proto, port and source."""
    if not line.startswith(f"-A {CHAIN} "):
        return None
    tokens = shlex.split(line)

    def after(flag: str) -> str | None:
        return tokens[tokens.index(flag) + 1] if flag in tokens else None

    dport = after("--dport")
    if dport is None or not dport.isdigit():
        return None
    source = after("-s")
    return {
        "protocol": after("-p"),
        "port": int(dport),
        "source": str(ipaddress.ip_network(source, strict=False)) if source else None,
        "tokens": tokens,
        "target": after("-j"),
    }


def register(mcp: MCPServer, rt: Runtime) -> None:
    async def _ipt(argv: list[str], what: str):  # type: ignore[no-untyped-def]
        return ensure_ok(await rt.executor.run(["iptables", *argv], sudo=True), what)

    async def _rules() -> list[dict[str, Any]] | None:
        """Rules in our chain, or None if the chain does not exist yet."""
        res = await rt.executor.run(["iptables", "-S", CHAIN], sudo=True)
        if res.returncode != 0:
            if "No chain" in res.stderr or "does a matching rule exist" in res.stderr:
                return None
            ensure_ok(res, "iptables -S")
        return [r for r in (_parse_rule(line) for line in res.stdout.splitlines()) if r]

    def _protected(port: int) -> bool:
        return port in rt.settings.protected_ports or port == rt.settings.mcp_port

    async def _listening(port: int, protocol: str) -> bool:
        res = await rt.executor.run(["ss", "-H", "-ltun"])
        if not res.ok:
            return False
        for line in res.stdout.splitlines():
            parts = line.split()
            if (
                len(parts) >= 5
                and parts[0] == protocol
                and parts[4].rsplit(":", 1)[-1] == str(port)
            ):
                return True
        return False

    @mcp.tool(name="firewall_list_listening", annotations=READ_ONLY)
    @rt.guarded("firewall_list_listening", scope="read", adapter=ADAPTER)
    async def firewall_list_listening() -> list[dict[str, Any]]:
        """List TCP and UDP ports that have a service listening (from `ss`)."""
        res = ensure_ok(await rt.executor.run(["ss", "-H", "-ltun"]), "ss")
        out = []
        for line in res.stdout.splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            address, _, port = parts[4].rpartition(":")
            out.append({"protocol": parts[0], "address": address or "*", "port": port})
        return out

    @mcp.tool(name="firewall_list_rules", annotations=READ_ONLY)
    @rt.guarded("firewall_list_rules", scope="read", adapter=ADAPTER)
    async def firewall_list_rules() -> dict[str, Any]:
        """List the ports opened through this server (the MCP-INPUT iptables chain only)."""
        rules = await _rules()
        if rules is None:
            return {"chain": CHAIN, "chain_exists": False, "rules": []}
        shown = [{k: v for k, v in r.items() if k != "tokens"} for r in rules]
        return {"chain": CHAIN, "chain_exists": True, "rules": shown}

    @mcp.tool(name="firewall_open_port", annotations=CHANGES_STATE)
    @rt.guarded("firewall_open_port", scope="write", adapter=ADAPTER, mutating=True)
    async def firewall_open_port(
        port: Port,
        reason: str,
        protocol: Protocol = "tcp",
        source: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Open an inbound port by adding an ACCEPT rule to the MCP-INPUT chain. `reason` is
        required (5-60 letters, digits, spaces or . , _ -) and is stored on the rule. `source`
        optionally limits access to an IPv4 address or CIDR. Dry run by default. For a real
        change set dry_run=false and confirm=true. Rules are not saved across reboots."""
        if not REASON_RE.fullmatch(reason):
            raise ToolFailure(
                "invalid_input", "reason must be 5-60 letters, digits, spaces or . , _ -"
            )
        src = _source(source)
        require_confirm(dry_run, confirm)
        user = require_principal().user
        spec = ["-p", protocol, "--dport", str(port)]
        if src:
            spec += ["-s", src]
        spec += ["-m", "comment", "--comment", f"oci-mcp:{user}:{reason}", "-j", "ACCEPT"]
        listening = await _listening(port, protocol)
        async with rt.lock(ADAPTER):
            rules = await _rules()
            exists = any(
                r["protocol"] == protocol and r["port"] == port and r["source"] == (src or None)
                for r in rules or []
            )
            if dry_run:
                return {
                    "dry_run": True,
                    "already_open": exists,
                    "service_listening": listening,
                    "would_run": f"iptables -A {CHAIN} {shlex.join(spec)}",
                    "warning": None if listening else "no service is listening on this port",
                }
            if exists:
                return {"dry_run": False, "already_open": True, "port": port, "protocol": protocol}
            if rules is None:
                await _ipt(["-N", CHAIN], "iptables -N")
            jump = await rt.executor.run(["iptables", "-C", "INPUT", "-j", CHAIN], sudo=True)
            if jump.returncode != 0:
                await _ipt(["-I", "INPUT", "1", "-j", CHAIN], "iptables -I")
            await _ipt(["-A", CHAIN, *spec], "iptables -A")
        return {"dry_run": False, "opened": True, "port": port, "protocol": protocol, "source": src}

    @mcp.tool(name="firewall_close_port", annotations=CHANGES_STATE)
    @rt.guarded("firewall_close_port", scope="write", adapter=ADAPTER, mutating=True)
    async def firewall_close_port(
        port: Port,
        protocol: Protocol = "tcp",
        source: str | None = None,
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Close a port by removing the matching rule from the MCP-INPUT chain. Only rules made
        through this server can be removed. SSH and the MCP port are protected. Dry run by
        default. For a real change set dry_run=false and confirm=true."""
        if _protected(port):
            raise AuthorizationError(f"port {port} is protected and cannot be closed")
        src = _source(source)
        require_confirm(dry_run, confirm)
        async with rt.lock(ADAPTER):
            rules = await _rules() or []
            matching = [
                r
                for r in rules
                if r["protocol"] == protocol
                and r["port"] == port
                and (src is None or r["source"] == src)
            ]
            if not matching:
                raise ToolFailure("not_found", "no matching rule in the MCP-INPUT chain")
            if dry_run:
                return {"dry_run": True, "would_remove": len(matching)}
            for rule in matching:
                await _ipt(["-D", CHAIN, *rule["tokens"][2:]], "iptables -D")
        return {"dry_run": False, "removed": len(matching), "port": port, "protocol": protocol}
