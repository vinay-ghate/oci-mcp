"""Audit log. Arguments are redacted and truncated before they are stored."""

from __future__ import annotations

import json
import re
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from oci_mcp.db import connect, init_db

_SENSITIVE = re.compile(r"(token|secret|password|passwd|key|authorization|credential)", re.I)
_MAX_VALUE = 200


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: "***" if _SENSITIVE.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    if isinstance(value, str) and len(value) > _MAX_VALUE:
        return f"{value[:_MAX_VALUE]}...[{len(value)} chars]"
    return value


class AuditLog:
    def __init__(self, db_path: Path) -> None:
        self._path = db_path
        init_db(db_path)

    def record(
        self,
        *,
        user: str,
        key_id: str,
        tool: str,
        args: dict[str, Any],
        status: str,
        error: str | None,
        duration_ms: int,
    ) -> None:
        with closing(connect(self._path)) as conn, conn:
            conn.execute(
                "INSERT INTO audit (ts, user, key_id, tool, args, status, error, duration_ms)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(time.time()),
                    user,
                    key_id,
                    tool,
                    json.dumps(redact(args), default=str),
                    status,
                    error,
                    duration_ms,
                ),
            )

    def recent(self, user: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        query = "SELECT * FROM audit"
        params: tuple[Any, ...] = ()
        if user is not None:
            query += " WHERE user = ?"
            params = (user,)
        query += " ORDER BY id DESC LIMIT ?"
        with closing(connect(self._path)) as conn:
            rows = conn.execute(query, (*params, limit)).fetchall()
        return [{**dict(r), "args": json.loads(r["args"])} for r in rows]
