"""Small in-process metrics registry used by /v1/metrics and the dashboard.

Deliberately dependency-free: counters plus a fixed-bucket latency histogram.
The numbers are per process; run one worker per container (the default) or
aggregate across instances at your reverse proxy.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Any

LATENCY_BUCKETS = (5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000)


class Metrics:
    def __init__(self) -> None:
        self.started_at = time.time()
        self._lock = threading.Lock()
        self._requests: dict[tuple[str, str, int], int] = defaultdict(int)
        self._path_totals: dict[str, int] = defaultdict(int)
        self._latency_buckets: dict[int, int] = defaultdict(int)
        self._latency_sum_ms = 0.0
        self._latency_count = 0
        self._errors = 0
        self._inflight = 0
        self._tasks_started = 0
        self._tasks_completed = 0
        self._tasks_failed = 0
        self._webhooks_delivered = 0
        self._webhooks_failed = 0
        self._upstream_calls = 0
        self._upstream_failures = 0

    # ----------------------------------------------------------------- http
    def begin_request(self) -> None:
        with self._lock:
            self._inflight += 1

    def end_request(self, method: str, path: str, status: int, duration_ms: float) -> None:
        with self._lock:
            self._inflight = max(0, self._inflight - 1)
            self._requests[(method, path, status)] += 1
            self._path_totals[path] += 1
            self._latency_sum_ms += duration_ms
            self._latency_count += 1
            for bucket in LATENCY_BUCKETS:
                if duration_ms <= bucket:
                    self._latency_buckets[bucket] += 1
                    break
            else:
                self._latency_buckets[LATENCY_BUCKETS[-1]] += 1
            if status >= 500:
                self._errors += 1

    # ---------------------------------------------------------------- tasks
    def task_started(self) -> None:
        with self._lock:
            self._tasks_started += 1

    def task_finished(self, ok: bool) -> None:
        with self._lock:
            if ok:
                self._tasks_completed += 1
            else:
                self._tasks_failed += 1

    def webhook_result(self, ok: bool) -> None:
        with self._lock:
            if ok:
                self._webhooks_delivered += 1
            else:
                self._webhooks_failed += 1

    def upstream_call(self, ok: bool) -> None:
        with self._lock:
            self._upstream_calls += 1
            if not ok:
                self._upstream_failures += 1

    # --------------------------------------------------------------- report
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            count = max(self._latency_count, 1)
            p50 = self._percentile(0.50)
            p95 = self._percentile(0.95)
            p99 = self._percentile(0.99)
            top_paths = sorted(self._path_totals.items(), key=lambda item: item[1], reverse=True)[:10]
            return {
                "uptime_s": round(time.time() - self.started_at, 1),
                "requests": {
                    "total": sum(self._requests.values()),
                    "inflight": self._inflight,
                    "errors_5xx": self._errors,
                    "by_path": [{"path": path, "count": n} for path, n in top_paths],
                },
                "latency_ms": {
                    "avg": round(self._latency_sum_ms / count, 1),
                    "p50": p50,
                    "p95": p95,
                    "p99": p99,
                    "samples": self._latency_count,
                },
                "tasks": {
                    "started": self._tasks_started,
                    "completed": self._tasks_completed,
                    "failed": self._tasks_failed,
                },
                "webhooks": {
                    "delivered": self._webhooks_delivered,
                    "failed": self._webhooks_failed,
                },
                "upstream": {
                    "calls": self._upstream_calls,
                    "failures": self._upstream_failures,
                },
            }

    def _percentile(self, ratio: float) -> int:
        if not self._latency_count:
            return 0
        target = max(1, int(self._latency_count * ratio))
        seen = 0
        for bucket in LATENCY_BUCKETS:
            seen += self._latency_buckets.get(bucket, 0)
            if seen >= target:
                return bucket
        return LATENCY_BUCKETS[-1]


_metrics: Metrics | None = None


def get_metrics() -> Metrics:
    global _metrics
    if _metrics is None:
        _metrics = Metrics()
    return _metrics

