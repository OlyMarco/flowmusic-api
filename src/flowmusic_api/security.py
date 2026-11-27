"""API key authentication for all /v1 endpoints."""

from __future__ import annotations

import secrets

from fastapi import Header, HTTPException, Request


def _extract_key(authorization: str | None, x_api_key: str | None) -> str | None:
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()
    return None


async def require_api_key(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    """Validate the configured API key.

    When ``FLOWMUSIC_API_KEY`` is empty the service runs in local-development
    mode and accepts every request (a startup warning is logged).
    """
    settings = request.app.state.settings
    expected = (settings.api_key or "").strip()
    if not expected:
        return
    supplied = _extract_key(authorization, x_api_key)
    if not supplied or not secrets.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=401,
            detail={
                "error": {
                    "type": "authentication_error",
                    "code": "invalid_api_key",
                    "message": "Missing or invalid API key. Send X-API-Key or Authorization: Bearer <key>.",
                }
            },
            headers={"WWW-Authenticate": "Bearer"},
        )

