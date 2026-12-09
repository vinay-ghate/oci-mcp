import os
from collections.abc import Callable
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from oci_mcp.runtime import Runtime
from oci_mcp.server import build_server
from tests.conftest import call
from tests.fakes import FakeExecutor


@pytest.fixture
def conf(tmp_path: Path) -> Path:
    path = tmp_path / "etc" / "app.conf"
    path.parent.mkdir()
    path.write_text("listen 80;\npassword = hunter2\n")
    path.chmod(0o640)
    return path


@pytest.fixture
def crt(make_rt: Callable[..., Runtime], conf: Path) -> Runtime:
    return make_rt(config_files={str(conf): ["checker", "{file}"]})


async def test_list(crt: Runtime, conf: Path, as_user: Callable[..., object]) -> None:
    as_user({"read"})
    out = await call(build_server(crt), "config_list")
    assert out == [
        {
            "path": str(conf),
            "exists": True,
            "size_bytes": conf.stat().st_size,
            "has_validator": True,
            "backups": 0,
        }
    ]


async def test_read_redacts_secrets(
    crt: Runtime, conf: Path, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    out = await call(build_server(crt), "config_read", path=str(conf))
    assert "hunter2" not in out["content"] and "listen 80;" in out["content"]


async def test_file_not_in_allowlist_denied(
    crt: Runtime, conf: Path, tmp_path: Path, as_user: Callable[..., object]
) -> None:
    other = tmp_path / "secret.txt"
    other.write_text("x")
    as_user({"admin"})
    mcp = build_server(crt)
    with pytest.raises(ToolError, match="config_files allowlist"):
        await call(mcp, "config_read", path=str(other))
    with pytest.raises(ToolError, match="config_files allowlist"):
        await call(mcp, "config_write", path=str(other), content="y", dry_run=False, confirm=True)
    assert other.read_text() == "x"


async def test_symlink_to_other_file_denied(
    crt: Runtime, conf: Path, tmp_path: Path, as_user: Callable[..., object]
) -> None:
    target = tmp_path / "other.txt"
    target.write_text("x")
    link = tmp_path / "link.conf"
    link.symlink_to(target)
    as_user({"admin"})
    with pytest.raises(ToolError, match="allowlist"):
        await call(build_server(crt), "config_read", path=str(link))


async def test_dry_run_shows_diff_and_writes_nothing(
    crt: Runtime, conf: Path, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    before = conf.read_text()
    as_user({"write"})
    out = await call(build_server(crt), "config_write", path=str(conf), content="listen 8080;\n")
    assert out["dry_run"] is True and out["changed"] is True and out["validation"] == "ok"
    assert "+listen 8080;" in out["diff"] and "hunter2" not in out["diff"]
    assert conf.read_text() == before
    assert executor.commands()[0][0] == "checker"


async def test_write_requires_confirm(
    crt: Runtime, conf: Path, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    with pytest.raises(ToolError, match="confirm=true"):
        await call(build_server(crt), "config_write", path=str(conf), content="a", dry_run=False)


async def test_write_backs_up_and_keeps_mode(
    crt: Runtime, conf: Path, as_user: Callable[..., object]
) -> None:
    old = conf.read_text()
    as_user({"write"})
    mcp = build_server(crt)
    out = await call(
        mcp, "config_write", path=str(conf), content="listen 8080;\n", dry_run=False, confirm=True
    )
    assert conf.read_text() == "listen 8080;\n"
    assert oct(conf.stat().st_mode & 0o777) == "0o640"
    backups = await call(mcp, "config_list_backups", path=str(conf))
    assert [b["backup"] for b in backups] == [out["backup"]]
    assert (crt.settings.config_backup_dir / out["backup"]).read_text() == old
    assert [p.name for p in conf.parent.iterdir()] == ["app.conf"]  # no temp files left


async def test_validation_failure_blocks_write(
    crt: Runtime, conf: Path, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    executor.on(["checker"], stderr="syntax error line 1", returncode=1)
    before = conf.read_text()
    as_user({"write"})
    mcp = build_server(crt)
    dry = await call(mcp, "config_write", path=str(conf), content="bad")
    assert "syntax error" in dry["validation"]
    with pytest.raises(ToolError, match="syntax error"):
        await call(mcp, "config_write", path=str(conf), content="bad", dry_run=False, confirm=True)
    assert conf.read_text() == before
    assert not crt.settings.config_backup_dir.exists() or not any(
        crt.settings.config_backup_dir.glob("*.bak")
    )


async def test_validator_gets_temp_copy_not_target(
    crt: Runtime, conf: Path, executor: FakeExecutor, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    await call(build_server(crt), "config_write", path=str(conf), content="x\n")
    validated = executor.commands()[0][1]
    assert validated != str(conf) and not os.path.exists(validated)


async def test_redacted_placeholder_refused(
    crt: Runtime, conf: Path, as_user: Callable[..., object]
) -> None:
    as_user({"write"})
    with pytest.raises(ToolError, match="REDACTED"):
        await call(
            build_server(crt),
            "config_write",
            path=str(conf),
            content="password = [REDACTED]\n",
            dry_run=False,
            confirm=True,
        )


async def test_restore(crt: Runtime, conf: Path, as_user: Callable[..., object]) -> None:
    original = conf.read_text()
    as_user({"write"})
    mcp = build_server(crt)
    await call(mcp, "config_write", path=str(conf), content="new\n", dry_run=False, confirm=True)
    [backup] = await call(mcp, "config_list_backups", path=str(conf))
    dry = await call(mcp, "config_restore", path=str(conf), backup=backup["backup"])
    assert dry["dry_run"] is True and conf.read_text() == "new\n"
    out = await call(
        mcp, "config_restore", path=str(conf), backup=backup["backup"], dry_run=False, confirm=True
    )
    assert conf.read_text() == original
    assert out["previous_saved_as"]


@pytest.mark.parametrize("backup", ["../../etc/passwd", "nope.1.bak", ""])
async def test_restore_rejects_unknown_backup(
    crt: Runtime, conf: Path, as_user: Callable[..., object], backup: str
) -> None:
    as_user({"write"})
    with pytest.raises(ToolError, match="no such backup"):
        await call(build_server(crt), "config_restore", path=str(conf), backup=backup)


async def test_read_scope_cannot_write(
    crt: Runtime, conf: Path, as_user: Callable[..., object]
) -> None:
    as_user({"read"})
    with pytest.raises(ToolError, match="lacks the 'write' scope"):
        await call(build_server(crt), "config_write", path=str(conf), content="x")


async def test_default_settings_allow_no_files(
    rt: Runtime, conf: Path, as_user: Callable[..., object]
) -> None:
    as_user({"admin"})
    with pytest.raises(ToolError, match="allowlist"):
        await call(build_server(rt), "config_read", path=str(conf))
    assert await call(build_server(rt), "config_list") == []
