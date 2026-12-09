"""Kubernetes adapter (kubectl): inspect pods and deployments, start, scale and restart."""

import re
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from oci_mcp.adapters.common import (
    check_name,
    clip,
    parse_json,
    registry_of,
    require_confirm,
)
from oci_mcp.errors import AuthorizationError
from oci_mcp.executor import ensure_ok
from oci_mcp.runtime import Runtime

ADAPTER = "k8s"
READ_ONLY = ToolAnnotations(read_only_hint=True)
CHANGES_STATE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
NAME_RE = re.compile(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?")
IMAGE_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._\-/:@]{0,254}")


def _pod_row(item: dict[str, Any]) -> dict[str, Any]:
    statuses = item.get("status", {}).get("containerStatuses", [])
    return {
        "name": item["metadata"]["name"],
        "namespace": item["metadata"]["namespace"],
        "phase": item.get("status", {}).get("phase"),
        "ready": f"{sum(1 for s in statuses if s.get('ready'))}/{len(statuses)}",
        "restarts": sum(s.get("restartCount", 0) for s in statuses),
        "node": item.get("spec", {}).get("nodeName"),
        "created": item["metadata"].get("creationTimestamp"),
    }


def register(mcp: MCPServer, rt: Runtime) -> None:
    async def _kubectl(argv: list[str], what: str) -> Any:
        return ensure_ok(await rt.executor.run(["kubectl", *argv]), what)

    def _ns(namespace: str) -> str:
        return check_name(namespace, NAME_RE, "namespace")

    def _writable_ns(namespace: str) -> str:
        _ns(namespace)
        if namespace not in rt.settings.k8s_namespace_allowlist:
            raise AuthorizationError(
                f"namespace '{namespace}' is not in the server's k8s_namespace_allowlist"
            )
        return namespace

    @mcp.tool(name="k8s_list_pods", annotations=READ_ONLY)
    @rt.guarded("k8s_list_pods", scope="read", adapter=ADAPTER)
    async def k8s_list_pods(namespace: str = "default") -> list[dict[str, Any]]:
        """List pods in a namespace with phase, ready count, restarts and node."""
        res = await _kubectl(
            ["get", "pods", "-n", _ns(namespace), "-o", "json"], "kubectl get pods"
        )
        return [_pod_row(i) for i in parse_json(res, "kubectl get pods").get("items", [])]

    @mcp.tool(name="k8s_list_deployments", annotations=READ_ONLY)
    @rt.guarded("k8s_list_deployments", scope="read", adapter=ADAPTER)
    async def k8s_list_deployments(namespace: str = "default") -> list[dict[str, Any]]:
        """List deployments in a namespace with desired and ready replicas."""
        res = await _kubectl(
            ["get", "deployments", "-n", _ns(namespace), "-o", "json"], "kubectl get deployments"
        )
        return [
            {
                "name": i["metadata"]["name"],
                "desired": i.get("spec", {}).get("replicas", 0),
                "ready": i.get("status", {}).get("readyReplicas", 0),
                "available": i.get("status", {}).get("availableReplicas", 0),
            }
            for i in parse_json(res, "kubectl get deployments").get("items", [])
        ]

    @mcp.tool(name="k8s_pod_logs", annotations=READ_ONLY)
    @rt.guarded("k8s_pod_logs", scope="read", adapter=ADAPTER)
    async def k8s_pod_logs(
        pod: str, namespace: str = "default", tail: Annotated[int, Field(ge=1, le=1000)] = 100
    ) -> dict[str, Any]:
        """Return the last lines of a pod's logs."""
        check_name(pod, NAME_RE, "pod name")
        res = await _kubectl(["logs", pod, "-n", _ns(namespace), f"--tail={tail}"], "kubectl logs")
        return {"pod": pod, "logs": clip(res.stdout, 20000)}

    @mcp.tool(name="k8s_describe_pod", annotations=READ_ONLY)
    @rt.guarded("k8s_describe_pod", scope="read", adapter=ADAPTER)
    async def k8s_describe_pod(pod: str, namespace: str = "default") -> dict[str, Any]:
        """Describe a pod (status, events, restarts). Use it to find out why a pod fails."""
        check_name(pod, NAME_RE, "pod name")
        res = await _kubectl(["describe", "pod", pod, "-n", _ns(namespace)], "kubectl describe")
        return {"pod": pod, "description": clip(res.stdout, 12000)}

    async def _change(
        argv: list[str], what: str, dry_run: bool, confirm: bool, dry_flag: list[str]
    ) -> dict[str, Any]:
        require_confirm(dry_run, confirm)
        async with rt.lock(ADAPTER):
            res = await _kubectl(argv + (dry_flag if dry_run else []), what)
        return {"dry_run": dry_run, "output": clip(res.stdout)}

    @mcp.tool(name="k8s_run_pod", annotations=CHANGES_STATE)
    @rt.guarded("k8s_run_pod", scope="write", adapter=ADAPTER, mutating=True)
    async def k8s_run_pod(
        name: str, image: str, namespace: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Start a pod from an image (no custom command, never privileged). The namespace must
        be in k8s_namespace_allowlist and the image registry in registry_allowlist. Dry run by
        default. For a real start set dry_run=false and confirm=true."""
        check_name(name, NAME_RE, "pod name")
        _writable_ns(namespace)
        check_name(image, IMAGE_RE, "image reference")
        if registry_of(image) not in rt.settings.registry_allowlist:
            raise AuthorizationError(
                f"registry '{registry_of(image)}' is not in the server's registry_allowlist"
            )
        argv = ["run", name, f"--image={image}", "--restart=Never", "-n", namespace]
        return await _change(argv, "kubectl run", dry_run, confirm, ["--dry-run=server"])

    @mcp.tool(name="k8s_scale_deployment", annotations=CHANGES_STATE)
    @rt.guarded("k8s_scale_deployment", scope="write", adapter=ADAPTER, mutating=True)
    async def k8s_scale_deployment(
        name: str,
        namespace: str,
        replicas: Annotated[int, Field(ge=0, le=50)],
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Scale a deployment. Scaling from 0 starts pods, scaling to 0 stops them. The namespace
        must be in k8s_namespace_allowlist. Dry run by default."""
        check_name(name, NAME_RE, "deployment name")
        _writable_ns(namespace)
        argv = ["scale", f"deployment/{name}", f"--replicas={replicas}", "-n", namespace]
        return await _change(argv, "kubectl scale", dry_run, confirm, ["--dry-run=server"])

    @mcp.tool(name="k8s_restart_deployment", annotations=CHANGES_STATE)
    @rt.guarded("k8s_restart_deployment", scope="write", adapter=ADAPTER, mutating=True)
    async def k8s_restart_deployment(
        name: str, namespace: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Rolling restart of a deployment. The namespace must be in k8s_namespace_allowlist.
        Dry run by default."""
        check_name(name, NAME_RE, "deployment name")
        _writable_ns(namespace)
        argv = ["rollout", "restart", f"deployment/{name}", "-n", namespace]
        return await _change(
            argv, "kubectl rollout restart", dry_run, confirm, ["--dry-run=server"]
        )

    @mcp.tool(name="k8s_delete_pod", annotations=CHANGES_STATE)
    @rt.guarded("k8s_delete_pod", scope="write", adapter=ADAPTER, mutating=True)
    async def k8s_delete_pod(
        pod: str, namespace: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Delete one pod. Its controller recreates it if it has one. The namespace must be in
        k8s_namespace_allowlist. Dry run by default."""
        check_name(pod, NAME_RE, "pod name")
        _writable_ns(namespace)
        argv = ["delete", "pod", pod, "-n", namespace]
        return await _change(argv, "kubectl delete pod", dry_run, confirm, ["--dry-run=server"])
