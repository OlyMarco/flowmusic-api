"""Circuit breaker for upstream calls.

When the FlowMusic backend keeps failing we stop hammering it: new generation
tasks fail fast with a retryable ``upstream_unavailable`` error and ``/ready``
reports not-ready. The breaker closes again automatically after a cooldown,
letting a single probe through.

All state reads go through ``_snapshot_locked`` while holding the lock, so a
public getter can never re-acquire a non-reentrant lock (a deadlock this module
used to have). The lock is an ``RLock`` as a second line of defence.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from .errors import ApiException


class CircuitBreaker:
    def __init__(self, *, threshold: int = 8, cooldown: float = 30.0) -> None:
        self.threshold = max(1, int(threshold))
        # A tiny floor keeps the arithmetic sane without silently overriding a
        # deliberately short cooldown (useful in tests and health probes).
        self.cooldown = max(0.01, float(cooldown))
        self._lock = threading.RLock()
        self._failures = 0
        self._opened_at: float | None = None
        self._last_error: str | None = None

    # ------------------------------------------------------------------ state
    def _state_locked(self) -> str:
        if self._opened_at is None:
            return "closed"
        if time.time() - self._opened_at >= self.cooldown:
            return "half_open"
        return "open"

    def _snapshot_locked(self) -> dict[str, Any]:
        remaining = 0.0
        if self._opened_at is not None:
            remaining = max(0.0, self.cooldown - (time.time() - self._opened_at))
        return {
            "state": self._state_locked(),
            "consecutive_failures": self._failures,
            "threshold": self.threshold,
            "cooldown_s": self.cooldown,
            "reopen_in_s": round(remaining, 1),
            "last_error": self._last_error,
        }

    @property
    def state(self) -> str:
        with self._lock:
            return self._state_locked()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked()

    # ---------------------------------------------------------------- control
    def ensure_available(self) -> None:
        with self._lock:
            snapshot = self._snapshot_locked()
        if snapshot["state"] == "open":
            raise ApiException(
                503,
                "upstream_unavailable",
                "The FlowMusic upstream is failing repeatedly; requests are paused briefly.",
                error_type="upstream_error",
                retryable=True,
                extra={"retry_after": snapshot["reopen_in_s"]},
            )

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None
            self._last_error = None

    def record_failure(self, message: str) -> None:
        with self._lock:
            self._failures += 1
            self._last_error = str(message)[:300]
            if self._failures >= self.threshold:
                self._opened_at = time.time()


_breaker: CircuitBreaker | None = None
_registry_lock = threading.Lock()


def get_breaker() -> CircuitBreaker:
    global _breaker
    if _breaker is None:
        with _registry_lock:
            if _breaker is None:
                _breaker = CircuitBreaker()
    return _breaker


def configure_breaker(*, threshold: int, cooldown: float) -> CircuitBreaker:
    global _breaker
    with _registry_lock:
        _breaker = CircuitBreaker(threshold=threshold, cooldown=cooldown)
        return _breaker
