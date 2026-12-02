"""Session status, import and token rotation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from ..config import Settings
from ..deps import get_engine, get_settings
from ..engine.auth import (
    auth_failure,
    clear_auth_failure,
    import_session_if_needed,
    mark_auth_failure,
    refresh_under_lock,
    session_from_cookie_value,
    session_status,
    write_session_json,
)
from ..engine.service import Engine
from ..errors import ApiException
from ..security import require_api_key

router = APIRouter(
    prefix="/v1/account/session",
    tags=["account"],
    dependencies=[Depends(require_api_key)],
)


@router.get("")
def status(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return {"object": "account.session", **session_status(settings)}


@router.post("/reimport")
def reimport(
    force: bool = False,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Re-seed the stored session from the cookie file.

    ``force`` overwrites the stored session even when it still looks valid. It is
    also implied once upstream has rejected our refresh token: the stored file is
    then worthless, and refusing to overwrite would make recovery impossible.
    """
    outcome = import_session_if_needed(settings, force=force or bool(auth_failure()["reason"]))
    return {"object": "account.session", **outcome, **session_status(settings)}


@router.post("/refresh")
def force_refresh(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    """Force a Supabase token rotation. Rotating twice invalidates the first token."""
    try:
        current = engine.session()
    except Exception as exc:  # noqa: BLE001
        raise ApiException(401, "not_logged_in", f"No session available: {exc}") from exc
    try:
        fresh = refresh_under_lock(engine.fm, current.refresh_token)
    except Exception as exc:  # noqa: BLE001
        mark_auth_failure(f"refresh_rejected: {exc}")
        raise ApiException(401, "refresh_failed", f"Token refresh failed: {exc}") from exc
    if not fresh.user:
        fresh.user = current.user
    engine.store.save(fresh)
    clear_auth_failure()
    return {
        "object": "account.session",
        "refreshed": True,
        "email": fresh.email,
        "expires_at": fresh.expires_at,
    }


@router.post("/import")
def import_external(
    payload: dict[str, Any],
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Adopt credentials pasted by the user.

    Two shapes are accepted, so a caller never has to hand-split a chunked cookie:

    * ``{"value": "..."}`` — a raw ``base64-...`` blob, a ``Cookie:`` header, or
      a tab-separated export
    * ``{"access_token": "...", "refresh_token": "..."}`` — a ready session object

    Writing a session also clears any recorded auth failure, because the whole
    point of importing is to recover from a rejected credential.
    """
    if payload.get("value"):
        session = session_from_cookie_value(str(payload["value"]))
        result = write_session_json(settings, session.to_dict())
        return {"object": "account.session", **result, "email": session.email}

    if not payload.get("access_token") or not payload.get("refresh_token"):
        raise ApiException(
            400,
            "invalid_session",
            "Provide either {\"value\": \"...\"} or access_token and refresh_token.",
        )
    return {"object": "account.session", **write_session_json(settings, payload)}
