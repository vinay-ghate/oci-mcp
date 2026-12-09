"""Helpers shared by adapters."""

import json
import re
from typing import Any

from oci_mcp.errors import ToolFailure
from oci_mcp.executor import CommandResult

MAX_TEXT = 4000


def clip(text: str, limit: int = MAX_TEXT) -> str:
    text = text.strip()
    return text if len(text) <= limit else f"{text[:limit]}\n...[{len(text)} chars total]"


def require_confirm(dry_run: bool, confirm: bool) -> None:
    """A real change needs an explicit confirm. A dry run never does."""
    if not dry_run and not confirm:
        raise ToolFailure(
            "confirmation_required", "set confirm=true to run this for real, or use dry_run=true"
        )


def check_name(value: str, pattern: re.Pattern[str], what: str) -> str:
    if not pattern.fullmatch(value):
        raise ToolFailure("invalid_input", f"invalid {what}: {value!r}")
    return value


def registry_of(image: str) -> str:
    """The registry host of an image reference. Docker Hub when none is given."""
    first, sep, _rest = image.partition("/")
    if sep and ("." in first or ":" in first or first == "localhost"):
        return first
    return "docker.io"


def parse_json(result: CommandResult, what: str) -> Any:
    if result.truncated:
        raise ToolFailure("too_large", f"{what} output was too large to parse")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        raise ToolFailure("bad_output", f"{what} did not return valid JSON") from None


def parse_json_lines(result: CommandResult, what: str) -> list[dict[str, Any]]:
    rows = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            raise ToolFailure("bad_output", f"{what} returned unexpected output") from None
    return rows
