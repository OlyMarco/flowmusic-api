"""Estimated, monotonic progress derived from the real upstream task stage.

Upstream does not expose a reliable percentage for the whole job: the producer
can think for an unknown amount of time and rendering can take longer than
expected. We therefore publish coarse *stage-based* progress and always label it
as an estimate, while the dashboard also shows the raw stage and elapsed time.
"""

from __future__ import annotations

from typing import Any

STAGE_PROGRESS: dict[str, float] = {
    "queued": 0.0,
    "starting": 5.0,
    "uploading": 8.0,
    "upload_check": 12.0,
    "removing_vocals": 16.0,
    "agent_working": 20.0,
    "conversation_created": 22.0,
    "writing": 25.0,
    "tool_call": 30.0,
    "tool_result": 42.0,
    "agent_complete": 50.0,
    "rendering": 55.0,
    "clip_rendering": 60.0,
    "clip_ready": 80.0,
    "done": 100.0,
    "completed": 100.0,
    "needs_input": 100.0,
    "failed": 100.0,
    "cancelled": 100.0,
}

PROGRESS_KIND_STAGE: dict[str, str] = {
    "job": "agent_working",
    "conversation": "conversation_created",
    "text_delta": "writing",
    "text": "agent_working",
    "tool_call": "tool_call",
    "tool_return": "tool_result",
    "clip_ready": "clip_ready",
    "clip_progress": "clip_rendering",
    "upload_checking": "upload_check",
    "removing_vocals": "removing_vocals",
    "complete": "agent_complete",
}


def stage_progress(stage: str | None) -> float:
    if not stage:
        return 0.0
    return STAGE_PROGRESS.get(stage, 20.0)


def task_progress(task: dict[str, Any]) -> float:
    """Return the persisted progress, falling back to the stage mapping."""
    value = task.get("progress")
    if value is None:
        return stage_progress(task.get("stage"))
    return max(0.0, min(100.0, float(value)))


def progress_label(status: str, stage: str) -> str:
    if status == "queued":
        return "Queued"
    if status == "completed":
        return "Completed"
    if status == "failed":
        return "Failed"
    if status == "needs_input":
        return "Waiting for your reply"
    if status == "cancelled":
        return "Cancelled"
    return {
        "starting": "Starting worker",
        "agent_working": "Producer is working",
        "conversation_created": "Conversation created",
        "writing": "Writing",
        "tool_call": "Calling producer tool",
        "tool_result": "Tool returned",
        "agent_complete": "Producer finished",
        "rendering": "Rendering audio",
        "clip_rendering": "Rendering clip",
        "clip_ready": "Clip ready",
        "uploading": "Uploading audio",
        "upload_check": "Checking upload",
        "removing_vocals": "Removing vocals",
    }.get(stage, stage.replace("_", " ").title())

