"""apt adapter: search and inspect packages, and install or remove allowlisted ones."""

import re
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from oci_mcp.adapters.common import check_name, clip, require_confirm
from oci_mcp.errors import AuthorizationError
from oci_mcp.executor import ensure_ok
from oci_mcp.runtime import Runtime

ADAPTER = "apt"
READ_ONLY = ToolAnnotations(read_only_hint=True)
CHANGES_STATE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9+.\-]{0,99}")
QUERY_RE = re.compile(r"[A-Za-z0-9+.\-_ ]{1,100}")
SHOW_FIELDS = ("Package", "Version", "Architecture", "Installed-Size", "Depends", "Homepage")
INSTALL_TIMEOUT = 600.0


def _parse_show(text: str) -> dict[str, str]:
    info: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith(" ") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        if key in SHOW_FIELDS and key not in info:
            info[key] = value.strip()
        elif key == "Description" and "Description" not in info:
            info["Description"] = value.strip()
    return info


def register(mcp: MCPServer, rt: Runtime) -> None:
    async def _run(argv: list[str], what: str, *, sudo: bool = False, timeout: float | None = None):  # type: ignore[no-untyped-def]
        return ensure_ok(await rt.executor.run(argv, sudo=sudo, timeout=timeout), what)

    def _allowed(name: str) -> str:
        check_name(name, PACKAGE_RE, "package name")
        if name not in rt.settings.package_allowlist:
            raise AuthorizationError(f"package '{name}' is not in the server's package_allowlist")
        return name

    @mcp.tool(name="apt_search", annotations=READ_ONLY)
    @rt.guarded("apt_search", scope="read", adapter=ADAPTER)
    async def apt_search(
        query: str, limit: Annotated[int, Field(ge=1, le=200)] = 50
    ) -> dict[str, Any]:
        """Search available packages by name or description. Returns package and summary."""
        check_name(query, QUERY_RE, "query")
        res = await _run(["apt-cache", "search", *query.split()], "apt-cache search")
        lines = res.stdout.splitlines()
        found = []
        for line in lines[:limit]:
            name, _, summary = line.partition(" - ")
            found.append({"package": name, "summary": summary})
        return {"query": query, "results": found, "truncated": len(lines) > limit}

    @mcp.tool(name="apt_show", annotations=READ_ONLY)
    @rt.guarded("apt_show", scope="read", adapter=ADAPTER)
    async def apt_show(package: str) -> dict[str, str]:
        """Show details of one package: version, description, dependencies and size."""
        check_name(package, PACKAGE_RE, "package name")
        res = await _run(["apt-cache", "show", package], "apt-cache show")
        return _parse_show(res.stdout)

    @mcp.tool(name="apt_list_installed", annotations=READ_ONLY)
    @rt.guarded("apt_list_installed", scope="read", adapter=ADAPTER)
    async def apt_list_installed(
        name_contains: str | None = None, limit: Annotated[int, Field(ge=1, le=1000)] = 200
    ) -> dict[str, Any]:
        """List installed packages with versions. `name_contains` filters by substring."""
        res = await _run(
            ["dpkg-query", "-W", "-f=${Package}\t${Version}\t${db:Status-Abbrev}\n"],
            "dpkg-query",
        )
        rows = []
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 3 or not parts[2].startswith("ii"):
                continue
            if name_contains and name_contains.lower() not in parts[0].lower():
                continue
            rows.append({"package": parts[0], "version": parts[1]})
        return {
            "packages": rows[:limit],
            "total_matching": len(rows),
            "truncated": len(rows) > limit,
        }

    @mcp.tool(name="apt_list_upgradable", annotations=READ_ONLY)
    @rt.guarded("apt_list_upgradable", scope="read", adapter=ADAPTER)
    async def apt_list_upgradable() -> list[dict[str, str]]:
        """List installed packages that have a newer version available (from the local cache)."""
        res = await _run(["apt", "list", "--upgradable"], "apt list")
        out = []
        for line in res.stdout.splitlines():
            if "/" not in line or line.startswith("Listing"):
                continue
            name, _, rest = line.partition("/")
            out.append({"package": name, "detail": rest})
        return out

    async def _change(action: str, package: str, dry_run: bool, confirm: bool) -> dict[str, Any]:
        _allowed(package)
        require_confirm(dry_run, confirm)
        async with rt.lock(ADAPTER):
            if dry_run:
                argv = ["apt-get", "-s", action, "-y", package]
                res = await _run(argv, f"apt-get {action} (dry run)")
                return {"dry_run": True, "package": package, "plan": clip(res.stdout)}
            argv = ["apt-get", action, "-y", package]
            res = await _run(argv, f"apt-get {action}", sudo=True, timeout=INSTALL_TIMEOUT)
            check = await rt.executor.run(["dpkg-query", "-W", "-f=${Status}", package])
            installed = check.ok and "install ok installed" in check.stdout
            return {
                "dry_run": False,
                "package": package,
                "now_installed": installed,
                "output_tail": clip(res.stdout[-1500:], 1500),
            }

    @mcp.tool(name="apt_install", annotations=CHANGES_STATE)
    @rt.guarded("apt_install", scope="write", adapter=ADAPTER, mutating=True)
    async def apt_install(
        package: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Install one package. The package must be in the server's allowlist. Runs a dry run
        by default and shows what would change. For a real install set dry_run=false and
        confirm=true."""
        return await _change("install", package, dry_run, confirm)

    @mcp.tool(name="apt_remove", annotations=CHANGES_STATE)
    @rt.guarded("apt_remove", scope="write", adapter=ADAPTER, mutating=True)
    async def apt_remove(
        package: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Remove one package (configuration files are kept). The package must be in the
        server's allowlist. Dry run by default. For a real removal set dry_run=false and
        confirm=true."""
        return await _change("remove", package, dry_run, confirm)
