"""Structured logging, an in-memory log buffer, and metrics (Prometheus + a JSON summary)."""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections import deque
from collections.abc import MutableMapping
from typing import Any

import structlog
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, start_http_server

_LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40, "critical": 50}


class LogBuffer:
    """A structlog processor that keeps the last N entries so a tool can return them."""

    def __init__(self, size: int) -> None:
        self._entries: deque[dict[str, Any]] = deque(maxlen=size)

    def __call__(
        self, logger: Any, method: str, event_dict: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        self._entries.append(dict(event_dict))
        return event_dict

    def recent(
        self,
        *,
        limit: int = 50,
        level: str | None = None,
        contains: str | None = None,
        user: str | None = None,
    ) -> list[dict[str, Any]]:
        minimum = _LEVELS.get((level or "debug").lower(), 10)
        out: list[dict[str, Any]] = []
        for entry in reversed(self._entries):
            if _LEVELS.get(str(entry.get("level", "info")), 20) < minimum:
                continue
            if user is not None and entry.get("user") != user:
                continue
            if contains and contains.lower() not in str(entry).lower():
                continue
            out.append(entry)
            if len(out) >= max(1, min(limit, 200)):
                break
        return out


def configure_logging(buffer: LogBuffer, level: int = logging.INFO) -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            buffer,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=False,
    )


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self._calls = Counter(
            "mcp_tool_calls", "Tool calls", ["tool", "status"], registry=self.registry
        )
        self._duration = Histogram(
            "mcp_tool_duration_seconds", "Tool duration", ["tool"], registry=self.registry
        )
        self._auth = Counter(
            "mcp_auth_failures", "Authentication failures", ["reason"], registry=self.registry
        )
        self._limited = Counter("mcp_rate_limited", "Rate limited requests", registry=self.registry)
        self._active = Gauge("mcp_active_requests", "Requests in flight", registry=self.registry)
        self._lock = threading.Lock()
        self._started = time.time()
        self._tools: dict[str, dict[str, float]] = {}
        self._auth_failures: dict[str, int] = {}
        self._rate_limited = 0
        self._active_count = 0

    def request_started(self) -> None:
        self._active.inc()
        with self._lock:
            self._active_count += 1

    def request_finished(self) -> None:
        self._active.dec()
        with self._lock:
            self._active_count -= 1

    def observe(self, tool: str, status: str, seconds: float) -> None:
        self._calls.labels(tool=tool, status=status).inc()
        self._duration.labels(tool=tool).observe(seconds)
        with self._lock:
            stats = self._tools.setdefault(
                tool, {"calls": 0, "ok": 0, "error": 0, "denied": 0, "seconds": 0.0}
            )
            stats["calls"] += 1
            stats[status if status in stats else "error"] += 1
            stats["seconds"] += seconds

    def auth_failure(self, reason: str) -> None:
        self._auth.labels(reason=reason).inc()
        with self._lock:
            self._auth_failures[reason] = self._auth_failures.get(reason, 0) + 1

    def rate_limited(self) -> None:
        self._limited.inc()
        with self._lock:
            self._rate_limited += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            tools = {k: dict(v) for k, v in self._tools.items()}
            auth = dict(self._auth_failures)
            limited = self._rate_limited
            active = self._active_count
        total = int(sum(t["calls"] for t in tools.values()))
        errors = int(sum(t["error"] for t in tools.values()))
        denied = int(sum(t["denied"] for t in tools.values()))
        by_tool = {
            name: {
                "calls": int(t["calls"]),
                "errors": int(t["error"]),
                "denied": int(t["denied"]),
                "avg_ms": round(t["seconds"] / t["calls"] * 1000, 2) if t["calls"] else 0.0,
            }
            for name, t in tools.items()
        }
        slowest = sorted(by_tool.items(), key=lambda kv: kv[1]["avg_ms"], reverse=True)[:5]
        error_rate = round(errors / total, 4) if total else 0.0
        health = "degraded" if total >= 10 and error_rate >= 0.5 else "ok"
        return {
            "health": health,
            "uptime_seconds": int(time.time() - self._started),
            "total_calls": total,
            "errors": errors,
            "denied": denied,
            "error_rate": error_rate,
            "active_requests": active,
            "auth_failures": auth,
            "rate_limited": limited,
            "slowest_tools": [{"tool": n, **v} for n, v in slowest],
            "by_tool": by_tool,
        }


def start_metrics_server(metrics: Metrics, host: str, port: int) -> None:
    """Expose Prometheus metrics on a separate port. Keep `host` on loopback."""
    start_http_server(port, addr=host, registry=metrics.registry)
