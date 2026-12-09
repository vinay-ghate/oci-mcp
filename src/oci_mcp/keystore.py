"""API key storage. Only a SHA-256 hash of the secret is stored."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from oci_mcp.db import connect, init_db
from oci_mcp.errors import AuthenticationError
from oci_mcp.principal import SCOPES, Principal

TOKEN_PREFIX = "ocimcp_"  # noqa: S105
_USER_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")
_TOKEN_RE = re.compile(r"^ocimcp_([0-9a-f]{12})\.([A-Za-z0-9_-]{20,})$")


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class KeyStore:
    def __init__(self, db_path: Path) -> None:
        self._path = db_path
        init_db(db_path)

    def create(
        self,
        user: str,
        scopes: list[str],
        paths: list[str] | None = None,
        adapters: list[str] | None = None,
        expires_in_days: int | None = None,
    ) -> tuple[str, str]:
        """Create a key. Returns (key_id, token). The token is shown once and never stored."""
        if not _USER_RE.match(user):
            raise ValueError("user must be 1-64 characters of letters, digits, _ . @ -")
        if not scopes or not set(scopes) <= set(SCOPES):
            raise ValueError(f"scopes must be a non-empty subset of {SCOPES}")
        resolved_paths = [str(Path(p).resolve()) for p in (paths or [])]
        key_id = secrets.token_hex(6)
        secret = secrets.token_urlsafe(32)
        now = int(time.time())
        expires_at = now + expires_in_days * 86400 if expires_in_days else None
        with closing(connect(self._path)) as conn, conn:
            conn.execute(
                "INSERT INTO api_keys (key_id, user, secret_hash, scopes, paths, adapters,"
                " created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    key_id,
                    user,
                    _hash(secret),
                    json.dumps(sorted(set(scopes))),
                    json.dumps(resolved_paths),
                    json.dumps(sorted(set(adapters or ["*"]))),
                    now,
                    expires_at,
                ),
            )
        return key_id, f"{TOKEN_PREFIX}{key_id}.{secret}"

    def verify(self, token: str) -> Principal:
        match = _TOKEN_RE.match(token)
        if not match:
            raise AuthenticationError("malformed")
        key_id, secret = match.groups()
        with closing(connect(self._path)) as conn:
            row = conn.execute("SELECT * FROM api_keys WHERE key_id = ?", (key_id,)).fetchone()
        stored = row["secret_hash"] if row else _hash("dummy")
        matches = hmac.compare_digest(stored, _hash(secret))
        if row is None:
            raise AuthenticationError("unknown")
        if not matches:
            raise AuthenticationError("bad_secret")
        if row["revoked_at"] is not None:
            raise AuthenticationError("revoked")
        if row["expires_at"] is not None and row["expires_at"] <= time.time():
            raise AuthenticationError("expired")
        return Principal(
            user=row["user"],
            key_id=key_id,
            scopes=frozenset(json.loads(row["scopes"])),
            paths=tuple(json.loads(row["paths"])),
            adapters=frozenset(json.loads(row["adapters"])),
        )

    def revoke(self, key_id: str) -> bool:
        with closing(connect(self._path)) as conn, conn:
            cur = conn.execute(
                "UPDATE api_keys SET revoked_at = ? WHERE key_id = ? AND revoked_at IS NULL",
                (int(time.time()), key_id),
            )
            return cur.rowcount > 0

    def list(self) -> list[dict[str, Any]]:
        with closing(connect(self._path)) as conn:
            rows = conn.execute(
                "SELECT key_id, user, scopes, paths, adapters, created_at, expires_at,"
                " revoked_at FROM api_keys ORDER BY created_at"
            ).fetchall()
        return [
            {
                **dict(r),
                "scopes": json.loads(r["scopes"]),
                "paths": json.loads(r["paths"]),
                "adapters": json.loads(r["adapters"]),
            }
            for r in rows
        ]
