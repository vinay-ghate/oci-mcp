"""Server settings. Loaded from a JSON file. Everything that can change state is deny-by-default."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

# Per-user data folder. Works from any working directory, which matters for `uvx`.
DATA_DIR = Path.home() / ".oci-mcp"


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    db_path: Path = Field(default_factory=lambda: DATA_DIR / "oci_mcp.db")
    read_only: bool = False
    use_sudo: bool = True
    command_timeout: float = Field(default=30.0, gt=0, le=600)
    max_output_bytes: int = Field(default=1_000_000, gt=0)
    rate_limit_per_minute: int = Field(default=120, gt=0)
    log_buffer_size: int = Field(default=1000, gt=0)

    host: str = "127.0.0.1"
    # Public host names behind a reverse proxy, e.g. ["mcp.example.com"].
    allowed_hosts: list[str] = Field(default_factory=list)
    mcp_port: int = Field(default=8000, ge=1, le=65535)
    metrics_port: int = Field(default=9464, ge=1, le=65535)

    # Deny by default: an empty allowlist means the mutating tool refuses every request.
    package_allowlist: frozenset[str] = frozenset()
    registry_allowlist: frozenset[str] = frozenset()
    k8s_namespace_allowlist: frozenset[str] = frozenset()
    service_allowlist: frozenset[str] = frozenset()
    # path -> optional validator argv. "{file}" is replaced with the file to validate.
    config_files: dict[str, list[str] | None] = Field(default_factory=dict)
    config_backup_dir: Path = Field(default_factory=lambda: DATA_DIR / "config_backups")

    # Ports that firewall tools can never close.
    protected_ports: frozenset[int] = frozenset({22})


def load_settings(path: Path | None) -> Settings:
    if path is None:
        return Settings()
    data = json.loads(path.read_text(encoding="utf-8"))
    return Settings.model_validate(data)
