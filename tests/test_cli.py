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


def _serve_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], list[str]]:
    base = cfg(tmp_path)
    token = KeyStore(tmp_path / "cli.db").create("alice", ["read"])[1]
    monkeypatch.setenv("OCI_MCP_API_KEY", token)
    calls: list[str] = []
    monkeypatch.setattr("oci_mcp.cli.start_metrics_server", lambda *a, **k: calls.append("metrics"))
    monkeypatch.setattr("mcp.server.mcpserver.MCPServer.run", lambda *a, **k: calls.append("run"))
    return base, calls


def test_stdio_mode_does_not_open_the_metrics_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base, calls = _serve_env(tmp_path, monkeypatch)
    assert main([*base, "serve", "--transport", "stdio"]) == 0
    assert calls == ["run"]


def test_http_mode_opens_the_metrics_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base, calls = _serve_env(tmp_path, monkeypatch)
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: calls.append("uvicorn"))
    assert main([*base, "serve"]) == 0
    assert calls == ["metrics", "uvicorn"]


def test_stdio_mode_rejects_a_bad_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base, _ = _serve_env(tmp_path, monkeypatch)
    monkeypatch.setenv("OCI_MCP_API_KEY", "nonsense")
    assert main([*base, "serve", "--transport", "stdio"]) == 1
    assert "not valid" in capsys.readouterr().err
