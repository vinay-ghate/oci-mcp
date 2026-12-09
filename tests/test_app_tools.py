from collections.abc import Callable

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from oci_mcp.runtime import Runtime
from oci_mcp.server import build_server
from tests.conftest import call
from tests.fakes import FakeExecutor

SHOW = (
    "Description=Nginx\nLoadState=loaded\nActiveState=active\n"
    "SubState=running\nMainPID=42\nNRestarts=0\n"
)
UNITS = (
    "nginx.service loaded active running A high performance web server\n"
    "cron.service loaded active running Regular background program processing\n"
    "broken.service loaded failed failed Broken thing\n"
)


@pytest.fixture
def art(make_rt: Callable[..., Runtime]) -> Runtime:
    return make_rt(service_allowlist=frozenset({"nginx", "app.service"}))


async def test_list_services_filters(
    art: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["systemctl", "list-units"], stdout=UNITS)
    as_user({"read"})
    mcp = build_server(art)
    out = await call(mcp, "app_list_services", name_contains="NGI")
    assert [s["unit"] for s in out["services"]] == ["nginx.service"]
    assert out["services"][0]["description"] == "A high performance web server"
    await call(mcp, "app_list_services", only_failed=True)
    assert "--state=failed" in executor.commands()[1]


async def test_status(art: Runtime, executor: FakeExecutor, as_user: Callable[..., object]) -> None:
    executor.on(["systemctl", "show"], stdout=SHOW)
    as_user({"read"})
    out = await call(build_server(art), "app_status", service="nginx")
    assert out["ActiveState"] == "active" and out["MainPID"] == "42"
    assert executor.commands()[0][2] == "nginx.service"


async def test_status_unknown_service(
    art: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["systemctl", "show"], stdout="LoadState=not-found\nActiveState=inactive\n")
    as_user({"read"})
    with pytest.raises(ToolError, match="does not exist"):
        await call(build_server(art), "app_status", service="ghost")


@pytest.mark.parametrize("name", ["-all", "a b", "x;reboot", "$(id)", "", "a" * 101])
async def test_service_name_validated(
    art: Runtime, executor: FakeExecutor, as_user: Callable[..., object], name: str
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="invalid service name"):
        await call(build_server(art), "app_status", service=name)
    assert executor.calls == []


async def test_logs_are_redacted(
    art: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["journalctl"], stdout="started\nlogin password=hunter2 ok\n")
    as_user({"read"})
    out = await call(build_server(art), "app_logs", service="nginx", lines=20)
    assert "hunter2" not in out["logs"] and "started" in out["logs"]
    assert executor.commands()[0][:4] == ("journalctl", "-u", "nginx.service", "-n")


async def test_restart_dry_run_then_real(
    art: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["systemctl", "show"], stdout=SHOW)
    as_user({"write"})
    mcp = build_server(art)
    out = await call(mcp, "app_restart", service="nginx")
    assert out["dry_run"] is True and out["would_run"] == "systemctl restart nginx.service"
    assert all(not sudo for _, sudo in executor.calls)

    with pytest.raises(ToolError, match="confirm=true"):
        await call(mcp, "app_restart", service="nginx", dry_run=False)
    out = await call(mcp, "app_restart", service="nginx", dry_run=False, confirm=True)
    assert out["state_after"] == "active"
    assert (("systemctl", "restart", "nginx.service"), True) in executor.calls


async def test_service_not_in_allowlist(
    art: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"admin"})
    with pytest.raises(ToolError, match="service_allowlist"):
        await call(build_server(art), "app_stop", service="ssh", dry_run=False, confirm=True)
    assert executor.calls == []


async def test_allowlist_entry_with_suffix(
    art: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["systemctl", "show"], stdout=SHOW)
    as_user({"write"})
    out = await call(build_server(art), "app_start", service="app")
    assert out["service"] == "app.service"


async def test_systemctl_failure_reported(
    art: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["systemctl", "show"], stdout=SHOW)
    executor.on(["systemctl", "restart"], stderr="Job failed", returncode=1)
    as_user({"write"})
    with pytest.raises(ToolError, match="Job failed"):
        await call(build_server(art), "app_restart", service="nginx", dry_run=False, confirm=True)


async def test_read_scope_cannot_control(
    art: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="lacks the 'write' scope"):
        await call(build_server(art), "app_restart", service="nginx")
    assert executor.calls == []
