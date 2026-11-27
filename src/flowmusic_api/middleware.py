"""HTTP middleware: request ids, access logging, body limits and rate limiting."""

from __future__ import annotations

import logging
import time
import uuid
from collections import deque

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

from .metrics import get_metrics

logger = logging.getLogger("flowmusic_api.http")

UPLOAD_PATHS = ("/v1/music/uploads", "/v1/music/images", "/v1/media/videos/upload")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Attach a request id, enforce a body limit and record metrics."""

    def __init__(self, app, *, max_body_bytes: int, max_upload_bytes: int) -> None:
        super().__init__(app)
        self.max_body_bytes = max_body_bytes
        self.max_upload_bytes = max_upload_bytes

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = (request.headers.get("x-request-id") or uuid.uuid4().hex)[:64]
        request.state.request_id = request_id
        metrics = get_metrics()
        metrics.begin_request()

        limit = self.max_upload_bytes if any(p in request.url.path for p in UPLOAD_PATHS) else self.max_body_bytes
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > limit:
            metrics.end_request(request.method, _template(request), 413, 0)
            return JSONResponse(
                status_code=413,
                content={
                    "error": {
                        "type": "request_too_large",
                        "code": "payload_too_large",
                        "message": f"Request body exceeds the {limit} byte limit.",
                        "retryable": False,
                        "request_id": request_id,
                    }
                },
                headers={"X-Request-Id": request_id},
            )

        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration = (time.perf_counter() - started) * 1000
            metrics.end_request(request.method, _template(request), 500, duration)
            logger.exception("Unhandled error [%s] %s %s", request_id, request.method, request.url.path)
            raise
        duration = (time.perf_counter() - started) * 1000
        metrics.end_request(request.method, _template(request), response.status_code, duration)
        response.headers["X-Request-Id"] = request_id
        if request.url.path not in ("/health", "/ready"):
            logger.info(
                "%s %s %s %.1fms [%s]",
                request.method,
                request.url.path,
                response.status_code,
                duration,
                request_id,
            )
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Sliding-window per-client limiter. ``limit <= 0`` disables it."""

    def __init__(self, app, *, limit: int, window_seconds: float = 60.0) -> None:
        super().__init__(app)
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = None

    async def dispatch(self, request: Request, call_next) -> Response:
        if self.limit <= 0 or request.url.path in ("/health", "/ready"):
            return await call_next(request)
        import asyncio

        if self._lock is None:
            self._lock = asyncio.Lock()
        client = request.headers.get("x-api-key") or (request.client.host if request.client else "unknown")
        now = time.monotonic()
        async with self._lock:
            bucket = self._hits.setdefault(client, deque())
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = max(1, int(self.window - (now - bucket[0])))
                return JSONResponse(
                    status_code=429,
                    content={
                        "error": {
                            "type": "rate_limit_error",
                            "code": "client_rate_limited",
                            "message": f"More than {self.limit} requests in {int(self.window)}s.",
                            "retryable": True,
                            "retry_after": retry_after,
                        }
                    },
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now)
            if len(self._hits) > 10_000:  # bound memory under abuse
                for key in list(self._hits)[:1000]:
                    if not self._hits[key]:
                        self._hits.pop(key, None)
        return await call_next(request)


def _template(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path or "unmatched"

