from collections.abc import Callable

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from oci_mcp.runtime import Runtime
from oci_mcp.server import build_server
from tests.conftest import call
from tests.fakes import FakeExecutor

SHOW = """Package: curl
Version: 7.88.1
Architecture: amd64
Depends: libc6, libcurl4
Description: command line tool for transferring data
 More text here.
Homepage: https://curl.se
"""


@pytest.fixture
def apt_rt(make_rt: Callable[..., Runtime]) -> Runtime:
    return make_rt(package_allowlist=frozenset({"curl", "htop"}))


async def test_search(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["apt-cache", "search"], stdout="curl - transfer tool\nhtop - process viewer\n")
    as_user({"read"})
    out = await call(build_server(apt_rt), "apt_search", query="curl htop", limit=1)
    assert out["results"] == [{"package": "curl", "summary": "transfer tool"}]
    assert out["truncated"] is True
    assert executor.commands()[0] == ("apt-cache", "search", "curl", "htop")


@pytest.mark.parametrize("query", ["a; rm -rf /", "$(id)", "x" * 101, ""])
async def test_search_rejects_unsafe_query(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object], query: str
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="invalid"):
        await call(build_server(apt_rt), "apt_search", query=query)
    assert executor.calls == []


async def test_show_parses_fields(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["apt-cache", "show"], stdout=SHOW)
    as_user({"read"})
    out = await call(build_server(apt_rt), "apt_show", package="curl")
    assert out["Version"] == "7.88.1" and out["Description"].startswith("command line")
    assert "More text here." not in str(out)


async def test_show_rejects_option_injection(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="invalid package name"):
        await call(build_server(apt_rt), "apt_show", package="-o APT::Update::Pre-Invoke::=x")
    assert executor.calls == []


async def test_list_installed_filters(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["dpkg-query", "-W"], stdout="curl\t7.88\tii \nhtop\t3.2\tii \nold\t1.0\trc \n")
    as_user({"read"})
    out = await call(build_server(apt_rt), "apt_list_installed", name_contains="CUR")
    assert out["packages"] == [{"package": "curl", "version": "7.88"}]
    out = await call(build_server(apt_rt), "apt_list_installed")
    assert out["total_matching"] == 2


async def test_install_defaults_to_dry_run_without_sudo(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["apt-get", "-s"], stdout="Inst curl (7.88 Debian)")
    as_user({"write"})
    out = await call(build_server(apt_rt), "apt_install", package="curl")
    assert out["dry_run"] is True and "Inst curl" in out["plan"]
    assert executor.calls == [(("apt-get", "-s", "install", "-y", "curl"), False)]


async def test_real_install_requires_confirm(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    with pytest.raises(ToolError, match="confirm=true"):
        await call(build_server(apt_rt), "apt_install", package="curl", dry_run=False)
    assert executor.calls == []


async def test_real_install_uses_sudo_and_verifies(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["apt-get", "install"], stdout="Setting up curl")
    executor.on(["dpkg-query"], stdout="install ok installed")
    as_user({"write"})
    out = await call(
        build_server(apt_rt), "apt_install", package="curl", dry_run=False, confirm=True
    )
    assert out["now_installed"] is True
    assert executor.calls[0] == (("apt-get", "install", "-y", "curl"), True)


async def test_remove_uses_remove_not_purge(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["dpkg-query"], stdout="unknown ok not-installed")
    as_user({"write"})
    out = await call(
        build_server(apt_rt), "apt_remove", package="htop", dry_run=False, confirm=True
    )
    assert out["now_installed"] is False
    assert executor.calls[0] == (("apt-get", "remove", "-y", "htop"), True)


async def test_package_not_in_allowlist_refused(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"admin"})
    with pytest.raises(ToolError, match="not in the server's package_allowlist"):
        await call(build_server(apt_rt), "apt_install", package="nmap", dry_run=False, confirm=True)
    assert executor.calls == []


async def test_empty_allowlist_denies_everything(
    rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"admin"})
    with pytest.raises(ToolError, match="package_allowlist"):
        await call(build_server(rt), "apt_install", package="curl")


async def test_read_scope_cannot_install(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="lacks the 'write' scope"):
        await call(build_server(apt_rt), "apt_install", package="curl")
    assert executor.calls == []


async def test_read_only_server_blocks_install(
    make_rt: Callable[..., Runtime], executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    rt = make_rt(read_only=True, package_allowlist=frozenset({"curl"}))
    as_user({"admin"})
    with pytest.raises(ToolError, match="read-only"):
        await call(build_server(rt), "apt_install", package="curl")


async def test_apt_failure_is_reported(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["apt-get", "install"], stderr="E: Unable to locate package", returncode=100)
    as_user({"write"})
    with pytest.raises(ToolError, match="Unable to locate package"):
        await call(build_server(apt_rt), "apt_install", package="curl", dry_run=False, confirm=True)


async def test_sudo_not_added_by_fake_but_flagged(
    apt_rt: Runtime, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    """The executor, not the tool, prepends sudo. Tools only pass sudo=True."""
    executor.on(["dpkg-query"], stdout="install ok installed")
    as_user({"write"})
    await call(build_server(apt_rt), "apt_install", package="curl", dry_run=False, confirm=True)
    assert all(c[0][0] != "sudo" for c in executor.calls)
