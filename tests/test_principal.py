from pathlib import Path

import pytest

from oci_mcp.errors import AuthorizationError, ToolFailure
from oci_mcp.principal import Principal, resolve_allowed


def make(
    scopes: set[str], paths: tuple[str, ...] = (), adapters: set[str] | None = None
) -> Principal:
    return Principal("u", "k", frozenset(scopes), paths, frozenset(adapters or {"*"}))


def test_scope_hierarchy() -> None:
    assert make({"read"}).has_scope("read")
    assert not make({"read"}).has_scope("write")
    assert make({"write"}).has_scope("read")
    assert not make({"write"}).has_scope("admin")
    assert make({"admin"}).has_scope("write")


def test_adapter_allowlist() -> None:
    assert make({"read"}, adapters={"host"}).allows_adapter("host")
    assert not make({"read"}, adapters={"host"}).allows_adapter("apt")


def test_path_inside_root(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    p = make({"read"}, (str(tmp_path),))
    assert resolve_allowed(p, str(tmp_path / "a")) == (tmp_path / "a").resolve()


def test_path_outside_root_denied(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    p = make({"read"}, (str(root),))
    with pytest.raises(AuthorizationError):
        resolve_allowed(p, str(tmp_path))


def test_dotdot_escape_denied(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    p = make({"read"}, (str(root),))
    with pytest.raises(AuthorizationError):
        resolve_allowed(p, str(root / ".." / ".."))


def test_symlink_escape_denied(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "link").symlink_to(outside)
    p = make({"read"}, (str(root),))
    with pytest.raises(AuthorizationError):
        resolve_allowed(p, str(root / "link"))


def test_prefix_sibling_denied(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data-secret").mkdir()
    p = make({"read"}, (str(tmp_path / "data"),))
    with pytest.raises(AuthorizationError):
        resolve_allowed(p, str(tmp_path / "data-secret"))


def test_no_roots_denies_everything(tmp_path: Path) -> None:
    with pytest.raises(AuthorizationError):
        resolve_allowed(make({"read"}), str(tmp_path))


def test_relative_and_null_byte_rejected(tmp_path: Path) -> None:
    p = make({"read"}, (str(tmp_path),))
    with pytest.raises(ToolFailure):
        resolve_allowed(p, "relative/path")
    with pytest.raises(ToolFailure):
        resolve_allowed(p, str(tmp_path) + "\x00")


def test_missing_path_reports_not_found(tmp_path: Path) -> None:
    p = make({"read"}, (str(tmp_path),))
    with pytest.raises(ToolFailure) as exc:
        resolve_allowed(p, str(tmp_path / "nope"))
    assert exc.value.code == "not_found"
    assert resolve_allowed(p, str(tmp_path / "nope"), must_exist=False)
