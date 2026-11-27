"""Status, metrics and maintenance."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from .. import __version__
from ..config import Settings
from ..database import Database
from ..deps import get_db, get_runner, get_settings
from ..engine.auth import session_status
from ..metrics import get_metrics
from ..resilience import get_breaker
from ..security import require_api_key
from ..workers.runner import TaskRunner

router = APIRouter(prefix="/v1", tags=["system"], dependencies=[Depends(require_api_key)])


@router.get("/status")
def system_status(
    settings: Settings = Depends(get_settings),
    db: Database = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> dict[str, Any]:
    stats = db.task_stats()
    return {
        "object": "system.status",
        "version": __version__,
        "session": session_status(settings),
        "tasks": stats,
        "active_tasks": stats["queued"] + stats["running"],
        "runner": runner.snapshot(),
        "circuit_breaker": get_breaker().snapshot(),
        "auth_required": settings.auth_required,
        "raw_proxy": settings.expose_raw_proxy,
        "dashboard": "/dashboard" if settings.dashboard_enabled else None,
    }


@router.get("/metrics")
def metrics() -> dict[str, Any]:
    return {"object": "system.metrics", **get_metrics().snapshot()}


@router.get("/tasks/stats")
def task_stats(db: Database = Depends(get_db)) -> dict[str, Any]:
    return {"object": "task.stats", **db.task_stats(), "events": db.event_count()}


@router.post("/maintenance/purge-events")
def purge_events(
    older_than_days: int | None = None,
    settings: Settings = Depends(get_settings),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    days = older_than_days if older_than_days is not None else settings.event_retention_days
    return {"purged": db.purge_events(days), "older_than_days": days}
