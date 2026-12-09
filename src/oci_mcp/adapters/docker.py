"""docker adapter: inspect images and containers, pull from allowlisted registries."""

import re
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from oci_mcp.adapters.common import (
    check_name,
    clip,
    parse_json_lines,
    registry_of,
    require_confirm,
)
from oci_mcp.errors import AuthorizationError
from oci_mcp.executor import ensure_ok
from oci_mcp.runtime import Runtime

ADAPTER = "docker"
READ_ONLY = ToolAnnotations(read_only_hint=True)
CHANGES_STATE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
IMAGE_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._\-/:@]{0,254}")
CONTAINER_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.\-]{0,127}")
JSON_FORMAT = "{{json .}}"
PULL_TIMEOUT = 600.0


def register(mcp: MCPServer, rt: Runtime) -> None:
    async def _docker(argv: list[str], what: str, timeout: float | None = None) -> Any:
        return ensure_ok(await rt.executor.run(["docker", *argv], timeout=timeout), what)

    def _allowed_image(image: str) -> str:
        check_name(image, IMAGE_RE, "image reference")
        registry = registry_of(image)
        if registry not in rt.settings.registry_allowlist:
            raise AuthorizationError(
                f"registry '{registry}' is not in the server's registry_allowlist"
            )
        return image

    @mcp.tool(name="docker_list_images", annotations=READ_ONLY)
    @rt.guarded("docker_list_images", scope="read", adapter=ADAPTER)
    async def docker_list_images() -> list[dict[str, Any]]:
        """List local Docker images with repository, tag, id, size and age."""
        res = await _docker(["images", "--format", JSON_FORMAT], "docker images")
        return [
            {
                "repository": r.get("Repository"),
                "tag": r.get("Tag"),
                "id": r.get("ID"),
                "size": r.get("Size"),
                "created": r.get("CreatedSince"),
            }
            for r in parse_json_lines(res, "docker images")
        ]

    @mcp.tool(name="docker_list_containers", annotations=READ_ONLY)
    @rt.guarded("docker_list_containers", scope="read", adapter=ADAPTER)
    async def docker_list_containers(all_containers: bool = False) -> list[dict[str, Any]]:
        """List Docker containers. Only running ones unless all_containers is true."""
        argv = ["ps", "--format", JSON_FORMAT]
        if all_containers:
            argv.insert(1, "-a")
        res = await _docker(argv, "docker ps")
        return [
            {
                "name": r.get("Names"),
                "image": r.get("Image"),
                "state": r.get("State"),
                "status": r.get("Status"),
                "ports": r.get("Ports"),
            }
            for r in parse_json_lines(res, "docker ps")
        ]

    @mcp.tool(name="docker_container_logs", annotations=READ_ONLY)
    @rt.guarded("docker_container_logs", scope="read", adapter=ADAPTER)
    async def docker_container_logs(
        container: str, tail: Annotated[int, Field(ge=1, le=1000)] = 100
    ) -> dict[str, Any]:
        """Return the last lines of a container's logs."""
        check_name(container, CONTAINER_RE, "container name")
        res = await _docker(["logs", "--tail", str(tail), container], "docker logs")
        return {"container": container, "logs": clip(res.stdout + res.stderr, 20000)}

    @mcp.tool(name="docker_pull", annotations=CHANGES_STATE)
    @rt.guarded("docker_pull", scope="write", adapter=ADAPTER, mutating=True)
    async def docker_pull(
        image: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Pull an image. Its registry must be in the server's registry_allowlist. Dry run by
        default. For a real pull set dry_run=false and confirm=true."""
        _allowed_image(image)
        require_confirm(dry_run, confirm)
        if dry_run:
            return {"dry_run": True, "would_pull": image, "registry": registry_of(image)}
        res = await _docker(["pull", image], "docker pull", PULL_TIMEOUT)
        return {"dry_run": False, "image": image, "output_tail": clip(res.stdout[-1500:], 1500)}

    @mcp.tool(name="docker_remove_image", annotations=CHANGES_STATE)
    @rt.guarded("docker_remove_image", scope="write", adapter=ADAPTER, mutating=True)
    async def docker_remove_image(
        image: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Remove a local image (never forced, so images used by containers are kept). Dry run
        by default. For a real removal set dry_run=false and confirm=true."""
        check_name(image, IMAGE_RE, "image reference")
        require_confirm(dry_run, confirm)
        if dry_run:
            await _docker(["image", "inspect", image], "docker image inspect")
            return {"dry_run": True, "would_remove": image}
        async with rt.lock(ADAPTER):
            res = await _docker(["rmi", image], "docker rmi")
        return {"dry_run": False, "removed": image, "output": clip(res.stdout)}

    async def _container_action(
        action: str, container: str, dry_run: bool, confirm: bool
    ) -> dict[str, Any]:
        check_name(container, CONTAINER_RE, "container name")
        require_confirm(dry_run, confirm)
        if dry_run:
            await _docker(["container", "inspect", container], "docker container inspect")
            return {"dry_run": True, f"would_{action}": container}
        async with rt.lock(ADAPTER):
            await _docker([action, container], f"docker {action}")
        return {"dry_run": False, action + ("ped" if action == "stop" else "ed"): container}

    @mcp.tool(name="docker_start_container", annotations=CHANGES_STATE)
    @rt.guarded("docker_start_container", scope="write", adapter=ADAPTER, mutating=True)
    async def docker_start_container(
        container: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Start an existing stopped container. Dry run by default."""
        return await _container_action("start", container, dry_run, confirm)

    @mcp.tool(name="docker_stop_container", annotations=CHANGES_STATE)
    @rt.guarded("docker_stop_container", scope="write", adapter=ADAPTER, mutating=True)
    async def docker_stop_container(
        container: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Stop a running container. Dry run by default."""
        return await _container_action("stop", container, dry_run, confirm)
