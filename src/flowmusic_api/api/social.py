"""Social reads: followers, following, follow state, public profiles, clip pins."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from ..deps import get_engine
from ..engine.service import Engine
from ..security import require_api_key

router = APIRouter(prefix="/v1/social", tags=["social"], dependencies=[Depends(require_api_key)])


@router.get("/users/{user_id}")
def public_profile(user_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        profile = client.get(f"/users/profile/{user_id}")
        username = None
        try:
            username = client.post("/usernames/get", {"user_ids": [user_id]})
        except Exception:  # noqa: BLE001 - username lookup is optional
            username = None
        stats = None
        try:
            stats = client.post("/users/stats", {"user_uids": [user_id]})
        except Exception:  # noqa: BLE001
            stats = None
    return {"object": "social.profile", "user_id": user_id, "profile": profile,
            "username": username, "stats": stats}


@router.get("/users/{user_id}/clips")
def public_clips(
    user_id: str,
    limit: int = 20,
    offset: int = 0,
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get(f"/clips/user/{user_id}", public_only=True, limit=limit, offset=offset) or {}
    return {"object": "list", "data": payload.get("clips", []), "limit": limit, "offset": offset}


@router.get("/users/{user_id}/followers")
def followers(user_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get(f"/followers/{user_id}") or {}
    return {"object": "list", "data": payload.get("followers", [])}


@router.get("/users/{user_id}/following")
def following(user_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get(f"/following/{user_id}") or {}
    return {"object": "list", "data": payload.get("following", [])}


@router.get("/users/{user_id}/is-following")
def is_following(user_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get(f"/follow/{user_id}") or {}
    return {"user_id": user_id, "following": bool(payload.get("following"))}


@router.get("/users/{user_id}/clip-pins")
def clip_pins(user_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get(f"/users/{user_id}/clip-pins") or {}
    return {"object": "list", "data": payload.get("pinned_clips", [])}


@router.get("/usernames/{username}")
def user_by_username(username: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        return client.get(f"/usernames/{username}")


@router.post("/users/{user_id}/follow")
def follow_user(
    user_id: str,
    follow: bool = True,
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    """Follow / unfollow a user (upstream takes ``follow`` as a query parameter)."""
    with engine.client() as client:
        client.post(f"/follow/{user_id}", params={"follow": "true" if follow else "false"})
    return {"user_id": user_id, "following": follow}

