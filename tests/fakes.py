"""Test doubles."""

from __future__ import annotations

from collections.abc import Sequence

from oci_mcp.executor import CommandResult


class FakeExecutor:
    """Records calls and returns scripted results. Matches by argv prefix, longest first."""

    def __init__(self) -> None:
        self.calls: list[tuple[tuple[str, ...], bool]] = []
        self._scripts: list[tuple[tuple[str, ...], CommandResult]] = []

    def on(
        self,
        prefix: Sequence[str],
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
    ) -> None:
        argv = tuple(prefix)
        self._scripts.append((argv, CommandResult(argv, returncode, stdout, stderr)))

    async def run(
        self,
        argv: Sequence[str],
        *,
        sudo: bool = False,
        timeout: float | None = None,
    ) -> CommandResult:
        key = tuple(argv)
        self.calls.append((key, sudo))
        matches = [s for s in self._scripts if key[: len(s[0])] == s[0]]
        if not matches:
            return CommandResult(key, 0, "", "")
        prefix, result = max(matches, key=lambda s: len(s[0]))
        return CommandResult(key, result.returncode, result.stdout, result.stderr)

    def commands(self) -> list[tuple[str, ...]]:
        return [c for c, _ in self.calls]
