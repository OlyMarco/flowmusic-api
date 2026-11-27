"""Lyrics generation and conversation continuation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status

from ..deps import get_db, get_engine, get_runner
from ..engine.service import Engine
from ..errors import ApiException
from ..presenters import task_to_public
from ..schemas import ChatRequest, LyricsRequest
from ..security import require_api_key
from ..workers.runner import TaskRunner, new_task_id

router = APIRouter(prefix="/v1/music", tags=["music"], dependencies=[Depends(require_api_key)])


@router.post("/lyrics", status_code=status.HTTP_202_ACCEPTED)
def create_lyrics(
    payload: LyricsRequest,
    request: Request,
    engine: Engine = Depends(get_engine),
    db=Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> dict[str, Any]:
    model = engine.resolve_model(payload.model)
    request_body = {"prompt": payload.prompt, "model": model}
    task_id = new_task_id()
    db.create_task(
        task_id=task_id,
        kind="lyrics_generation",
        model=model,
        prompt=payload.prompt,
        request=request_body,
        webhook_url=payload.webhook_url,
    )
    runner.submit(task_id)
    task = db.get_task(task_id)
    return task_to_public(task, request, include_result=False)


@router.get("/conversations")
def list_conversations(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    conversations = engine.list_conversations(limit=limit, offset=offset)
    return {"object": "list", "data": conversations, "limit": limit, "offset": offset}


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    conversation = engine.get_conversation(conversation_id)
    clip_ids = engine.conversation_clip_ids(conversation_id)
    return {
        "object": "music.conversation",
        "id": conversation.get("id", conversation_id),
        "title": conversation.get("title"),
        "created_at": conversation.get("created_at"),
        "user_id": conversation.get("user_id"),
        "clip_ids": clip_ids,
        "message_count": len(conversation.get("messages") or []),
        "messages": conversation.get("messages") or [],
    }


@router.get("/conversations/{conversation_id}/messages")
def get_messages(
    conversation_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    messages = engine.conversation_messages(conversation_id, limit=limit)
    return {"object": "list", "data": messages}


@router.post("/conversations/{conversation_id}/messages", status_code=status.HTTP_202_ACCEPTED)
def continue_conversation(
    conversation_id: str,
    payload: ChatRequest,
    request: Request,
    engine: Engine = Depends(get_engine),
    db=Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> dict[str, Any]:
    model = engine.resolve_model(payload.model)
    request_body = payload.model_dump(exclude_none=True)
    request_body["model"] = model
    request_body["conversation_id"] = conversation_id
    task_id = new_task_id()
    db.create_task(
        task_id=task_id,
        kind="conversation_reply",
        model=model,
        prompt=payload.message,
        request=request_body,
        webhook_url=payload.webhook_url,
    )
    db.update_task(task_id, conversation_id=conversation_id)
    runner.submit(task_id)
    task = db.get_task(task_id)
    return task_to_public(task, request, include_result=False)


@router.patch("/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: str,
    payload: dict[str, Any],
    engine: Engine = Depends(get_engine),
) -> dict[str, Any]:
    title = (payload or {}).get("title")
    if not title:
        raise ApiException(400, "missing_title", "A title is required.")
    return engine.rename_conversation(conversation_id, str(title))


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    return engine.delete_conversation(conversation_id)

