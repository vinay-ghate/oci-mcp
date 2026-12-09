from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer

from oci_mcp.principal import Principal
from oci_mcp.runtime import Runtime, create_runtime, current_principal
from oci_mcp.server import build_server
from oci_mcp.settings import Settings
from tests.fakes import FakeExecutor


@pytest.fixture
def executor() -> FakeExecutor:
    return FakeExecutor()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(db_path=tmp_path / "t.db", config_backup_dir=tmp_path / "backups")


@pytest.fixture
def make_rt(settings: Settings, executor: FakeExecutor) -> Callable[..., Runtime]:
    def factory(**overrides: Any) -> Runtime:
        return create_runtime(settings.model_copy(update=overrides), executor)

    return factory


@pytest.fixture
def rt(make_rt: Callable[..., Runtime]) -> Runtime:
    return make_rt()


@pytest.fixture
def mcp(rt: Runtime) -> MCPServer:
    return build_server(rt)


@pytest.fixture
def as_user() -> Callable[..., Principal]:
    """Set the current principal for the test. Returns the Principal."""

    def set_it(
        scopes: set[str] | None = None,
        paths: tuple[str, ...] = (),
        adapters: set[str] | None = None,
        user: str = "tester",
    ) -> Principal:
        p = Principal(
            user, "key1", frozenset(scopes or {"read"}), paths, frozenset(adapters or {"*"})
        )
        current_principal.set(p)
        return p

    return set_it


async def call(mcp: MCPServer, tool_name: str, /, **arguments: Any) -> Any:
    """Call a tool and return its structured content (or text for non-structured results)."""
    result = await mcp.call_tool(tool_name, arguments)
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured.get("result", structured) if set(structured) == {"result"} else structured
    return "".join(getattr(c, "text", "") for c in result.content)
