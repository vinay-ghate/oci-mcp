"""Host tools: disk usage, folders, search and system info. All read-only and path-checked."""

import asyncio
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from oci_mcp import hostfs
from oci_mcp.principal import resolve_allowed
from oci_mcp.runtime import Runtime, require_principal

READ_ONLY = ToolAnnotations(read_only_hint=True)
ADAPTER = "host"


def register(mcp: MCPServer, rt: Runtime) -> None:
    @mcp.tool(name="host_disk_usage", annotations=READ_ONLY)
    @rt.guarded("host_disk_usage", scope="read", adapter=ADAPTER)
    async def host_disk_usage(path: str) -> dict[str, Any]:
        """Show total, used and free space of the filesystem that holds `path` (absolute path
        inside your allowed folders)."""
        resolved = resolve_allowed(require_principal(), path)
        return await asyncio.to_thread(hostfs.disk_usage, resolved)

    @mcp.tool(name="host_list_mounts", annotations=READ_ONLY)
    @rt.guarded("host_list_mounts", scope="read", adapter=ADAPTER)
    async def host_list_mounts() -> list[dict[str, Any]]:
        """List mounted filesystems (real disks only) with their usage. Linux only."""
        return await asyncio.to_thread(hostfs.list_mounts)

    @mcp.tool(name="host_list_directory", annotations=READ_ONLY)
    @rt.guarded("host_list_directory", scope="read", adapter=ADAPTER)
    async def host_list_directory(
        path: str, limit: Annotated[int, Field(ge=1, le=1000)] = 200
    ) -> dict[str, Any]:
        """List the entries of a folder (name, type, size, modified time), sorted by name."""
        resolved = resolve_allowed(require_principal(), path)
        return await asyncio.to_thread(hostfs.list_directory, resolved, limit)

    @mcp.tool(name="host_dir_size", annotations=READ_ONLY)
    @rt.guarded("host_dir_size", scope="read", adapter=ADAPTER)
    async def host_dir_size(
        path: str,
        top_n: Annotated[int, Field(ge=1, le=100)] = 10,
        max_files: Annotated[int, Field(ge=1, le=500000)] = 200000,
    ) -> dict[str, Any]:
        """Total size of a folder and its largest immediate children. Use it to find what is
        using disk space. Stops after `max_files` files and sets truncated=true."""
        resolved = resolve_allowed(require_principal(), path)
        return await asyncio.to_thread(hostfs.dir_size, resolved, top_n, max_files)

    @mcp.tool(name="host_search_files", annotations=READ_ONLY)
    @rt.guarded("host_search_files", scope="read", adapter=ADAPTER)
    async def host_search_files(
        path: str,
        pattern: Annotated[str, Field(min_length=1, max_length=200)],
        max_depth: Annotated[int, Field(ge=0, le=20)] = 8,
        limit: Annotated[int, Field(ge=1, le=1000)] = 100,
    ) -> dict[str, Any]:
        """Find files and folders by name under `path`. `pattern` is a case-insensitive glob
        such as '*.conf' or 'nginx*'."""
        resolved = resolve_allowed(require_principal(), path)
        return await asyncio.to_thread(hostfs.search_files, resolved, pattern, max_depth, limit)

    @mcp.tool(name="host_search_content", annotations=READ_ONLY)
    @rt.guarded("host_search_content", scope="read", adapter=ADAPTER)
    async def host_search_content(
        path: str,
        text: Annotated[str, Field(min_length=1, max_length=200)],
        file_glob: Annotated[str, Field(min_length=1, max_length=100)] = "*",
        limit: Annotated[int, Field(ge=1, le=500)] = 50,
        max_file_bytes: Annotated[int, Field(ge=1, le=10_000_000)] = 1_000_000,
    ) -> dict[str, Any]:
        """Search text files under `path` for a string (case-insensitive). Returns file, line
        number and a short snippet. Binary and large files are skipped. Secrets are redacted."""
        resolved = resolve_allowed(require_principal(), path)
        return await asyncio.to_thread(
            hostfs.search_content, resolved, text, file_glob, limit, max_file_bytes
        )

    @mcp.tool(name="host_read_file", annotations=READ_ONLY)
    @rt.guarded("host_read_file", scope="read", adapter=ADAPTER)
    async def host_read_file(
        path: str,
        max_bytes: Annotated[int, Field(ge=1, le=1_000_000)] = 65536,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> dict[str, Any]:
        """Read a text file (or a slice using `offset`). Binary files are refused and secrets
        such as passwords and private keys are redacted."""
        resolved = resolve_allowed(require_principal(), path)
        return await asyncio.to_thread(hostfs.read_file, resolved, max_bytes, offset)

    @mcp.tool(name="host_system_info", annotations=READ_ONLY)
    @rt.guarded("host_system_info", scope="read", adapter=ADAPTER)
    async def host_system_info() -> dict[str, Any]:
        """Hostname, OS, CPU count, load average, memory and uptime of the server."""
        return await asyncio.to_thread(hostfs.system_info)
