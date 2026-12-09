from collections.abc import Callable
from pathlib import Path

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from oci_mcp import hostfs
from tests.conftest import call


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    (root / "app" / "conf").mkdir(parents=True)
    (root / "logs").mkdir()
    (root / "app" / "conf" / "nginx.conf").write_text("server { listen 80; }\npassword = hunter2\n")
    (root / "app" / "main.py").write_text("print('hello')\n")
    (root / "logs" / "big.log").write_text("x" * 5000)
    (root / "blob.bin").write_bytes(b"\x00\x01\x02" * 10)
    return root


async def test_list_directory(mcp: MCPServer, as_user: Callable[..., object], tree: Path) -> None:
    as_user({"read"}, (str(tree),))
    out = await call(mcp, "host_list_directory", path=str(tree))
    names = [e["name"] for e in out["entries"]]
    assert names == ["app", "blob.bin", "logs"]
    out = await call(mcp, "host_list_directory", path=str(tree), limit=1)
    assert out["truncated"] is True and len(out["entries"]) == 1


async def test_dir_size_reports_largest(
    mcp: MCPServer, as_user: Callable[..., object], tree: Path
) -> None:
    as_user({"read"}, (str(tree),))
    out = await call(mcp, "host_dir_size", path=str(tree), top_n=2)
    assert out["largest"][0] == {"name": "logs", "size_bytes": 5000}
    assert out["total_bytes"] >= 5000
    out = await call(mcp, "host_dir_size", path=str(tree), max_files=1)
    assert out["truncated"] is True


async def test_disk_usage(mcp: MCPServer, as_user: Callable[..., object], tree: Path) -> None:
    as_user({"read"}, (str(tree),))
    out = await call(mcp, "host_disk_usage", path=str(tree))
    assert out["total_bytes"] > 0 and 0 <= out["percent_used"] <= 100


async def test_search_files_by_glob_and_depth(
    mcp: MCPServer, as_user: Callable[..., object], tree: Path
) -> None:
    as_user({"read"}, (str(tree),))
    out = await call(mcp, "host_search_files", path=str(tree), pattern="*.CONF")
    assert out["matches"] == [str(tree / "app" / "conf" / "nginx.conf")]
    shallow = await call(mcp, "host_search_files", path=str(tree), pattern="*.conf", max_depth=1)
    assert shallow["matches"] == []


async def test_search_content_redacts_and_skips_binary(
    mcp: MCPServer, as_user: Callable[..., object], tree: Path
) -> None:
    as_user({"read"}, (str(tree),))
    out = await call(mcp, "host_search_content", path=str(tree), text="password")
    assert len(out["hits"]) == 1
    assert "hunter2" not in out["hits"][0]["text"]
    assert out["hits"][0]["line"] == 2
    out = await call(mcp, "host_search_content", path=str(tree), text="listen", file_glob="*.py")
    assert out["hits"] == []


async def test_read_file_redacts_and_slices(
    mcp: MCPServer, as_user: Callable[..., object], tree: Path
) -> None:
    as_user({"read"}, (str(tree),))
    out = await call(mcp, "host_read_file", path=str(tree / "app" / "conf" / "nginx.conf"))
    assert "hunter2" not in out["content"] and "[REDACTED]" in out["content"]
    out = await call(mcp, "host_read_file", path=str(tree / "logs" / "big.log"), max_bytes=10)
    assert out["content"] == "x" * 10 and out["truncated"] is True


async def test_read_binary_refused(
    mcp: MCPServer, as_user: Callable[..., object], tree: Path
) -> None:
    as_user({"read"}, (str(tree),))
    with pytest.raises(ToolError, match="binary"):
        await call(mcp, "host_read_file", path=str(tree / "blob.bin"))


async def test_outside_allowed_root_denied(
    mcp: MCPServer, as_user: Callable[..., object], tree: Path, tmp_path: Path
) -> None:
    as_user({"read"}, (str(tree / "logs"),))
    for tool in ("host_list_directory", "host_dir_size", "host_disk_usage"):
        with pytest.raises(ToolError, match="outside the roots"):
            await call(mcp, tool, path=str(tree))
    with pytest.raises(ToolError, match="outside the roots"):
        await call(mcp, "host_read_file", path=str(tree / "app" / "main.py"))


async def test_symlink_escape_denied(
    mcp: MCPServer, as_user: Callable[..., object], tree: Path, tmp_path: Path
) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret")
    (tree / "link.txt").symlink_to(secret)
    as_user({"read"}, (str(tree),))
    with pytest.raises(ToolError, match="outside the roots"):
        await call(mcp, "host_read_file", path=str(tree / "link.txt"))
    out = await call(mcp, "host_search_content", path=str(tree), text="top secret")
    assert out["hits"] == []


async def test_invalid_arguments_rejected(
    mcp: MCPServer, as_user: Callable[..., object], tree: Path
) -> None:
    as_user({"read"}, (str(tree),))
    with pytest.raises(ToolError):
        await call(mcp, "host_list_directory", path=str(tree), limit=0)
    with pytest.raises(ToolError):
        await call(mcp, "host_search_files", path=str(tree), pattern="")


async def test_host_adapter_can_be_withheld(
    mcp: MCPServer, as_user: Callable[..., object], tree: Path
) -> None:
    as_user({"read"}, (str(tree),), adapters={"apt"})
    with pytest.raises(ToolError, match="'host' adapter"):
        await call(mcp, "host_list_directory", path=str(tree))


async def test_system_info(mcp: MCPServer, as_user: Callable[..., object]) -> None:
    as_user({"read"})
    out = await call(mcp, "host_system_info")
    assert out["cpu_count"] and "hostname" in out


def test_redact_text_private_key_block() -> None:
    text = "a\n-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----\nb"
    assert hostfs.redact_text(text) == "a\n[REDACTED PRIVATE KEY]\nb"
