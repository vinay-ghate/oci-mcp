"""Application adapter (systemd): service status and logs, start, stop and restart."""

import re
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from oci_mcp import hostfs
from oci_mcp.adapters.common import check_name, clip, require_confirm
from oci_mcp.errors import AuthorizationError, ToolFailure
from oci_mcp.executor import ensure_ok
from oci_mcp.runtime import Runtime

ADAPTER = "app"
READ_ONLY = ToolAnnotations(read_only_hint=True)
CHANGES_STATE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
SERVICE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_.@\-]{0,99}")
SHOW_PROPS = "Description,LoadState,ActiveState,SubState,MainPID,NRestarts,ActiveEnterTimestamp"


def _unit(name: str) -> str:
    check_name(name, SERVICE_RE, "service name")
    return name if name.endswith(".service") else f"{name}.service"


def register(mcp: MCPServer, rt: Runtime) -> None:
    def _allowed(name: str) -> str:
        unit = _unit(name)
        allowed = {_unit(s) for s in rt.settings.service_allowlist}
        if unit not in allowed:
            raise AuthorizationError(f"service '{unit}' is not in the server's service_allowlist")
        return unit

    async def _show(unit: str) -> dict[str, str]:
        res = await rt.executor.run(["systemctl", "show", unit, f"--property={SHOW_PROPS}"])
        res = ensure_ok(res, "systemctl show")
        props = dict(line.split("=", 1) for line in res.stdout.splitlines() if "=" in line)
        if props.get("LoadState") == "not-found":
            raise ToolFailure("not_found", f"service '{unit}' does not exist")
        return props

    @mcp.tool(name="app_list_services", annotations=READ_ONLY)
    @rt.guarded("app_list_services", scope="read", adapter=ADAPTER)
    async def app_list_services(
        name_contains: str | None = None,
        only_failed: bool = False,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
    ) -> dict[str, Any]:
        """List systemd services with their state. Filter by name or show only failed ones."""
        argv = ["systemctl", "list-units", "--type=service", "--all", "--no-legend", "--no-pager"]
        argv.append("--plain")
        if only_failed:
            argv.append("--state=failed")
        res = ensure_ok(await rt.executor.run(argv), "systemctl list-units")
        rows = []
        for line in res.stdout.splitlines():
            parts = line.split(None, 4)
            if len(parts) < 4:
                continue
            if name_contains and name_contains.lower() not in parts[0].lower():
                continue
            rows.append(
                {
                    "unit": parts[0],
                    "load": parts[1],
                    "active": parts[2],
                    "sub": parts[3],
                    "description": parts[4] if len(parts) > 4 else "",
                }
            )
        return {
            "services": rows[:limit],
            "total_matching": len(rows),
            "truncated": len(rows) > limit,
        }

    @mcp.tool(name="app_status", annotations=READ_ONLY)
    @rt.guarded("app_status", scope="read", adapter=ADAPTER)
    async def app_status(service: str) -> dict[str, str]:
        """Show the state of one service: active state, main PID, restart count and start time."""
        return await _show(_unit(service))

    @mcp.tool(name="app_logs", annotations=READ_ONLY)
    @rt.guarded("app_logs", scope="read", adapter=ADAPTER)
    async def app_logs(
        service: str, lines: Annotated[int, Field(ge=1, le=1000)] = 100
    ) -> dict[str, Any]:
        """Return the last journal lines of a service. Secrets are redacted."""
        unit = _unit(service)
        argv = ["journalctl", "-u", unit, "-n", str(lines), "--no-pager", "-o", "short-iso"]
        res = ensure_ok(await rt.executor.run(argv), "journalctl")
        return {"service": unit, "logs": clip(hostfs.redact_text(res.stdout), 20000)}

    async def _action(action: str, service: str, dry_run: bool, confirm: bool) -> dict[str, Any]:
        unit = _allowed(service)
        require_confirm(dry_run, confirm)
        before = await _show(unit)
        if dry_run:
            return {
                "dry_run": True,
                "service": unit,
                "current_state": before.get("ActiveState"),
                "would_run": f"systemctl {action} {unit}",
            }
        async with rt.lock(ADAPTER):
            ensure_ok(
                await rt.executor.run(["systemctl", action, unit], sudo=True), f"systemctl {action}"
            )
            after = await _show(unit)
        return {
            "dry_run": False,
            "service": unit,
            "state_before": before.get("ActiveState"),
            "state_after": after.get("ActiveState"),
        }

    @mcp.tool(name="app_start", annotations=CHANGES_STATE)
    @rt.guarded("app_start", scope="write", adapter=ADAPTER, mutating=True)
    async def app_start(
        service: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Start a service. It must be in the server's service_allowlist. Dry run by default."""
        return await _action("start", service, dry_run, confirm)

    @mcp.tool(name="app_stop", annotations=CHANGES_STATE)
    @rt.guarded("app_stop", scope="write", adapter=ADAPTER, mutating=True)
    async def app_stop(service: str, dry_run: bool = True, confirm: bool = False) -> dict[str, Any]:
        """Stop a service. It must be in the server's service_allowlist. Dry run by default."""
        return await _action("stop", service, dry_run, confirm)

    @mcp.tool(name="app_restart", annotations=CHANGES_STATE)
    @rt.guarded("app_restart", scope="write", adapter=ADAPTER, mutating=True)
    async def app_restart(
        service: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Restart a service. It must be in the server's service_allowlist. Dry run by default."""
        return await _action("restart", service, dry_run, confirm)
