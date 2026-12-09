"""Shared runtime and the guard that every tool passes through.

The guard checks authentication, adapter access, scope and read-only mode, then records
metrics, a log line and an audit entry. Tool bodies never do these checks themselves.
Tool modules must not use `from __future__ import annotations`, because the MCP SDK
resolves annotations from the wrapped function.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import time
from collections import deque
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, TypeVar, cast

import structlog

from oci_mcp.audit import AuditLog
from oci_mcp.errors import AuthorizationError, ToolFailure
from oci_mcp.executor import Executor, SubprocessExecutor
from oci_mcp.keystore import KeyStore
from oci_mcp.observability import LogBuffer, Metrics, configure_logging
from oci_mcp.principal import Principal
from oci_mcp.settings import Settings

current_principal: ContextVar[Principal | None] = ContextVar("current_principal", default=None)

CORE_ADAPTER = "core"
F = TypeVar("F", bound=Callable[..., Awaitable[Any]])


class RateLimiter:
    """Sliding one-minute window per key."""

    def __init__(self, per_minute: int) -> None:
        self._limit = per_minute
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key_id: str) -> bool:
        now = time.monotonic()
        hits = self._hits.setdefault(key_id, deque())
        while hits and now - hits[0] > 60:
            hits.popleft()
        if len(hits) >= self._limit:
            return False
        hits.append(now)
        return True


@dataclass(frozen=True)
class ToolInfo:
    name: str
    adapter: str
    scope: str
    mutating: bool


@dataclass
class Runtime:
    settings: Settings
    keys: KeyStore
    audit: AuditLog
    executor: Executor
    metrics: Metrics
    logs: LogBuffer
    limiter: RateLimiter
    catalog: dict[str, ToolInfo] = field(default_factory=dict)
    locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    log: Any = field(default_factory=lambda: structlog.get_logger("oci_mcp"))

    def lock(self, name: str) -> asyncio.Lock:
        """One lock per adapter, so state-changing commands (apt, iptables) never overlap."""
        return self.locks.setdefault(name, asyncio.Lock())

    def guarded(
        self, name: str, *, scope: str, adapter: str, mutating: bool = False
    ) -> Callable[[F], F]:
        self.catalog[name] = ToolInfo(name, adapter, scope, mutating)

        def decorator(fn: F) -> F:
            signature = inspect.signature(fn)

            @functools.wraps(fn)
            async def wrapper(*args: Any, **kwargs: Any) -> Any:
                principal = current_principal.get()
                started = time.perf_counter()
                status, error = "ok", None
                self.metrics.request_started()
                try:
                    if principal is None:
                        raise AuthorizationError("authentication required")
                    self._authorize(principal, adapter, scope, mutating)
                    return await fn(*args, **kwargs)
                except ToolFailure as exc:
                    status = "denied" if isinstance(exc, AuthorizationError) else "error"
                    error = str(exc)
                    raise
                except Exception:
                    status, error = "error", "internal error"
                    self.log.exception("tool_crashed", tool=name)
                    raise ToolFailure("internal", "internal error") from None
                finally:
                    elapsed = time.perf_counter() - started
                    self.metrics.request_finished()
                    self.metrics.observe(name, status, elapsed)
                    user = principal.user if principal else "anonymous"
                    key_id = principal.key_id if principal else "-"
                    self.log.info(
                        "tool_call",
                        tool=name,
                        user=user,
                        key_id=key_id,
                        status=status,
                        duration_ms=int(elapsed * 1000),
                    )
                    if principal is not None:
                        self._audit(
                            principal, name, signature, args, kwargs, status, error, elapsed
                        )

            return cast(F, wrapper)

        return decorator

    def _authorize(self, principal: Principal, adapter: str, scope: str, mutating: bool) -> None:
        if adapter != CORE_ADAPTER and not principal.allows_adapter(adapter):
            raise AuthorizationError(f"this key cannot use the '{adapter}' adapter")
        if not principal.has_scope(scope):
            raise AuthorizationError(f"this key lacks the '{scope}' scope")
        if mutating and self.settings.read_only:
            raise AuthorizationError("the server is in read-only mode")

    def _audit(
        self,
        principal: Principal,
        tool: str,
        signature: inspect.Signature,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        status: str,
        error: str | None,
        elapsed: float,
    ) -> None:
        try:
            arguments = dict(signature.bind_partial(*args, **kwargs).arguments)
        except TypeError:
            arguments = dict(kwargs)
        self.audit.record(
            user=principal.user,
            key_id=principal.key_id,
            tool=tool,
            args=arguments,
            status=status,
            error=error,
            duration_ms=int(elapsed * 1000),
        )


def create_runtime(settings: Settings, executor: Executor | None = None) -> Runtime:
    logs = LogBuffer(settings.log_buffer_size)
    configure_logging(logs)
    return Runtime(
        settings=settings,
        keys=KeyStore(settings.db_path),
        audit=AuditLog(settings.db_path),
        executor=executor or SubprocessExecutor(settings),
        metrics=Metrics(),
        logs=logs,
        limiter=RateLimiter(settings.rate_limit_per_minute),
    )


def require_principal() -> Principal:
    principal = current_principal.get()
    if principal is None:
        raise AuthorizationError("authentication required")
    return principal
