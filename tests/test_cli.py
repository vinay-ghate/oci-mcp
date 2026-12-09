import json
from pathlib import Path

import pytest

from oci_mcp.cli import main
from oci_mcp.keystore import KeyStore


def cfg(tmp_path: Path) -> list[str]:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"db_path": str(tmp_path / "cli.db")}))
    return ["--config", str(path)]


def test_keys_create_list_revoke(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = cfg(tmp_path)
    assert main([*base, "keys", "create", "--user", "alice", "--scopes", "read,write"]) == 0
    out = capsys.readouterr().out
    token = next(line.split()[1] for line in out.splitlines() if line.startswith("token:"))
    key_id = next(line.split()[2] for line in out.splitlines() if line.startswith("key id:"))
    assert KeyStore(tmp_path / "cli.db").verify(token).user == "alice"

    assert main([*base, "keys", "list"]) == 0
    listing = capsys.readouterr().out
    assert key_id in listing and "active" in listing and token not in listing

    assert main([*base, "keys", "revoke", key_id]) == 0
    assert main([*base, "keys", "revoke", key_id]) == 1


def test_invalid_scope_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main([*cfg(tmp_path), "keys", "create", "--user", "a", "--scopes", "root"])
    assert code == 2
    assert "scopes" in capsys.readouterr().err


def test_example_settings_file_is_valid() -> None:
    from oci_mcp.settings import load_settings

    s = load_settings(Path(__file__).parent.parent / "docs" / "settings.example.json")
    assert s.package_allowlist and s.config_files
