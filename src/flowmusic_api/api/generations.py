"""Music generation, task inspection, cancellation and SSE progress streams."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse

from ..config import Settings
from ..database import TERMINAL_STATES, Database
from ..deps import get_bus, get_db, get_engine, get_runner, get_settings
from ..engine.service import Engine
from ..errors import ApiException
from ..presenters import sse_frame, task_to_public
from ..schemas import MusicGenerationRequest
from ..security import require_api_key
from ..workers.runner import TERMINAL_EVENTS, EventBus, TaskRunner, new_task_id

router = APIRouter(prefix="/v1/music", tags=["music"], dependencies=[Depends(require_api_key)])


def _validate_webhook(url: str | None) -> str | None:
    if not url:
        return None
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ApiException(400, "invalid_webhook", "webhook_url must start with http:// or https://")
    return url


@router.post("/generations", status_code=status.HTTP_202_ACCEPTED)
def create_generation(
    payload: MusicGenerationRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    engine: Engine = Depends(get_engine),
    db: Database = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> dict[str, Any]:
    """Queue a music generation job and return immediately with a task id."""
    if payload.count > settings.max_count:
        raise ApiException(400, "count_too_large", f"count must be <= {settings.max_count}")
    model = engine.resolve_model(payload.model)
    request_body = payload.model_dump(exclude_none=True)
    request_body["model"] = model
    task_id = new_task_id()
    db.create_task(
        task_id=task_id,
        kind="music_generation",
        model=model,
        prompt=payload.prompt,
        request=request_body,
        webhook_url=_validate_webhook(payload.webhook_url),
    )
    runner.submit(task_id)
    return task_to_public(db.get_task(task_id), request, include_result=False)


@router.get("/generations/{task_id}")
def get_generation(
    task_id: str,
    request: Request,
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    task = db.get_task(task_id)
    if not task or task["kind"] != "music_generation":
        raise ApiException(404, "task_not_found", f"Task {task_id} was not found.")
    return task_to_public(task, request)


@router.get("/tasks")
def list_tasks(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    kind: str | None = Query(default=None),
    conversation_id: str | None = Query(default=None),
    query: str | None = Query(default=None, description="Match task id or prompt."),
    active_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    tasks = db.list_tasks(
        status=status_filter,
        kind=kind,
        conversation_id=conversation_id,
        query=query,
        active_only=active_only,
        limit=limit,
        offset=offset,
    )
    return {
        "object": "list",
        "data": [task_to_public(task, request) for task in tasks],
        "total": db.count_tasks(status=status_filter, kind=kind),
        "stats": db.task_stats(),
        "limit": limit,
        "offset": offset,
    }


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request, db: Database = Depends(get_db)) -> dict[str, Any]:
    task = db.get_task(task_id)
    if not task:
        raise ApiException(404, "task_not_found", f"Task {task_id} was not found.")
    return task_to_public(task, request)


@router.get(
    "/tasks/{task_id}/events",
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "Server-sent events; resumes with Last-Event-ID.",
        }
    },
)
async def task_events(
    task_id: str,
    request: Request,
    last_event_id: str | None = Query(default=None, description="Resume after this event sequence."),
    follow: bool = Query(default=True, description="Keep the stream open until the task finishes."),
    db: Database = Depends(get_db),
    bus: EventBus = Depends(get_bus),
) -> StreamingResponse:
    task = db.get_task(task_id)
    if not task:
        raise ApiException(404, "task_not_found", f"Task {task_id} was not found.")

    after_seq = _parse_last_event_id(last_event_id or request.headers.get("last-event-id"))

    async def event_stream():
        seq = after_seq
        channel = bus.subscribe(task_id)
        try:
            for event in db.get_events(task_id, after_seq=seq):
                seq = event["seq"]
                yield sse_frame(event)
            current = db.get_task(task_id)
            if current and current["status"] in TERMINAL_STATES:
                return
            if not follow:
                return
            while True:
                try:
                    event = await asyncio.wait_for(channel.get(), timeout=15.0)
                except TimeoutError:
                    yield ": ping\n\n"
                    current = db.get_task(task_id)
                    if current and current["status"] in TERMINAL_STATES:
                        return
                    continue
                if event["seq"] <= seq:
                    continue
                seq = event["seq"]
                yield sse_frame(event)
                if event["type"] in TERMINAL_EVENTS:
                    return
        finally:
            bus.unsubscribe(task_id, channel)

    headers = {
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }
    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=headers)


def _parse_last_event_id(raw: str | None) -> int:
    if raw and raw.strip().isdigit():
        return int(raw.strip())
    return 0


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str, request: Request, db: Database = Depends(get_db)) -> dict[str, Any]:
    task = db.get_task(task_id)
    if not task:
        raise ApiException(404, "task_not_found", f"Task {task_id} was not found.")
    if task["status"] in TERMINAL_STATES:
        raise ApiException(409, "task_finished", f"Task is already {task['status']}.")
    # Upstream jobs cannot be interrupted reliably; we mark ours cancelled, skip
    # it if still queued, and discard the late upstream result.
    db.update_task(task_id, status="cancelled", stage="cancelled", progress=100.0)
    db.add_event(
        task_id,
        "task.cancelled",
        {"status": "cancelled", "stage": "cancelled", "progress": 100.0},
        "cancelled",
    )
    return task_to_public(db.get_task(task_id), request, include_result=False)


@router.delete("/tasks/{task_id}")
def delete_task(task_id: str, db: Database = Depends(get_db)) -> dict[str, Any]:
    """Remove a finished task and its event history from the local database."""
    task = db.get_task(task_id)
    if not task:
        raise ApiException(404, "task_not_found", f"Task {task_id} was not found.")
    if task["status"] not in TERMINAL_STATES:
        raise ApiException(409, "task_active", "Cancel the task before deleting it.")
    db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    return {"deleted": task_id}

