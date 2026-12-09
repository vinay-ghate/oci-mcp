"""Helpers shared by adapters."""

import re

from oci_mcp.errors import ToolFailure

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
