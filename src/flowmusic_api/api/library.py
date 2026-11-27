"""Library features: playlists, projects, search, discovery, settings and the raw proxy."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from ..config import Settings
from ..deps import get_engine, get_settings
from ..engine.service import Engine
from ..errors import ApiException
from ..security import require_api_key

router = APIRouter(prefix="/v1", tags=["library"], dependencies=[Depends(require_api_key)])


# ------------------------------------------------------------------ playlists
@router.get("/playlists")
def list_playlists(
    ids: str | None = Query(default=None, description="Comma separated playlist ids; omit to list your own."),
    limit: int = Query(default=20, ge=1, le=100),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    playlist_ids = [p.strip() for p in (ids or "").split(",") if p.strip()]
    with engine.client() as client:
        if playlist_ids:
            payload = client.get("/playlists", playlist_ids=playlist_ids)
        else:
            user_id = engine.session().user_id
            if not user_id:
                raise ApiException(400, "missing_ids", "Provide playlist ids or sign in with a user id.")
            payload = client.get(f"/users/{user_id}/playlists", limit=limit)
    return {"object": "list", "data": payload}


@router.get("/playlists/following")
def following_playlists(
    limit: int = Query(default=20, ge=1, le=100),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get("/playlists/following", limit=limit) or {}
    return {"object": "list", "data": payload.get("playlists", [])}


@router.get("/playlists/trending/{period}")
def trending_playlists(
    period: str,
    limit: int = Query(default=20, ge=1, le=100),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    if period not in ("daily", "weekly", "monthly"):
        raise ApiException(400, "invalid_period", "period must be daily, weekly or monthly")
    with engine.client() as client:
        payload = client.get(f"/playlists/trending/{period}", limit=limit) or {}
    return {"object": "list", "data": payload.get("playlists", [])}


@router.post("/playlists")
def create_playlist(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        data = client.post("/playlists", payload or {})
    return {"object": "playlist", "data": data}


@router.post("/playlists/add")
def add_to_playlist(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    if not payload.get("playlist_id") or not payload.get("clip_ids"):
        raise ApiException(400, "invalid_request", "playlist_id and clip_ids are required.")
    with engine.client() as client:
        data = client.post("/playlists/add", payload)
    return {"object": "playlist", "data": data}


@router.post("/playlists/{playlist_id}/reorder")
def reorder_playlist(
    playlist_id: str,
    payload: dict[str, Any],
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    body = {"playlist_id": playlist_id, **payload}
    with engine.client() as client:
        data = client.post("/playlists/clips/reorder", body)
    return {"object": "playlist", "data": data}


@router.post("/playlists/{playlist_id}/favorite")
def favorite_playlist(playlist_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        client.post("/playlist/favorite", {"playlist_id": playlist_id, "set_favorite": True})
    return {"playlist_id": playlist_id, "is_favorited": True}


@router.delete("/playlists/{playlist_id}/favorite")
def unfavorite_playlist(playlist_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        client.post("/playlist/favorite", {"playlist_id": playlist_id, "set_favorite": False})
    return {"playlist_id": playlist_id, "is_favorited": False}


@router.get("/playlists/{playlist_id}")
def get_playlist(
    playlist_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        data = client.get(f"/playlists/{playlist_id}", limit=limit, offset=offset)
    return {"object": "playlist", "data": data}


@router.patch("/playlists/{playlist_id}")
def update_playlist(
    playlist_id: str,
    payload: dict[str, Any],
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        data = client.request("PATCH", f"/playlists/{playlist_id}", json=payload)
    return {"object": "playlist", "data": data}


@router.delete("/playlists/{playlist_id}")
def delete_playlist(playlist_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        client.request("DELETE", f"/playlists/{playlist_id}")
    return {"deleted": playlist_id}


@router.delete("/playlists/{playlist_id}/tracks")
def remove_playlist_tracks(
    playlist_id: str,
    payload: dict[str, Any],
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    clip_ids = payload.get("clip_ids") or []
    if not clip_ids:
        raise ApiException(400, "missing_clip_ids", "clip_ids is required")
    with engine.client() as client:
        data = client.request("DELETE", f"/playlists/{playlist_id}/songs", json={"clip_ids": clip_ids})
    return {"object": "playlist", "data": data}


@router.get("/users/{user_id}/playlists")
def user_playlists(
    user_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    public_only: bool = Query(default=True),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get(f"/users/{user_id}/playlists", limit=limit, public=public_only) or {}
    return {"object": "list", "data": payload.get("playlists", [])}


# ------------------------------------------------------------------- projects
@router.get("/projects")
def list_projects(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        data = client.get("/projects") or {}
    return {"object": "list", "data": data.get("projects", [])}


@router.post("/projects")
def create_project(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    if not payload.get("title"):
        raise ApiException(400, "missing_title", "title is required")
    body = {"title": payload["title"], "description": payload.get("description") or ""}
    with engine.client() as client:
        data = client.post("/projects", body)
    return {"object": "project", "data": data}


@router.get("/projects/{project_id}")
def get_project(project_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        data = client.get(f"/projects/{project_id}")
    return {"object": "project", "data": data}


@router.patch("/projects/{project_id}")
def update_project(
    project_id: str,
    payload: dict[str, Any],
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        data = client.request("PATCH", f"/projects/{project_id}", json=payload)
    return {"object": "project", "data": data}


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        client.request("DELETE", f"/projects/{project_id}")
    return {"deleted": project_id}


@router.get("/projects/{project_id}/clips")
def project_clip_ids(project_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        data = client.get(f"/projects/{project_id}/clips/ids")
    return {"project_id": project_id, "data": data}


@router.get("/projects/{project_id}/conversations")
def project_conversations(project_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        data = client.get(f"/projects/{project_id}/conversations")
    return {"project_id": project_id, "data": data}


@router.post("/projects/{project_id}/conversations")
def add_project_conversations(
    project_id: str,
    payload: dict[str, Any],
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        data = client.post(f"/projects/{project_id}/add", payload)
    return {"project_id": project_id, "data": data}


# ------------------------------------------------------------------ discovery
@router.get("/discover/clips")
def discover_clips(
    filter: str = Query(default="featured", pattern="^(live|featured|following|today|week|month|all)$"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        data = client.get(f"/featured/clips/{filter}", limit=limit, offset=offset)
    return {"object": "list", "data": data}


@router.get("/discover/playlists")
def discover_playlists(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        data = client.get("/featured/playlists") or {}
    return {"object": "list", "data": data.get("playlists", [])}


@router.get("/discover/videos")
def discover_videos(
    filter: str = Query(default="featured"),
    limit: int = Query(default=20, ge=1, le=100),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        data = client.get(f"/featured/videos/{filter}", limit=limit) or {}
    return {"object": "list", "data": data.get("data", [])}


@router.get("/discover/spaces")
def discover_spaces(
    filter: str = Query(default="featured"),
    limit: int = Query(default=20, ge=1, le=100),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        data = client.get(f"/featured/spaces/{filter}", limit=limit) or {}
    return {"object": "list", "data": data.get("data", [])}


@router.post("/search")
def search(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    kind = payload.get("type", "clips")
    if kind not in ("clips", "users", "playlists"):
        raise ApiException(400, "invalid_type", "type must be clips, users or playlists")
    body = {k: v for k, v in payload.items() if k != "type"}
    if not body.get("query"):
        raise ApiException(400, "missing_query", "query is required")
    with engine.client() as client:
        data = client.post(f"/search/{kind}", body)
    return {"object": "list", "data": data}


# -------------------------------------------------------------- libraries
@router.get("/library/audio")
def audio_library(
    asset_type: str = Query(default="Sound", pattern="^(Vocal|Stem|Sound)$"),
    limit: int = Query(default=20, ge=1, le=100),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get("/mono/library/audio", asset_type=asset_type, limit=limit) or {}
    return {"object": "list", "data": payload.get("data", [])}


@router.get("/library/lyrics")
def lyrics_library(
    limit: int = Query(default=20, ge=1, le=100),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get("/mono/library/text", asset_type="Lyrics", limit=limit) or {}
    return {"object": "list", "data": payload.get("data", [])}


@router.get("/spaces")
def list_spaces(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get("/spaces/get", limit=limit, offset=offset) or {}
    return {"object": "list", "data": payload.get("data", [])}


# ------------------------------------------------------------------- settings
@router.get("/settings")
def get_settings_bundle(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    paths = {
        "safe_mode": "/users/settings/safe-mode",
        "custom_instructions": "/users/settings/custom-instructions",
        "watermark": "/users/settings/enable-watermark",
        "onboarding": "/users/settings/onboarding",
        "memories_enabled": "/users/settings/memories-enabled",
        "push_preferences": "/users/settings/push-preferences",
    }
    result: dict[str, Any] = {}
    errors: dict[str, str] = {}
    with engine.client() as client:
        for key, path in paths.items():
            try:
                result[key] = client.get(path)
            except Exception as exc:  # noqa: BLE001
                errors[key] = str(exc)
    return {"object": "settings", "data": result, "errors": errors or None}


@router.patch("/settings/custom-instructions")
def set_custom_instructions(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    if "instructions" not in payload:
        raise ApiException(400, "missing_instructions", "instructions is required")
    with engine.client() as client:
        return client.request(
            "PATCH", "/users/settings/custom-instructions", json={"instructions": payload["instructions"]}
        )


@router.patch("/settings/safe-mode")
def set_safe_mode(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    if "safe_mode" not in payload:
        raise ApiException(400, "missing_safe_mode", "safe_mode is required")
    with engine.client() as client:
        return client.request("PATCH", "/users/settings/safe-mode", json={"safe_mode": bool(payload["safe_mode"])})


@router.patch("/settings/watermark")
def set_watermark(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    if "enable_watermark" not in payload:
        raise ApiException(400, "missing_enable_watermark", "enable_watermark is required")
    with engine.client() as client:
        return client.request(
            "PATCH", "/users/settings/enable-watermark",
            json={"enable_watermark": bool(payload["enable_watermark"])},
        )


@router.patch("/profile")
def update_profile(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        return client.request("PATCH", "/users/profile", json=payload)


@router.get("/profile")
def get_profile(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    user_id = engine.session().user_id
    with engine.client() as client:
        data = client.get(f"/users/profile/{user_id}")
        pinned = client.get(f"/users/{user_id}/clip-pins") or {}
    return {"object": "profile", "user_id": user_id, "data": data, "pinned_clips": pinned.get("pinned_clips", [])}


# ---------------------------------------------------------------- raw upstream
@router.get("/raw/endpoints")
def raw_endpoints(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    return {"object": "list", "data": engine.raw_public_endpoints()}


@router.api_route("/raw/{path:path}", methods=["GET", "POST", "PATCH", "DELETE"], include_in_schema=False)
async def raw_proxy(
    path: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    """Transparent authenticated proxy for upstream endpoints without a typed wrapper.

    Disabled with FLOWMUSIC_EXPOSE_RAW_PROXY=false; admin/cron/auth/webhook/ws
    paths are always blocked.
    """

    if not settings.expose_raw_proxy:
        raise ApiException(404, "raw_proxy_disabled", "The raw upstream proxy is disabled.")
    body: Any = None
    if request.method in ("POST", "PATCH", "DELETE"):
        raw = await request.body()
        if raw:
            try:
                body = json.loads(raw)
            except ValueError as exc:
                raise ApiException(400, "invalid_json", "Request body must be JSON.") from exc
        elif request.method == "DELETE":
            body = {}
    params = dict(request.query_params)
    upstream_status, payload = engine.raw_request(request.method, path, params=params, body=body)
    if isinstance(payload, dict) and "detail" in payload and upstream_status >= 400:
        raise ApiException(
            upstream_status,
            "upstream_error",
            str(payload["detail"]),
            upstream_status=upstream_status,
        )
    return {"object": "upstream", "status": upstream_status, "data": payload}

