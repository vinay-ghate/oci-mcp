"""Config file adapter: read and safely edit files named in the server's `config_files`."""

import asyncio
import difflib
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from oci_mcp import hostfs
from oci_mcp.adapters.common import clip, require_confirm
from oci_mcp.errors import AuthorizationError, ToolFailure
from oci_mcp.runtime import Runtime

ADAPTER = "config"
READ_ONLY = ToolAnnotations(read_only_hint=True)
CHANGES_STATE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
MAX_BYTES = 1_000_000
BACKUP_RE = re.compile(r"[A-Za-z0-9_.\-]+\.\d+\.bak")
REDACTED = "[REDACTED"


def register(mcp: MCPServer, rt: Runtime) -> None:
    def _allowlist() -> dict[Path, list[str] | None]:
        return {Path(p).resolve(): v for p, v in rt.settings.config_files.items()}

    def _target(raw: str) -> tuple[Path, list[str] | None]:
        if "\x00" in raw:
            raise ToolFailure("invalid_input", "path contains a null byte")
        resolved = Path(raw).expanduser().resolve()
        allowed = _allowlist()
        if resolved not in allowed:
            raise AuthorizationError("this file is not in the server's config_files allowlist")
        return resolved, allowed[resolved]

    def _backup_dir() -> Path:
        return rt.settings.config_backup_dir

    def _prefix(target: Path) -> str:
        return re.sub(r"[^A-Za-z0-9_.\-]", "_", str(target).strip("/"))

    def _backups(target: Path) -> list[Path]:
        folder = _backup_dir()
        if not folder.is_dir():
            return []
        prefix = _prefix(target) + "."
        found = [
            p for p in folder.iterdir() if p.name.startswith(prefix) and BACKUP_RE.fullmatch(p.name)
        ]
        return sorted(found, key=lambda p: p.name)

    async def _validate(content: str, target: Path, validator: list[str] | None) -> str | None:
        """Run the configured validator on a temporary copy. Returns a message on failure."""
        if not validator:
            return None
        folder = _backup_dir()
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=folder, suffix=target.suffix or ".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
            argv = [part.replace("{file}", tmp_name) for part in validator]
            res = await rt.executor.run(argv)
            if not res.ok:
                detail = (res.stderr or res.stdout).strip()[:500]
                return f"validation failed (exit {res.returncode}): {detail}"
            return None
        finally:
            Path(tmp_name).unlink(missing_ok=True)

    def _atomic_write(target: Path, content: str) -> None:
        try:
            fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(content)
                if target.exists():
                    shutil.copymode(target, tmp_name)
                os.replace(tmp_name, target)
            finally:
                Path(tmp_name).unlink(missing_ok=True)
        except PermissionError:
            raise ToolFailure(
                "permission_denied", "the server user cannot write this file"
            ) from None

    def _make_backup(target: Path) -> Path | None:
        if not target.exists():
            return None
        folder = _backup_dir()
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"{_prefix(target)}.{time.time_ns()}.bak"
        shutil.copy2(target, dest)
        return dest

    def _read(target: Path) -> str:
        if not target.is_file():
            raise ToolFailure("not_found", "the file does not exist")
        if target.stat().st_size > MAX_BYTES:
            raise ToolFailure("too_large", "the file is larger than 1 MB")
        try:
            return target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise ToolFailure("invalid_input", "the file is not UTF-8 text") from None
        except PermissionError:
            raise ToolFailure(
                "permission_denied", "the server user cannot read this file"
            ) from None

    @mcp.tool(name="config_list", annotations=READ_ONLY)
    @rt.guarded("config_list", scope="read", adapter=ADAPTER)
    async def config_list() -> list[dict[str, Any]]:
        """List the config files this server may read and edit, with their size and whether a
        validator is configured."""
        out = []
        for path, validator in sorted(_allowlist().items()):
            exists = path.is_file()
            out.append(
                {
                    "path": str(path),
                    "exists": exists,
                    "size_bytes": path.stat().st_size if exists else None,
                    "has_validator": bool(validator),
                    "backups": len(_backups(path)),
                }
            )
        return out

    @mcp.tool(name="config_read", annotations=READ_ONLY)
    @rt.guarded("config_read", scope="read", adapter=ADAPTER)
    async def config_read(path: str) -> dict[str, Any]:
        """Read an allowlisted config file. Secrets (passwords, tokens, private keys) are
        replaced with [REDACTED]. To change such a line, use config_write with the full new
        content including the real value, never with the redacted text."""
        target, _ = _target(path)
        text = await asyncio.to_thread(_read, target)
        return {"path": str(target), "content": hostfs.redact_text(text)}

    @mcp.tool(name="config_write", annotations=CHANGES_STATE)
    @rt.guarded("config_write", scope="write", adapter=ADAPTER, mutating=True)
    async def config_write(
        path: str,
        content: Annotated[str, Field(max_length=MAX_BYTES)],
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Replace the full content of an allowlisted config file. The content is checked with
        the file's validator (if any), the old file is backed up, and the new one is written
        atomically. Dry run by default and shows a diff. For a real write set dry_run=false and
        confirm=true. Content containing [REDACTED] is refused."""
        target, validator = _target(path)
        if REDACTED in content:
            raise ToolFailure("invalid_input", "content contains [REDACTED] placeholders")
        require_confirm(dry_run, confirm)
        old = await asyncio.to_thread(_read, target) if target.exists() else ""
        diff = "".join(
            difflib.unified_diff(
                old.splitlines(keepends=True), content.splitlines(keepends=True), "current", "new"
            )
        )
        problem = await _validate(content, target, validator)
        if dry_run:
            return {
                "dry_run": True,
                "changed": old != content,
                "validation": problem or ("ok" if validator else "no validator configured"),
                "diff": clip(hostfs.redact_text(diff), 8000),
            }
        if problem:
            raise ToolFailure("validation_failed", problem)
        async with rt.lock(ADAPTER):
            backup = await asyncio.to_thread(_make_backup, target)
            await asyncio.to_thread(_atomic_write, target, content)
        return {
            "dry_run": False,
            "written": str(target),
            "backup": backup.name if backup else None,
            "changed": old != content,
        }

    @mcp.tool(name="config_list_backups", annotations=READ_ONLY)
    @rt.guarded("config_list_backups", scope="read", adapter=ADAPTER)
    async def config_list_backups(path: str) -> list[dict[str, Any]]:
        """List backups of an allowlisted config file, oldest first."""
        target, _ = _target(path)
        return [{"backup": p.name, "size_bytes": p.stat().st_size} for p in _backups(target)]

    @mcp.tool(name="config_restore", annotations=CHANGES_STATE)
    @rt.guarded("config_restore", scope="write", adapter=ADAPTER, mutating=True)
    async def config_restore(
        path: str, backup: str, dry_run: bool = True, confirm: bool = False
    ) -> dict[str, Any]:
        """Restore an allowlisted config file from a backup name returned by
        config_list_backups. The current file is backed up first. Dry run by default."""
        target, validator = _target(path)
        require_confirm(dry_run, confirm)
        chosen = next((p for p in _backups(target) if p.name == backup), None)
        if chosen is None:
            raise ToolFailure("not_found", "no such backup for this file")
        content = chosen.read_text(encoding="utf-8")
        problem = await _validate(content, target, validator)
        if dry_run:
            return {"dry_run": True, "would_restore": chosen.name, "validation": problem or "ok"}
        if problem:
            raise ToolFailure("validation_failed", problem)
        async with rt.lock(ADAPTER):
            saved = await asyncio.to_thread(_make_backup, target)
            await asyncio.to_thread(_atomic_write, target, content)
        return {
            "dry_run": False,
            "restored": chosen.name,
            "previous_saved_as": saved.name if saved else None,
        }
