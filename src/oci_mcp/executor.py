"""Runs external commands. No shell, argument arrays only, with timeout and output cap."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from oci_mcp.errors import ToolFailure
from oci_mcp.settings import Settings

_PASSTHROUGH_ENV = (
    "HOME",
    "KUBECONFIG",
    "DOCKER_HOST",
    "OCI_CLI_PROFILE",
    "OCI_CLI_CONFIG_FILE",
    "OCI_CLI_AUTH",
)
_SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


@dataclass(frozen=True)
class CommandResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    truncated: bool = False
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


class Executor(Protocol):
    async def run(
        self,
        argv: Sequence[str],
        *,
        sudo: bool = False,
        timeout: float | None = None,
    ) -> CommandResult: ...


def ensure_ok(result: CommandResult, what: str) -> CommandResult:
    """Turn a failed command into a ToolFailure with a short, safe message."""
    if result.timed_out:
        raise ToolFailure("timeout", f"{what} timed out")
    if result.returncode == 127:
        raise ToolFailure("not_installed", f"{what}: command not found on the server")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:500]
        raise ToolFailure("command_failed", f"{what} failed (exit {result.returncode}): {detail}")
    return result


async def _read_capped(stream: asyncio.StreamReader, limit: int) -> tuple[bytes, bool]:
    chunks: list[bytes] = []
    size = 0
    truncated = False
    while chunk := await stream.read(65536):
        if size < limit:
            keep = chunk[: limit - size]
            chunks.append(keep)
            size += len(keep)
            if len(keep) < len(chunk):
                truncated = True
        else:
            truncated = True
    return b"".join(chunks), truncated


class SubprocessExecutor:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _env(self) -> dict[str, str]:
        env = {"PATH": _SAFE_PATH, "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive"}
        for name in _PASSTHROUGH_ENV:
            if name in os.environ:
                env[name] = os.environ[name]
        return env

    async def run(
        self,
        argv: Sequence[str],
        *,
        sudo: bool = False,
        timeout: float | None = None,
    ) -> CommandResult:
        full = list(argv)
        if sudo and self._settings.use_sudo:
            full = ["sudo", "-n", *full]
        limit = self._settings.max_output_bytes
        wait = timeout or self._settings.command_timeout
        try:
            proc = await asyncio.create_subprocess_exec(
                *full,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._env(),
            )
        except FileNotFoundError:
            return CommandResult(tuple(full), 127, "", f"{full[0]}: command not found")
        assert proc.stdout is not None and proc.stderr is not None  # noqa: S101
        try:
            (out, out_trunc), (err, err_trunc) = await asyncio.wait_for(
                asyncio.gather(
                    _read_capped(proc.stdout, limit),
                    _read_capped(proc.stderr, limit),
                ),
                timeout=wait,
            )
            await asyncio.wait_for(proc.wait(), timeout=wait)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return CommandResult(tuple(full), -1, "", "", timed_out=True)
        return CommandResult(
            tuple(full),
            proc.returncode if proc.returncode is not None else -1,
            out.decode(errors="replace"),
            err.decode(errors="replace"),
            truncated=out_trunc or err_trunc,
        )
