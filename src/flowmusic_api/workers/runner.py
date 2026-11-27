"""Background task runner: bounded queue, worker threads, event bus and webhooks.

The upstream client is synchronous (httpx plus a blocking SSE read), so jobs run
in a small thread pool. Every stage transition is persisted to SQLite and
published to the in-process event bus that feeds SSE clients and the dashboard.

Design notes
------------
* One ``TaskRunner`` per process; the queue is a plain ``queue.Queue`` shared by
  all worker threads.
* Workers never die: any unexpected exception is logged and the task is failed.
* Cancellation is cooperative: a cancelled task is skipped in the queue and its
  late upstream result is discarded.
* Progress is monotonic and stage based (see :mod:`flowmusic_api.progress`).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import queue
import threading
import time
import traceback
import uuid
from typing import Any

from ..database import Database
from ..engine.service import Engine
from ..errors import map_error
from ..metrics import get_metrics
from ..progress import PROGRESS_KIND_STAGE, stage_progress
from ..webhooks import deliver

logger = logging.getLogger(__name__)

#: Supabase access tokens are issued with a 3600 s lifetime. The keeper refreshes
#: once the remaining life drops below half of this, which guarantees at least
#: one successful rotation before expiry without polling the network constantly.
ACCESS_TOKEN_LIFETIME = 3600.0


# Progress callback kind -> (stage, human label)
STAGE_BY_PROGRESS_KIND: dict[str, str] = PROGRESS_KIND_STAGE

PUBLIC_PROGRESS_KINDS = {
    "job",
    "conversation",
    "text",
    "tool_call",
    "tool_return",
    "clip_ready",
    "clip_progress",
    "upload_checking",
    "removing_vocals",
    "complete",
}

TERMINAL_EVENTS = {"task.completed", "task.failed", "task.needs_input", "task.cancelled"}


class EventBus:
    """Fan-out of task events to SSE subscribers (thread -> asyncio safe)."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue]] = {}
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return sum(len(listeners) for listeners in self._subscribers.values())

    def subscribe(self, task_id: str) -> asyncio.Queue:
        channel: asyncio.Queue = asyncio.Queue(maxsize=1000)
        with self._lock:
            self._subscribers.setdefault(task_id, []).append(channel)
        return channel

    def unsubscribe(self, task_id: str, channel: asyncio.Queue) -> None:
        with self._lock:
            listeners = self._subscribers.get(task_id)
            if not listeners:
                return
            with contextlib.suppress(ValueError):
                listeners.remove(channel)
            if not listeners:
                self._subscribers.pop(task_id, None)

    def publish(self, task_id: str, event: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._subscribers.get(task_id, []))
        if not listeners or self._loop is None:
            return
        for listener in listeners:
            def _put(channel: asyncio.Queue = listener, payload=event) -> None:
                try:
                    channel.put_nowait(payload)
                except asyncio.QueueFull:
                    pass

            try:
                self._loop.call_soon_threadsafe(_put)
            except RuntimeError:
                pass


class TaskRunner:
    def __init__(
        self,
        engine: Engine,
        db: Database,
        bus: EventBus,
        *,
        max_workers: int = 2,
        webhook_secret: str = "",
        webhook_timeout: float = 15.0,
        webhook_max_attempts: int = 3,
        keepalive_interval: float = 1800.0,
    ) -> None:
        self.engine = engine
        self.db = db
        self.bus = bus
        self.webhook_secret = webhook_secret
        self.webhook_timeout = webhook_timeout
        self.webhook_max_attempts = max(1, webhook_max_attempts)
        self._queue: queue.Queue[str] = queue.Queue()
        self._workers: list[threading.Thread] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._max_workers = max(1, max_workers)
        self._stop = threading.Event()
        self._inflight: set[str] = set()
        self._inflight_lock = threading.Lock()
        # Access tokens live one hour and refresh tokens are single use. A service
        # that sits idle never rotates, which is how a perfectly good credential
        # silently dies. The keeper refreshes on a timer, not only on a request.
        self._keepalive_interval = max(0.0, keepalive_interval)
        self._keeper: threading.Thread | None = None

    # ---------------------------------------------------------------- lifecycle
    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self.bus.bind_loop(loop)

    def start(self) -> None:
        for index in range(self._max_workers):
            thread = threading.Thread(
                target=self._worker_loop,
                name=f"flowmusic-worker-{index}",
                daemon=True,
            )
            thread.start()
            self._workers.append(thread)
        if self._keepalive_interval > 0:
            self._keeper = threading.Thread(
                target=self._keepalive_loop,
                name="flowmusic-session-keeper",
                daemon=True,
            )
            self._keeper.start()
        logger.info("Task runner started with %d worker(s)", self._max_workers)

    def stop(self) -> None:
        self._stop.set()
        for _ in self._workers:
            self._queue.put("__stop__")
        for thread in self._workers:
            thread.join(timeout=2.0)
        self._workers.clear()
        if self._keeper is not None:
            self._keeper.join(timeout=2.0)
            self._keeper = None

    def snapshot(self) -> dict[str, Any]:
        with self._inflight_lock:
            inflight = sorted(self._inflight)
        return {
            "workers": len(self._workers),
            "max_workers": self._max_workers,
            "queued": self._queue.qsize(),
            "inflight": inflight,
            "sse_subscribers": self.bus.subscriber_count,
        }

    # ------------------------------------------------------------------ submit
    def submit(self, task_id: str) -> None:
        self._queue.put(task_id)

    # ------------------------------------------------------------------ worker
    def _keepalive_loop(self) -> None:
        """Rotate the session on a timer so an idle service stays signed in.

        Supabase access tokens last one hour and refresh tokens are single use.
        Refreshing only when a request arrives means a service that idles for
        longer than the token lifetime looks healthy while actually holding a
        dead credential.

        The decision is deliberately *not* ``needs_refresh``: that predicate is
        true only inside the final 60 seconds, so an idle keeper would have to
        wake up in that exact window. Instead we refresh once the token is older
        than half its lifetime, which bounds the work to two cheap rotations per
        hour and always leaves a wide margin before expiry.
        """
        from ..engine.auth import (
            auth_failure,
            clear_auth_failure,
            mark_auth_failure,
            refresh_under_lock,
        )

        while not self._stop.wait(self._keepalive_interval):
            if auth_failure()["reason"]:
                # Already known dead: retrying costs a round trip and cannot help.
                # A reimport or a restart clears the flag.
                continue
            try:
                current = self.engine.session()
                remaining = current.expires_at - time.time()
                if remaining > ACCESS_TOKEN_LIFETIME / 2:
                    continue
                fresh = refresh_under_lock(self.engine.fm, current.refresh_token)
                if not fresh.user:
                    fresh.user = current.user
                self.engine.store.save(fresh)
                clear_auth_failure()
                logger.info(
                    "Session keep-alive rotated the token (%ds of life left); next check in %.0fs",
                    int(remaining),
                    self._keepalive_interval,
                )
            except Exception as exc:  # noqa: BLE001 - never kill the keeper thread
                mark_auth_failure(f"keepalive_failed: {exc}")
                logger.error("Session keep-alive failed: %s", exc)

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                task_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if task_id == "__stop__":
                break
            with self._inflight_lock:
                self._inflight.add(task_id)
            try:
                self._execute(task_id)
            except Exception:  # noqa: BLE001 - never lose a worker
                logger.exception("Unhandled worker error for task %s", task_id)
            finally:
                with self._inflight_lock:
                    self._inflight.discard(task_id)

    # ----------------------------------------------------------------- execute
    def _execute(self, task_id: str) -> None:
        task = self.db.get_task(task_id)
        if not task:
            logger.warning("Task %s vanished before execution", task_id)
            return
        if task["status"] == "cancelled":
            logger.info("Skipping cancelled task %s", task_id)
            return
        try:
            request = json.loads(task["request_json"])
        except ValueError:
            request = {}
        kind = task["kind"]
        started = time.time()
        get_metrics().task_started()
        self._transition(task_id, "running", "starting", event_type="task.started")
        try:
            if kind == "music_generation":
                result = self.engine.generate(request, lambda k, d: self._progress(task_id, k, d))
            elif kind == "lyrics_generation":
                result = self.engine.generate_lyrics(
                    request.get("prompt", ""),
                    request.get("model"),
                    lambda k, d: self._progress(task_id, k, d),
                )
            elif kind == "conversation_reply":
                conversation_id = request.pop("conversation_id")
                result = self.engine.continue_conversation(
                    conversation_id,
                    request,
                    lambda k, d: self._progress(task_id, k, d),
                )
            elif kind == "tool_call":
                result = self.engine.run_tool(
                    request["tool_name"],
                    request.get("args") or {},
                    model=request.get("model"),
                    conversation_id=request.get("conversation_id"),
                    on_progress=lambda k, d: self._progress(task_id, k, d),
                )
            else:
                raise ValueError(f"Unknown task kind: {kind}")
            self._finish(task_id, result, started)
        except Exception as exc:  # noqa: BLE001 - mapped to a stable API error
            error = map_error(exc)
            logger.warning("Task %s failed: %s (%s)", task_id, error.message, error.code)
            logger.debug("%s", traceback.format_exc())
            self._fail(task_id, error)

    # ------------------------------------------------------------- transitions
    def _transition(self, task_id: str, status: str, stage: str, *, event_type: str,
                    data: dict | None = None) -> None:
        current = self.db.get_task(task_id)
        if current and current["status"] == "cancelled":
            return
        self.db.update_task(task_id, status=status, stage=stage)
        self.db.set_progress(task_id, stage_progress(stage), stage, status)
        self._emit(
            task_id,
            event_type,
            {"status": status, "stage": stage, "progress": stage_progress(stage), **(data or {})},
            stage,
        )

    def _progress(self, task_id: str, kind: str, data: dict[str, Any]) -> None:
        stage = STAGE_BY_PROGRESS_KIND.get(kind, "agent_working")
        task = self.db.get_task(task_id)
        if not task or task["status"] in ("completed", "failed", "cancelled", "needs_input"):
            return
        # Never move a task backwards from rendering to agent_working.
        if stage_progress(stage) < stage_progress(task["stage"]) and stage != "clip_ready":
            stage = task["stage"]
        progress = max(stage_progress(stage), float(task.get("progress") or 0))
        self.db.set_progress(task_id, progress, stage, "running")
        payload: dict[str, Any] = {"kind": kind, "progress": round(progress, 1)}
        if kind in PUBLIC_PROGRESS_KINDS:
            payload["data"] = _shrink(data)
        else:
            payload["data"] = {"summary": stage}
        if kind == "job" and isinstance(data.get("job_id"), str):
            payload["upstream_job_id"] = data["job_id"]
        self._emit(task_id, "task.progress", payload, stage)
        if kind == "conversation" and data.get("id"):
            self.db.update_task(task_id, conversation_id=data["id"])

    def _emit(self, task_id: str, event_type: str, data: dict[str, Any],
              stage: str | None = None) -> None:
        seq = self.db.add_event(task_id, event_type, data, stage)
        event = {
            "seq": seq,
            "task_id": task_id,
            "type": event_type,
            "stage": stage,
            "created_at": time.time(),
            "data": data,
        }
        self.bus.publish(task_id, event)

    def _finish(self, task_id: str, result: dict[str, Any], started: float) -> None:
        current = self.db.get_task(task_id)
        if current and current["status"] == "cancelled":
            logger.info("Task %s finished upstream after being cancelled", task_id)
            return
        status = result.get("status") or "completed"
        stage = "done" if status == "completed" else status
        now = time.time()
        self.db.update_task(
            task_id,
            status=status,
            stage=stage,
            progress=100.0,
            result_json=result,
            conversation_id=result.get("conversation_id"),
            completed_at=now,
            upstream_jobs=result.get("upstream_job_ids") or [],
        )
        get_metrics().task_finished(status == "completed")
        self._emit(
            task_id,
            f"task.{status}",
            {
                "status": status,
                "stage": stage,
                "progress": 100.0,
                "conversation_id": result.get("conversation_id"),
                "songs": result.get("songs") or [],
                "message": result.get("message"),
                "duration_s": round(now - started, 2),
            },
            stage,
        )
        self._schedule_webhook(task_id, status, result)

    def _fail(self, task_id: str, error) -> None:  # noqa: ANN001
        current = self.db.get_task(task_id)
        if current and current["status"] == "cancelled":
            return
        now = time.time()
        payload = error.payload()
        self.db.update_task(
            task_id,
            status="failed",
            stage="failed",
            progress=100.0,
            error_json=payload,
            completed_at=now,
        )
        get_metrics().task_finished(False)
        self._emit(task_id, "task.failed", {"status": "failed", "progress": 100.0, **payload}, "failed")
        self._schedule_webhook(task_id, "failed", payload)

    def _schedule_webhook(self, task_id: str, status: str, payload: dict[str, Any]) -> None:
        task = self.db.get_task(task_id)
        if not task or not task.get("webhook_url"):
            return
        if self._loop is None:
            return
        event = {
            "event": f"music.generation.{status}",
            "task_id": task_id,
            "status": status,
            "created_at": time.time(),
            "data": payload,
        }
        asyncio.run_coroutine_threadsafe(
            self._deliver_webhook(task["webhook_url"], event, task_id),
            self._loop,
        )

    async def _deliver_webhook(self, url: str, event: dict[str, Any], task_id: str) -> None:
        outcome = await asyncio.to_thread(
            deliver,
            url,
            event,
            secret=self.webhook_secret,
            timeout=self.webhook_timeout,
            attempts=self.webhook_max_attempts,
        )
        delivered = bool(outcome.get("delivered"))
        get_metrics().webhook_result(delivered)
        state = "delivered" if delivered else "failed"
        self.db.update_task(task_id, webhook_status=state, webhook_attempts=outcome.get("attempts", 0))
        self._emit(task_id, "task.webhook", {"webhook": outcome}, None)


def _shrink(data: dict[str, Any], limit: int = 1200) -> dict[str, Any]:
    """Trim oversized tool payloads so SSE frames stay small."""
    try:
        encoded = json.dumps(data, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return {"summary": str(data)[:limit]}
    if len(encoded) <= limit:
        return data
    return {"truncated": True, "preview": encoded[:limit]}


def new_task_id() -> str:
    return f"fm_{uuid.uuid4().hex[:16]}"


__all__ = ["EventBus", "TaskRunner", "new_task_id", "TERMINAL_EVENTS"]

