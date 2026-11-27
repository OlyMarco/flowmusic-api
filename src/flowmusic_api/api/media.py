"""Media extras: music videos (list, status, clip-to-video, generate) and quota."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, status

from ..deps import get_engine
from ..engine.service import Engine
from ..errors import ApiException
from ..security import require_api_key

router = APIRouter(prefix="/v1/media", tags=["media"], dependencies=[Depends(require_api_key)])

VIDEO_INPUT_KEYS = {
    "image_id",
    "prompt",
    "aspect_ratio",
    "resolution",
    "negative_prompt",
    "clip_id",
    "start_s",
    "end_s",
    "likeness_image_url",
    "style_image_url",
}


@router.get("/videos")
def list_videos(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get("/music-videos/get", limit=limit, offset=offset) or {}
    return {"object": "list", "data": payload.get("data", []), "limit": limit, "offset": offset}


@router.get("/videos/quota")
def social_quota(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        return client.get("/music-video/social-quota")


@router.get("/videos/{video_id}")
def get_video(video_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        return client.get(f"/music-video/get/{video_id}")


@router.get("/videos/{video_id}/status")
def video_status(video_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        return client.get(f"/music-video/{video_id}/status")


@router.delete("/videos/{video_id}")
def delete_video(video_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        client.request("DELETE", f"/music-video/{video_id}")
    return {"deleted": video_id}


@router.post("/videos/{video_id}/favorite")
def favorite_video(video_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        client.post("/music-video/favorite", {"video_id": video_id, "set_favorite": True})
    return {"video_id": video_id, "is_favorited": True}


@router.delete("/videos/{video_id}/favorite")
def unfavorite_video(video_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        client.post("/music-video/favorite", {"video_id": video_id, "set_favorite": False})
    return {"video_id": video_id, "is_favorited": False}


@router.post("/clips/{clip_id}/video", status_code=status.HTTP_202_ACCEPTED)
def render_clip_video(clip_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    """Ask FlowMusic to render the shareable video for a clip.

    Progress is polled at ``/v1/media/clips/{clip_id}/video-status``.
    """
    with engine.client() as client:
        payload = client.post("/video/clip", {"clip_id": clip_id}) or {}
    if not payload.get("job_id"):
        raise ApiException(502, "video_failed", "Upstream did not return a video job id.")
    return {
        "object": "media.video_job",
        "clip_id": clip_id,
        "video_job_id": payload["job_id"],
        "status_url": f"/v1/media/clips/{clip_id}/video-status",
    }


@router.get("/clips/{clip_id}/video-status")
def clip_video_status(clip_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        return client.get(f"/video/clip/{clip_id}/status")


@router.post("/videos/generate", status_code=status.HTTP_202_ACCEPTED)
def generate_video(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    """Generate a music video (needs an image_id from POST /v1/images)."""
    if not payload.get("image_id") or not payload.get("prompt"):
        raise ApiException(400, "invalid_request", "image_id and prompt are required")
    body = {k: payload[k] for k in VIDEO_INPUT_KEYS if k in payload}
    with engine.client() as client:
        return client.post("/video/generate", body)


@router.post("/videos/upload", status_code=status.HTTP_202_ACCEPTED)
def upload_video(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        return client.post("/video/upload", payload)


@router.get("/videos/status/{video_id}")
def video_status_alias(video_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        return client.get(f"/video/status/{video_id}")

