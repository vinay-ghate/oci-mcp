import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from oci_mcp.audit import AuditLog, redact
from oci_mcp.errors import ToolFailure
from oci_mcp.executor import CommandResult, SubprocessExecutor, ensure_ok
from oci_mcp.settings import Settings, load_settings


def test_redact_masks_sensitive_keys_and_truncates() -> None:
    out = redact({"api_key": "abc", "nested": {"Password": "x"}, "content": "a" * 500, "n": 1})
    assert out["api_key"] == "***"
    assert out["nested"]["Password"] == "***"
    assert out["content"].endswith("[500 chars]")
    assert out["n"] == 1


def test_audit_record_and_filter(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "a.db")
    for user in ("alice", "bob", "alice"):
        log.record(
            user=user,
            key_id="k",
            tool="t",
            args={"token": "s"},
            status="ok",
            error=None,
            duration_ms=1,
        )
    assert len(log.recent()) == 3
    mine = log.recent(user="alice")
    assert len(mine) == 2
    assert mine[0]["args"] == {"token": "***"}


def test_settings_defaults_deny_mutations() -> None:
    s = Settings()
    assert s.package_allowlist == frozenset()
    assert s.registry_allowlist == frozenset()
    assert s.config_files == {}
    assert 22 in s.protected_ports


def test_settings_reject_unknown_fields(tmp_path: Path) -> None:
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"nonsense": 1}))
    with pytest.raises(ValidationError):
        load_settings(f)


def test_settings_load(tmp_path: Path) -> None:
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"read_only": True, "package_allowlist": ["curl"]}))
    s = load_settings(f)
    assert s.read_only and s.package_allowlist == frozenset({"curl"})


async def test_executor_runs_without_shell() -> None:
    ex = SubprocessExecutor(Settings())
    res = await ex.run([sys.executable, "-c", "import sys; print(sys.argv[1])", "a;echo pwned"])
    assert res.ok
    assert res.stdout.strip() == "a;echo pwned"


async def test_executor_missing_binary() -> None:
    res = await SubprocessExecutor(Settings()).run(["definitely-not-a-binary-xyz"])
    assert res.returncode == 127


async def test_executor_timeout() -> None:
    ex = SubprocessExecutor(Settings())
    res = await ex.run([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.3)
    assert res.timed_out and not res.ok


async def test_executor_caps_output() -> None:
    ex = SubprocessExecutor(Settings(max_output_bytes=100))
    res = await ex.run([sys.executable, "-c", "print('x' * 10000)"])
    assert res.truncated and len(res.stdout) == 100


async def test_executor_minimal_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_THING", "hunter2")
    ex = SubprocessExecutor(Settings())
    code = "import os; print(os.environ.get('SECRET_THING', 'absent'))"
    res = await ex.run([sys.executable, "-c", code])
    assert res.stdout.strip() == "absent"


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (CommandResult(("x",), -1, "", "", timed_out=True), "timeout"),
        (CommandResult(("x",), 127, "", ""), "not_installed"),
        (CommandResult(("x",), 2, "", "boom"), "command_failed"),
    ],
)
def test_ensure_ok_maps_failures(result: CommandResult, code: str) -> None:
    with pytest.raises(ToolFailure) as exc:
        ensure_ok(result, "thing")
    assert exc.value.code == code


def test_default_data_paths_are_absolute_and_per_user() -> None:
    s = Settings()
    assert s.db_path.is_absolute() and s.db_path.parent.name == ".oci-mcp"
    assert s.config_backup_dir.is_absolute()
