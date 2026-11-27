"""Serialisation helpers shared by routers and the dashboard.

All public task payloads use the same shape, whether they come from REST, SSE or
the dashboard, so clients only have to implement one parser.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from fastapi import Request

from .database import TERMINAL_STATES
from .progress import progress_label, task_progress


def base_url(request: Request | None) -> str:
    if request is not None:
        settings = request.app.state.settings
        if settings.public_base_url:
            return settings.public_base_url.rstrip("/")
        return str(request.base_url).rstrip("/")
    return ""


def task_to_public(
    task: dict[str, Any],
    request: Request | None,
    *,
    include_result: bool = True,
) -> dict[str, Any]:
    """Render a stored task row as the public API object."""
    result = None
    if include_result and task.get("result_json"):
        try:
            result = json.loads(task["result_json"])
        except ValueError:
            result = None
    error = None
    if task.get("error_json"):
        try:
            error = json.loads(task["error_json"])
        except ValueError:
            error = None
    upstream_jobs: list[str] = []
    if task.get("upstream_jobs"):
        try:
            upstream_jobs = json.loads(task["upstream_jobs"])
        except ValueError:
            upstream_jobs = []

    base = base_url(request)
    progress = task_progress(task)
    payload: dict[str, Any] = {
        "task_id": task["id"],
        "object": "music.task",
        "kind": task["kind"],
        "status": task["status"],
        "stage": task["stage"],
        "progress": progress,
        "progress_label": progress_label(task["status"], task["stage"]),
        "progress_is_estimate": True,
        "model": task.get("model"),
        "prompt": task.get("prompt"),
        "conversation_id": task.get("conversation_id"),
        "upstream_job_ids": upstream_jobs,
        "created_at": iso(task.get("created_at")),
        "updated_at": iso(task.get("updated_at")),
        "completed_at": iso(task.get("completed_at")),
        "elapsed_s": elapsed_seconds(task),
        "poll_url": f"{base}/v1/music/tasks/{task['id']}",
        "events_url": f"{base}/v1/music/tasks/{task['id']}/events",
        "is_terminal": task["status"] in TERMINAL_STATES,
    }
    if task.get("webhook_url"):
        payload["webhook"] = {
            "url": task["webhook_url"],
            "status": task.get("webhook_status"),
            "attempts": task.get("webhook_attempts"),
        }
    if include_result:
        payload["result"] = result
        payload["error"] = error
    return payload


def task_summary(task: dict[str, Any]) -> dict[str, Any]:
    """Compact task representation used by the dashboard."""
    progress = task_progress(task)
    songs = []
    if task.get("result_json"):
        try:
            songs = json.loads(task["result_json"]).get("songs") or []
        except (ValueError, AttributeError):
            songs = []
    return {
        "task_id": task["id"],
        "kind": task["kind"],
        "status": task["status"],
        "stage": task["stage"],
        "progress": progress,
        "progress_label": progress_label(task["status"], task["stage"]),
        "model": task.get("model"),
        "prompt": (task.get("prompt") or "")[:160],
        "conversation_id": task.get("conversation_id"),
        "created_at": iso(task.get("created_at")),
        "updated_at": iso(task.get("updated_at")),
        "elapsed_s": elapsed_seconds(task),
        "song_count": len(songs),
        "song_titles": [song.get("title") for song in songs if song.get("title")][:5],
        "webhook_status": task.get("webhook_status"),
    }


def elapsed_seconds(task: dict[str, Any]) -> float:
    import time

    started = task.get("created_at") or 0
    finished = task.get("completed_at")
    end = float(finished) if finished else time.time()
    return round(max(0.0, end - float(started)), 1) if started else 0.0


def iso(timestamp: float | None) -> str | None:
    if not timestamp:
        return None
    return datetime.fromtimestamp(timestamp, tz=UTC).isoformat().replace("+00:00", "Z")


def sse_frame(event: dict[str, Any]) -> str:
    payload = {
        "seq": event["seq"],
        "type": event["type"],
        "stage": event["stage"],
        "created_at": iso(event["created_at"]),
        "data": event["data"],
    }
    frame = f"id: {event['seq']}\nevent: {event['type']}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
    if payload["stage"]:
        progress = event["data"].get("progress")
        if progress is not None:
            frame += f": progress {progress}\n"
    return frame

