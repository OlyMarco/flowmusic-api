"""Clip library: list, detail, update, download, stems, favourites."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from ..config import Settings
from ..deps import get_engine, get_settings
from ..engine.service import Engine, clip_to_public, clip_update_fields
from ..errors import ApiException
from ..schemas import ClipUpdateRequest
from ..security import require_api_key

router = APIRouter(prefix="/v1/music", tags=["clips"], dependencies=[Depends(require_api_key)])

MEDIA_TYPES = {
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
}


@router.get("/clips")
def list_clips(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    clips = engine.list_clips(limit=limit, offset=offset)
    return {"object": "list", "data": clips, "limit": limit, "offset": offset}


@router.post("/clips/batch")
def batch_clips(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    """Fetch metadata for several clips in one call."""
    clip_ids = payload.get("clip_ids") or []
    if not clip_ids:
        raise ApiException(400, "missing_clip_ids", "clip_ids must contain at least one id.")
    with engine.client() as client:
        found = client.get_clips(list(clip_ids))
    return {
        "object": "list",
        "data": [clip_to_public(c) for c in found.values()],
        "missing": [cid for cid in clip_ids if cid not in found],
    }


@router.get("/clips/favorites")
def favorite_clips(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    clips = engine.favorites(limit=limit, offset=offset)
    return {"object": "list", "data": clips, "limit": limit, "offset": offset}


@router.get("/clips/{clip_id}")
def get_clip(clip_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    return engine.get_clip(clip_id)


@router.patch("/clips/{clip_id}")
def update_clip(
    clip_id: str,
    payload: ClipUpdateRequest,
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    data = payload.model_dump(exclude_none=True)
    if data.get("is_favorite") is not None:
        engine.set_favorite(clip_id, bool(data["is_favorite"]))
    if "preference_state" in data:
        engine.set_preference(clip_id, data["preference_state"])
    update = clip_update_fields(data)
    if update:
        return engine.update_clip(clip_id, **update)
    return engine.get_clip(clip_id)


@router.delete("/clips/{clip_id}")
def delete_clip(clip_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    return engine.delete_clips([clip_id])


@router.post("/clips/delete")
def delete_clips(payload: dict[str, Any], engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    clip_ids = payload.get("clip_ids") or []
    if not clip_ids:
        raise ApiException(400, "missing_clip_ids", "clip_ids must contain at least one id.")
    return engine.delete_clips(list(clip_ids))


@router.post("/clips/{clip_id}/favorite")
def favorite_clip(clip_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    return engine.set_favorite(clip_id, True)


@router.delete("/clips/{clip_id}/favorite")
def unfavorite_clip(clip_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    return engine.set_favorite(clip_id, False)


@router.get("/clips/{clip_id}/download")
def download_clip(
    clip_id: str,
    format: str = Query(default="m4a", pattern="^(m4a|wav|cover)$"),
    engine: Engine = Depends(get_engine),
) -> FileResponse:
    path, media_type = engine.download_clip_file(clip_id, fmt=format)
    filename = f"{clip_id}.{ 'jpg' if format == 'cover' else path.suffix.lstrip('.') }"
    return FileResponse(path, media_type=media_type, filename=filename)


@router.get("/clips/{clip_id}/urls")
def clip_urls(
    clip_id: str,
    format: str = Query(default="both", pattern="^(m4a|wav|both)$"),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    return engine.download_clip_urls(clip_id, fmt=format)


@router.get("/clips/{clip_id}/transcription")
def transcription(clip_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    return engine.transcription(clip_id)


@router.post("/clips/{clip_id}/stems")
def stems(
    clip_id: str,
    settings: Settings = Depends(get_settings),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    """Split a clip into vocals, drums, bass and other (the first call can take a minute)."""
    raw = engine.stems(clip_id)
    out_dir = settings.cache_dir / "stems" / clip_id
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for name, encoded in raw.items():
        try:
            data = base64.b64decode(encoded)
        except (ValueError, TypeError):
            continue
        suffix = _sniff_ext(data)
        path = out_dir / f"{name}{suffix}"
        path.write_bytes(data)
        files.append({
            "name": name,
            "bytes": len(data),
            "download_url": f"/v1/music/clips/{clip_id}/stems/{name}",
        })
    return {"clip_id": clip_id, "stems": files}


@router.get("/clips/{clip_id}/stems/{stem_name}")
def download_stem(
    clip_id: str,
    stem_name: str,
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    out_dir = settings.cache_dir / "stems" / clip_id
    if not out_dir.exists():
        raise ApiException(404, "stems_not_ready", "Run POST /v1/music/clips/{id}/stems first.")
    for path in out_dir.glob(f"{stem_name}.*"):
        media_type = MEDIA_TYPES.get(path.suffix, "application/octet-stream")
        return FileResponse(path, media_type=media_type, filename=path.name)
    raise ApiException(404, "stem_not_found", f"Stem '{stem_name}' was not found for clip {clip_id}.")


@router.get("/clips/{clip_id}/lineage")
def lineage(clip_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    with engine.client() as client:
        payload = client.get(f"/mono/clips/{clip_id}/lineage")
    return {"clip_id": clip_id, "lineage": payload}


def _sniff_ext(data: bytes) -> str:
    if len(data) > 8 and data[4:8] == b"ftyp":
        return ".m4a"
    if data[:4] == b"RIFF":
        return ".wav"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3"):
        return ".mp3"
    if data[:4] == b"fLaC":
        return ".flac"
    return ".bin"


_ = Path

