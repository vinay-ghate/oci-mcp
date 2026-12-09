import json
from collections.abc import Callable

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from oci_mcp.adapters.common import registry_of
from oci_mcp.runtime import Runtime
from oci_mcp.server import build_server
from tests.conftest import call
from tests.fakes import FakeExecutor


@pytest.fixture
def rt2(make_rt: Callable[..., Runtime]) -> Runtime:
    return make_rt(
        registry_allowlist=frozenset({"docker.io", "ghcr.io"}),
        k8s_namespace_allowlist=frozenset({"apps"}),
    )


@pytest.mark.parametrize(
    ("image", "registry"),
    [
        ("nginx", "docker.io"),
        ("library/nginx:1.25", "docker.io"),
        ("ghcr.io/org/app:1", "ghcr.io"),
        ("localhost/app", "localhost"),
        ("registry.example.com:5000/app", "registry.example.com:5000"),
    ],
)
def test_registry_of(image: str, registry: str) -> None:
    assert registry_of(image) == registry


# ---- docker ----


async def test_docker_list_images(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    row = {"Repository": "nginx", "Tag": "1.25", "ID": "abc", "Size": "190MB", "CreatedSince": "2w"}
    executor.on(["docker", "images"], stdout=json.dumps(row) + "\n")
    as_user({"read"})
    out = await call(build_server(rt2), "docker_list_images")
    assert out == [
        {"repository": "nginx", "tag": "1.25", "id": "abc", "size": "190MB", "created": "2w"}
    ]
    assert executor.calls[0][1] is False  # docker does not use sudo


async def test_docker_list_containers_all_flag(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    await call(build_server(rt2), "docker_list_containers", all_containers=True)
    assert executor.commands()[0] == ("docker", "ps", "-a", "--format", "{{json .}}")


async def test_docker_malformed_output(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["docker", "images"], stdout="not json\n")
    as_user({"read"})
    with pytest.raises(ToolError, match="unexpected output"):
        await call(build_server(rt2), "docker_list_images")


async def test_docker_not_installed(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["docker"], returncode=127)
    as_user({"read"})
    with pytest.raises(ToolError, match="not_installed"):
        await call(build_server(rt2), "docker_list_images")


async def test_docker_logs_rejects_injection(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="invalid container name"):
        await call(build_server(rt2), "docker_container_logs", container="--privileged")
    assert executor.calls == []


async def test_docker_pull_dry_run_and_confirm(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    mcp = build_server(rt2)
    out = await call(mcp, "docker_pull", image="ghcr.io/org/app:1")
    assert out["dry_run"] is True and executor.calls == []
    with pytest.raises(ToolError, match="confirm=true"):
        await call(mcp, "docker_pull", image="ghcr.io/org/app:1", dry_run=False)
    out = await call(mcp, "docker_pull", image="ghcr.io/org/app:1", dry_run=False, confirm=True)
    assert out["dry_run"] is False
    assert executor.commands() == [("docker", "pull", "ghcr.io/org/app:1")]


async def test_docker_pull_blocked_registry(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"admin"})
    with pytest.raises(ToolError, match="registry_allowlist"):
        await call(build_server(rt2), "docker_pull", image="evil.io/x", dry_run=False, confirm=True)
    assert executor.calls == []


async def test_docker_remove_image_never_forced(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    await call(build_server(rt2), "docker_remove_image", image="nginx", dry_run=False, confirm=True)
    assert executor.commands() == [("docker", "rmi", "nginx")]


async def test_docker_start_stop(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    mcp = build_server(rt2)
    out = await call(mcp, "docker_stop_container", container="web", dry_run=False, confirm=True)
    assert out == {"dry_run": False, "stopped": "web"}
    out = await call(mcp, "docker_start_container", container="web", dry_run=False, confirm=True)
    assert out == {"dry_run": False, "started": "web"}
    assert executor.commands() == [("docker", "stop", "web"), ("docker", "start", "web")]


async def test_docker_read_scope_cannot_change(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="lacks the 'write' scope"):
        await call(build_server(rt2), "docker_stop_container", container="web", confirm=True)


# ---- k8s ----

PODS = {
    "items": [
        {
            "metadata": {
                "name": "web-1",
                "namespace": "apps",
                "creationTimestamp": "2026-01-01T00:00:00Z",
            },
            "spec": {"nodeName": "n1"},
            "status": {
                "phase": "Running",
                "containerStatuses": [
                    {"ready": True, "restartCount": 2},
                    {"ready": False, "restartCount": 1},
                ],
            },
        }
    ]
}


async def test_k8s_list_pods(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["kubectl", "get", "pods"], stdout=json.dumps(PODS))
    as_user({"read"})
    out = await call(build_server(rt2), "k8s_list_pods", namespace="apps")
    assert out[0]["name"] == "web-1" and out[0]["ready"] == "1/2" and out[0]["restarts"] == 3
    assert executor.commands()[0] == ("kubectl", "get", "pods", "-n", "apps", "-o", "json")


async def test_k8s_rejects_bad_namespace(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="invalid namespace"):
        await call(build_server(rt2), "k8s_list_pods", namespace="--all-namespaces")
    assert executor.calls == []


async def test_k8s_truncated_json_is_an_error(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["kubectl", "get", "pods"], stdout="{")
    as_user({"read"})
    with pytest.raises(ToolError, match="valid JSON"):
        await call(build_server(rt2), "k8s_list_pods")


async def test_k8s_scale_dry_run_uses_server_dry_run(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    out = await call(
        build_server(rt2), "k8s_scale_deployment", name="web", namespace="apps", replicas=3
    )
    assert out["dry_run"] is True
    assert executor.commands() == [
        ("kubectl", "scale", "deployment/web", "--replicas=3", "-n", "apps", "--dry-run=server")
    ]


async def test_k8s_scale_real_requires_confirm(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    mcp = build_server(rt2)
    with pytest.raises(ToolError, match="confirm=true"):
        await call(
            mcp, "k8s_scale_deployment", name="web", namespace="apps", replicas=1, dry_run=False
        )
    await call(
        mcp,
        "k8s_scale_deployment",
        name="web",
        namespace="apps",
        replicas=1,
        dry_run=False,
        confirm=True,
    )
    assert executor.commands() == [
        ("kubectl", "scale", "deployment/web", "--replicas=1", "-n", "apps")
    ]


async def test_k8s_namespace_not_allowlisted(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"admin"})
    with pytest.raises(ToolError, match="k8s_namespace_allowlist"):
        await call(
            build_server(rt2),
            "k8s_delete_pod",
            pod="web-1",
            namespace="kube-system",
            dry_run=False,
            confirm=True,
        )
    assert executor.calls == []


async def test_k8s_replica_bounds(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    with pytest.raises(ToolError):
        await call(
            build_server(rt2), "k8s_scale_deployment", name="w", namespace="apps", replicas=500
        )


async def test_k8s_run_pod_checks_registry_and_namespace(
    rt2: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    mcp = build_server(rt2)
    with pytest.raises(ToolError, match="registry_allowlist"):
        await call(mcp, "k8s_run_pod", name="x", image="evil.io/x", namespace="apps")
    out = await call(mcp, "k8s_run_pod", name="x", image="nginx:1.25", namespace="apps")
    assert out["dry_run"] is True
    assert executor.commands() == [
        (
            "kubectl",
            "run",
            "x",
            "--image=nginx:1.25",
            "--restart=Never",
            "-n",
            "apps",
            "--dry-run=server",
        )
    ]


async def test_k8s_read_only_server_blocks_changes(
    make_rt: Callable[..., Runtime], executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    rt = make_rt(read_only=True, k8s_namespace_allowlist=frozenset({"apps"}))
    as_user({"admin"})
    with pytest.raises(ToolError, match="read-only"):
        await call(build_server(rt), "k8s_restart_deployment", name="web", namespace="apps")
    assert executor.calls == []
