"""SQLite persistence for tasks, events, webhook state and the media cache.

The store is deliberately dependency-free: one WAL database, one connection per
thread, and small, explicit queries. It is safe to call from the FastAPI thread
pool and from generation worker threads at the same time.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS tasks (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL,
    status          TEXT NOT NULL,
    stage           TEXT NOT NULL,
    progress        REAL NOT NULL DEFAULT 0,
    model           TEXT,
    prompt          TEXT,
    request_json    TEXT NOT NULL,
    conversation_id TEXT,
    upstream_jobs   TEXT NOT NULL DEFAULT '[]',
    result_json     TEXT,
    error_json      TEXT,
    webhook_url     TEXT,
    webhook_status  TEXT,
    webhook_attempts INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    completed_at    REAL
);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_conversation ON tasks(conversation_id);

CREATE TABLE IF NOT EXISTS task_events (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    type       TEXT NOT NULL,
    stage      TEXT,
    data_json  TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_task ON task_events(task_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_created ON task_events(created_at);

"""

TERMINAL_STATES = {"completed", "failed", "needs_input", "cancelled"}
ACTIVE_STATES = {"queued", "running"}


class Database:
    """Small thread-safe SQLite wrapper (one connection per thread)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._local = threading.local()
        self._schema_lock = threading.Lock()
        self._initialized = False

    # ------------------------------------------------------------------ core
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=30000")
            self._local.conn = conn
            if not self._initialized:
                with self._schema_lock:
                    if not self._initialized:
                        conn.executescript(SCHEMA)
                        self._migrate(conn)
                        self._initialized = True
        return conn

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Additive migrations for databases created by older builds."""
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        if "progress" not in columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN progress REAL NOT NULL DEFAULT 0")
            conn.execute(
                """UPDATE tasks SET progress = CASE
                       WHEN status IN ('completed', 'failed', 'cancelled', 'needs_input') THEN 100
                       ELSE 0 END"""
            )

    def execute(self, sql: str, params: tuple | dict = ()) -> None:
        self._conn().execute(sql, params)

    def query_all(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        return list(self._conn().execute(sql, params).fetchall())

    def query_one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        return self._conn().execute(sql, params).fetchone()

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # ------------------------------------------------------------------ tasks
    def create_task(
        self,
        *,
        task_id: str,
        kind: str,
        model: str | None,
        prompt: str | None,
        request: dict[str, Any],
        webhook_url: str | None = None,
        status: str = "queued",
        stage: str = "queued",
    ) -> None:
        now = time.time()
        self.execute(
            """INSERT INTO tasks (id, kind, status, stage, progress, model, prompt, request_json,
                                  webhook_url, created_at, updated_at)
               VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)""",
            (task_id, kind, status, stage, model, prompt, json.dumps(request, ensure_ascii=False),
             webhook_url, now, now),
        )

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        return dict(row) if row else None

    def list_tasks(
        self,
        *,
        status: str | None = None,
        conversation_id: str | None = None,
        kind: str | None = None,
        query: str | None = None,
        active_only: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("status = ?")
            params.append(status)
        if active_only:
            where.append("status IN ('queued', 'running')")
        if conversation_id:
            where.append("conversation_id = ?")
            params.append(conversation_id)
        if kind:
            where.append("kind = ?")
            params.append(kind)
        if query:
            where.append("(id LIKE ? OR prompt LIKE ?)")
            params.extend([f"%{query}%", f"%{query}%"])
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        rows = self.query_all(
            f"SELECT * FROM tasks {clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        )
        return [dict(r) for r in rows]

    def count_tasks(self, *, status: str | None = None, kind: str | None = None) -> int:
        where: list[str] = []
        params: list[Any] = []
        if status:
            where.append("status = ?")
            params.append(status)
        if kind:
            where.append("kind = ?")
            params.append(kind)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        row = self.query_one(f"SELECT COUNT(*) AS n FROM tasks {clause}", tuple(params))
        return int(row["n"]) if row else 0

    def update_task(self, task_id: str, **fields: Any) -> None:
        if not fields:
            return
        sets = ", ".join(f"{key} = ?" for key in fields)
        values = []
        for key, value in fields.items():
            if key in ("result_json", "error_json") and value is not None and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            elif key == "upstream_jobs" and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            values.append(value)
        values.extend([time.time(), task_id])
        self.execute(f"UPDATE tasks SET {sets}, updated_at = ? WHERE id = ?", tuple(values))

    def set_progress(self, task_id: str, progress: float, stage: str, status: str = "running") -> None:
        """Move a task forward; progress never goes backwards."""
        self.execute(
            """UPDATE tasks SET progress = MAX(progress, ?), stage = ?, status = ?, updated_at = ?
               WHERE id = ? AND status NOT IN ('completed', 'failed', 'cancelled', 'needs_input')""",
            (round(float(progress), 1), stage, status, time.time(), task_id),
        )

    def active_task_count(self) -> int:
        row = self.query_one("SELECT COUNT(*) AS n FROM tasks WHERE status IN ('queued', 'running')")
        return int(row["n"]) if row else 0

    def task_stats(self) -> dict[str, int]:
        rows = self.query_all("SELECT status, COUNT(*) AS n FROM tasks GROUP BY status")
        counts = {row["status"]: int(row["n"]) for row in rows}
        return {
            "total": sum(counts.values()),
            "queued": counts.get("queued", 0),
            "running": counts.get("running", 0),
            "completed": counts.get("completed", 0),
            "failed": counts.get("failed", 0),
            "needs_input": counts.get("needs_input", 0),
            "cancelled": counts.get("cancelled", 0),
        }

    def recover_orphaned_tasks(self) -> int:
        """Mark tasks left running by a previous process as failed."""
        row = self.query_one("SELECT COUNT(*) AS n FROM tasks WHERE status IN ('queued', 'running')")
        count = int(row["n"]) if row else 0
        if count:
            self.execute(
                """UPDATE tasks SET status = 'failed', stage = 'interrupted', progress = 100,
                          error_json = ?, updated_at = ?
                   WHERE status IN ('queued', 'running')""",
                (
                    json.dumps(
                        {
                            "error": {
                                "type": "interrupted",
                                "code": "service_restarted",
                                "message": "The API service restarted while this task was running.",
                                "retryable": True,
                            }
                        }
                    ),
                    time.time(),
                ),
            )
        return count

    # ----------------------------------------------------------------- events
    def add_event(self, task_id: str, event_type: str, data: dict[str, Any], stage: str | None = None,
                  *, created_at: float | None = None) -> int:
        cur = self._conn().execute(
            "INSERT INTO task_events (task_id, type, stage, data_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (task_id, event_type, stage, json.dumps(data, ensure_ascii=False), created_at or time.time()),
        )
        return int(cur.lastrowid or 0)

    def get_events(self, task_id: str, after_seq: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        rows = self.query_all(
            "SELECT * FROM task_events WHERE task_id = ? AND seq > ? ORDER BY seq LIMIT ?",
            (task_id, after_seq, limit),
        )
        out = []
        for row in rows:
            item = dict(row)
            try:
                item["data"] = json.loads(item.pop("data_json"))
            except ValueError:
                item["data"] = {}
            out.append(item)
        return out

    def latest_event_seq(self, task_id: str) -> int:
        row = self.query_one("SELECT MAX(seq) AS seq FROM task_events WHERE task_id = ?", (task_id,))
        return int(row["seq"]) if row and row["seq"] is not None else 0

    def event_count(self, task_id: str | None = None) -> int:
        if task_id:
            row = self.query_one("SELECT COUNT(*) AS n FROM task_events WHERE task_id = ?", (task_id,))
        else:
            row = self.query_one("SELECT COUNT(*) AS n FROM task_events")
        return int(row["n"]) if row else 0

    def purge_events(self, older_than_days: int) -> int:
        if older_than_days <= 0:
            return 0
        cutoff = time.time() - older_than_days * 86400
        row = self.query_one("SELECT COUNT(*) AS n FROM task_events WHERE created_at < ?", (cutoff,))
        count = int(row["n"]) if row else 0
        if count:
            self.execute("DELETE FROM task_events WHERE created_at < ?", (cutoff,))
        return count
