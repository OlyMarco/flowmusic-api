"""Translate upstream (flowmusic-cli) errors into stable HTTP errors."""

from __future__ import annotations

from typing import Any

import httpx
from flowmusic_cli.errors import (
    ApiError,
    AuthExpired,
    Blocked,
    FmusicError,
    GenerationFailed,
    NetworkError,
    NoAccess,
    NotLoggedIn,
    OutOfCredits,
    RateLimited,
    ServerError,
    UsageError,
)


class ApiException(Exception):
    """An error that is safe to return to the API consumer."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        error_type: str = "api_error",
        hint: str | None = None,
        retryable: bool = False,
        upstream_status: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.error_type = error_type
        self.hint = hint
        self.retryable = retryable
        self.upstream_status = upstream_status
        self.extra = extra or {}

    def payload(self) -> dict[str, Any]:
        err: dict[str, Any] = {
            "type": self.error_type,
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.hint:
            err["hint"] = self.hint
        if self.upstream_status is not None:
            err["upstream_status"] = self.upstream_status
        err.update(self.extra)
        return {"error": err}


_STATUS_MAP: dict[type[FmusicError], tuple[int, str, bool]] = {
    UsageError: (400, "invalid_request", False),
    NotLoggedIn: (401, "not_logged_in", False),
    AuthExpired: (401, "session_expired", False),
    NoAccess: (403, "no_access", False),
    OutOfCredits: (402, "out_of_credits", False),
    RateLimited: (429, "rate_limited", True),
    Blocked: (422, "content_blocked", False),
    GenerationFailed: (502, "generation_failed", False),
    NetworkError: (502, "upstream_network_error", True),
    ServerError: (502, "upstream_server_error", True),
    ApiError: (502, "upstream_api_error", False),
}


def map_error(exc: BaseException) -> ApiException:
    """Convert any upstream/transport exception to an ApiException."""
    if isinstance(exc, ApiException):
        return exc
    for cls in type(exc).__mro__:
        if cls in _STATUS_MAP:
            status, code, retryable = _STATUS_MAP[cls]
            break
    else:
        if isinstance(exc, httpx.TimeoutException):
            return ApiException(
                504,
                "upstream_timeout",
                f"Timed out talking to FlowMusic: {exc.__class__.__name__}",
                error_type="upstream_error",
                retryable=True,
            )
        if isinstance(exc, httpx.HTTPError):
            return ApiException(
                502,
                "upstream_network_error",
                str(exc) or exc.__class__.__name__,
                error_type="upstream_error",
                retryable=True,
            )
        return ApiException(500, "internal_error", "Internal server error.", error_type="internal_error")

    detail = getattr(exc, "detail", None) or str(exc)
    hint = getattr(exc, "hint", None)
    upstream_status = getattr(exc, "status", None)

    # Preserve meaningful upstream status codes instead of flattening all
    # failures into 502: callers need to distinguish "not found" from "busy".
    if isinstance(exc, ApiError) and upstream_status in (400, 404, 409, 422):
        mapped_status = upstream_status
        mapped_code = {400: "upstream_bad_request", 404: "not_found",
                       409: "conflict", 422: "unprocessable"}[upstream_status]
        return ApiException(
            mapped_status,
            mapped_code,
            detail,
            error_type=type(exc).__name__,
            hint=hint,
            retryable=False,
            upstream_status=upstream_status,
        )

    return ApiException(
        status,
        code,
        detail,
        error_type=type(exc).__name__,
        hint=hint,
        retryable=retryable,
        upstream_status=upstream_status,
    )

