"""Audio uploads (multipart and URL import)."""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse

from ..config import Settings
from ..deps import get_engine, get_settings
from ..engine.service import Engine
from ..errors import ApiException
from ..schemas import UrlImportRequest
from ..security import require_api_key

router = APIRouter(prefix="/v1/music", tags=["uploads"], dependencies=[Depends(require_api_key)])

MAX_BYTES = 40 * 1024 * 1024
ALLOWED_SUFFIXES = {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".aac", ".webm"}


@router.post("/uploads")
async def upload_audio(
    file: UploadFile = File(...),
    remove_vocals: bool = Form(default=False),
    settings: Settings = Depends(get_settings),
    engine: Engine = Depends(get_engine),
) -> JSONResponse:
    suffix = Path(file.filename or "upload.mp3").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ApiException(400, "unsupported_audio_type",
                           f"Unsupported audio type '{suffix}'. Allowed: {', '.join(sorted(ALLOWED_SUFFIXES))}.")
    target_dir = settings.cache_dir / "uploads"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{uuid.uuid4().hex}{suffix}"
    size = 0
    try:
        with target.open("wb") as handle:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ApiException(413, "file_too_large", "FlowMusic uploads are limited to 40 MB.")
                handle.write(chunk)
        result = engine.upload_file(target, remove_vocals=remove_vocals)
    finally:
        await file.close()
        target.unlink(missing_ok=True)
    return JSONResponse({"object": "music.upload", **result})


@router.post("/uploads/from-url")
def upload_from_url(payload: UrlImportRequest, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    result = engine.import_audio_url(payload.url, remove_vocals=payload.remove_vocals)
    return {"object": "music.upload", **result}


@router.post("/images")
async def upload_image(
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    """Upload cover art / reference image (multipart). Returns an image_id and URL."""
    suffix = Path(file.filename or "image.jpg").suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise ApiException(400, "unsupported_image_type", "Allowed image types: jpg, jpeg, png, webp.")
    target_dir = settings.cache_dir / "images"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{uuid.uuid4().hex}{suffix}"
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}[suffix]
    try:
        content = await file.read()
        if len(content) > 10 * 1024 * 1024:
            raise ApiException(413, "file_too_large", "Images are limited to 10 MB.")
        target.write_bytes(content)
        with engine.client() as client:
            response = client._send(  # noqa: SLF001 - upstream multipart helper
                "POST",
                "/image/upload",
                files={"file": (target.name, content, mime)},
            )
            payload = response.json() or {}
    finally:
        await file.close()
        target.unlink(missing_ok=True)
    image_id = payload.get("image_id") or payload.get("id")
    if not image_id:
        raise ApiException(502, "image_upload_failed", f"Unexpected upstream response: {payload}")
    return {
        "object": "music.image",
        "image_id": image_id,
        "image_url": f"https://storage.googleapis.com/producer-app-public/assets/{image_id}.jpg",
    }


_ = tempfile

