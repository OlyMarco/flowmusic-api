"""Smoke tests for the FlowMusic API service.

The suite never touches the real FlowMusic account: it uses a temporary data
directory, an in-memory SQLite database and monkeypatched engine methods.

Run with:  .venv/Scripts/python -m pytest tests -q
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flowmusic_api.config import Settings
from flowmusic_api.main import create_app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = Settings(
        data_dir=tmp_path / "data",
        cookie_file=tmp_path / "cookie",
        api_key="test-key",
        profile="default",
        max_concurrent_jobs=1,
        dashboard_enabled=False,
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        engine = app.state.engine
        monkeypatch.setattr(
            engine,
            "models",
            lambda refresh=False: [
                {
                    "id": "Lyria 3.5",
                    "object": "music.model",
                    "name": "Lyria 3.5",
                    "description": "flagship",
                    "version": "producer",
                    "is_default": True,
                    "paid_tiers_only": False,
                    "max_upload_duration": 240.0,
                    "max_upload_bytes": 41943040,
                }
            ],
        )
        monkeypatch.setattr(engine, "resolve_model", lambda requested: requested or "Lyria 3.5")
        yield test_client


def auth() -> dict[str, str]:
    return {"X-API-Key": "test-key"}


def wait_for_terminal(client: TestClient, task_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    task: dict = {}
    while time.time() < deadline:
        task = client.get(f"/v1/music/tasks/{task_id}", headers=auth()).json()
        if task["is_terminal"]:
            return task
        time.sleep(0.05)
    return task


# --------------------------------------------------------------------- basics
def test_health_and_status(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "ok"
    status = client.get("/v1/status", headers=auth())
    assert status.status_code == 200
    body = status.json()
    assert body["auth_required"] is True
    assert body["tasks"]["total"] == 0
    assert "runner" in body


def test_ready_endpoint_reports_checks(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code in (200, 503)
    body = response.json()
    assert set(body["checks"]) == {"session", "upstream", "workers"}


def test_api_key_required(client: TestClient) -> None:
    response = client.get("/v1/models")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"
    assert "request_id" in response.json()["error"]


def test_models_and_suggestions(client: TestClient) -> None:
    payload = client.get("/v1/models", headers=auth()).json()
    assert payload["default"] == "Lyria 3.5"
    assert payload["data"][0]["id"] == "Lyria 3.5"

    missing = client.get("/v1/models/nope", headers=auth())
    assert missing.status_code == 404


def test_metrics_endpoint(client: TestClient) -> None:
    client.get("/v1/models", headers=auth())
    metrics = client.get("/v1/metrics", headers=auth()).json()
    assert metrics["object"] == "system.metrics"
    assert metrics["requests"]["total"] >= 1
    assert metrics["latency_ms"]["samples"] >= 1


# ---------------------------------------------------------------- generation
def test_generation_validation(client: TestClient) -> None:
    blank = client.post("/v1/music/generations", headers=auth(), json={"prompt": "  "})
    assert blank.status_code == 422
    assert blank.json()["error"]["code"] == "validation_failed"

    chat_count = client.post(
        "/v1/music/generations",
        headers=auth(),
        json={"prompt": "lofi", "mode": "chat", "count": 2},
    )
    assert chat_count.status_code == 422

    too_many = client.post(
        "/v1/music/generations",
        headers=auth(),
        json={"prompt": "lofi", "mode": "direct", "count": 9},
    )
    assert too_many.status_code == 422


def test_generation_task_lifecycle(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = client.app.state.engine

    def fake_generate(payload, on_progress=None, timeout=None):
        emit = on_progress or (lambda kind, data: None)
        emit("conversation", {"id": "conv-1"})
        emit("tool_return", {"tool_name": "audio__create_song"})
        emit("clip_ready", {"clip_id": "clip-1"})
        return {
            "status": "completed",
            "model": "Lyria 3.5",
            "sound_prompt": payload["prompt"],
            "conversation_id": "conv-1",
            "upstream_job_ids": ["job-1"],
            "message": None,
            "title": "Test",
            "suggestions": [],
            "songs": [{"id": "clip-1", "title": "Test", "downloads": {}}],
        }

    monkeypatch.setattr(engine, "generate", fake_generate)

    created = client.post(
        "/v1/music/generations",
        headers=auth(),
        json={"prompt": "dreamy synthwave", "tags": ["Dreamy", "80s"]},
    )
    assert created.status_code == 202, created.text
    task_id = created.json()["task_id"]
    assert task_id.startswith("fm_")
    assert created.json()["progress"] == 0
    assert created.json()["progress_is_estimate"] is True

    task = wait_for_terminal(client, task_id)
    assert task["status"] == "completed", task
    assert task["progress"] == 100
    assert task["result"]["songs"][0]["id"] == "clip-1"
    assert task["conversation_id"] == "conv-1"

    events = client.get(f"/v1/music/tasks/{task_id}/events?follow=false", headers=auth())
    assert events.status_code == 200
    body = events.text
    assert "task.started" in body
    assert "task.progress" in body
    assert "task.completed" in body


def test_cancel_running_task(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = client.app.state.engine

    def slow_generate(payload, on_progress=None, timeout=None):
        time.sleep(1.2)
        return {
            "status": "completed",
            "model": "Lyria 3.5",
            "conversation_id": "c1",
            "upstream_job_ids": [],
            "songs": [],
            "message": None,
        }

    monkeypatch.setattr(engine, "generate", slow_generate)
    created = client.post("/v1/music/generations", headers=auth(), json={"prompt": "slow song"})
    task_id = created.json()["task_id"]
    cancelled = client.post(f"/v1/music/tasks/{task_id}/cancel", headers=auth())
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    time.sleep(1.6)
    task = client.get(f"/v1/music/tasks/{task_id}", headers=auth()).json()
    assert task["status"] == "cancelled"


def test_task_listing_filters(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = client.app.state.engine
    monkeypatch.setattr(
        engine,
        "generate",
        lambda payload, on_progress=None, timeout=None: {
            "status": "completed",
            "model": "Lyria 3.5",
            "conversation_id": None,
            "upstream_job_ids": [],
            "songs": [],
            "message": None,
        },
    )
    for prompt in ("alpha beat", "beta beat"):
        client.post("/v1/music/generations", headers=auth(), json={"prompt": prompt})
    time.sleep(0.4)

    listing = client.get("/v1/music/tasks?limit=10", headers=auth()).json()
    assert listing["total"] >= 2
    assert listing["stats"]["completed"] >= 2

    filtered = client.get("/v1/music/tasks?query=alpha", headers=auth()).json()
    assert all("alpha" in (task["prompt"] or "").lower() for task in filtered["data"])


def test_unknown_task(client: TestClient) -> None:
    response = client.get("/v1/music/tasks/fm_missing", headers=auth())
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "task_not_found"


def test_tool_catalogue_and_validation(client: TestClient) -> None:
    tools = client.get("/v1/tools", headers=auth()).json()
    names = {item["name"] for item in tools["data"]}
    assert {"audio__create_song", "lyrics__register"} <= names

    missing = client.post("/v1/music/tools/nope__tool", headers=auth(), json={"args": {"a": 1}})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "unknown_tool"

    no_args = client.post("/v1/music/tools/lyrics__create", headers=auth(), json={})
    assert no_args.status_code == 400


def test_raw_proxy_blocks_admin(client: TestClient) -> None:
    response = client.get("/v1/raw/admin/debug-info", headers=auth())
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "endpoint_blocked"


def test_request_id_header(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-Id": "abc123"})
    assert response.headers["x-request-id"] == "abc123"
