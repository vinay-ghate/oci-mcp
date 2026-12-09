"""The authenticated caller and the checks that depend on it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from oci_mcp.errors import AuthorizationError, ToolFailure

SCOPES = ("read", "write", "admin")


@dataclass(frozen=True)
class Principal:
    user: str
    key_id: str
    scopes: frozenset[str]
    paths: tuple[str, ...] = ()
    adapters: frozenset[str] = frozenset({"*"})

    def has_scope(self, required: str) -> bool:
        if "admin" in self.scopes:
            return True
        if required == "read":
            return "read" in self.scopes or "write" in self.scopes
        return required in self.scopes

    def allows_adapter(self, adapter: str) -> bool:
        return "*" in self.adapters or adapter in self.adapters


def resolve_allowed(principal: Principal, raw: str, *, must_exist: bool = True) -> Path:
    """Resolve symlinks and `..`, then check the result is inside an allowed root."""
    if "\x00" in raw:
        raise ToolFailure("invalid_input", "path contains a null byte")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise ToolFailure("invalid_input", "path must be absolute")
    resolved = candidate.resolve(strict=False)
    for root in principal.paths:
        root_resolved = Path(root).resolve()
        if resolved == root_resolved or root_resolved in resolved.parents:
            if must_exist and not resolved.exists():
                raise ToolFailure("not_found", f"path does not exist: {resolved}")
            return resolved
    raise AuthorizationError("path is outside the roots allowed for this key")
