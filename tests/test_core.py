"""Shared middleware and resilience tests (no network, no FastAPI needed)."""

from __future__ import annotations

import threading
import time

import pytest

from flowmusic_api.errors import ApiException
from flowmusic_api.metrics import Metrics
from flowmusic_api.resilience import CircuitBreaker, get_breaker


def test_breaker_starts_closed() -> None:
    breaker = CircuitBreaker(threshold=3, cooldown=5)
    assert breaker.state == "closed"
    snapshot = breaker.snapshot()
    assert snapshot["state"] == "closed"
    assert snapshot["consecutive_failures"] == 0


def test_breaker_snapshot_is_not_deadlocked() -> None:
    """Regression: snapshot() used to re-acquire a non-reentrant lock forever."""
    breaker = CircuitBreaker(threshold=2, cooldown=5)
    done = threading.Event()

    def read_many() -> None:
        for _ in range(200):
            breaker.snapshot()
        done.set()

    thread = threading.Thread(target=read_many, daemon=True)
    thread.start()
    assert done.wait(3.0), "snapshot() deadlocked"
    thread.join(timeout=1.0)


def test_breaker_opens_after_threshold() -> None:
    breaker = CircuitBreaker(threshold=2, cooldown=0.2)
    breaker.record_failure("boom")
    assert breaker.state == "closed"
    breaker.record_failure("boom again")
    assert breaker.state == "open"
    with pytest.raises(ApiException) as excinfo:
        breaker.ensure_available()
    assert excinfo.value.status_code == 503
    assert excinfo.value.code == "upstream_unavailable"
    assert excinfo.value.retryable is True


def test_breaker_half_open_after_cooldown() -> None:
    breaker = CircuitBreaker(threshold=1, cooldown=0.15)
    breaker.record_failure("down")
    assert breaker.state == "open"
    time.sleep(0.25)
    assert breaker.state == "half_open"
    breaker.record_success()
    assert breaker.state == "closed"
    assert breaker.snapshot()["consecutive_failures"] == 0


def test_configured_breaker_singleton() -> None:
    breaker = get_breaker()
    assert breaker.snapshot()["state"] in ("closed", "half_open", "open")


def test_metrics_snapshot_shape() -> None:
    metrics = Metrics()
    metrics.begin_request()
    metrics.end_request("GET", "/v1/test", 200, 12.5)
    metrics.task_started()
    metrics.task_finished(True)
    metrics.webhook_result(False)
    metrics.upstream_call(True)
    snapshot = metrics.snapshot()
    assert snapshot["requests"]["total"] == 1
    assert snapshot["requests"]["inflight"] == 0
    assert snapshot["latency_ms"]["samples"] == 1
    assert snapshot["latency_ms"]["avg"] == 12.5
    assert snapshot["tasks"]["completed"] == 1
    assert snapshot["webhooks"]["failed"] == 1
    assert snapshot["upstream"]["calls"] == 1


def test_auth_failure_flag_tracks_credential_state() -> None:
    """Regression: a dead refresh token still reported logged_in=true."""
    from flowmusic_api.engine import auth

    auth.clear_auth_failure()
    assert auth.auth_failure()["reason"] is None
    auth.mark_auth_failure("refresh_rejected: 400")
    failure = auth.auth_failure()
    assert failure["reason"].startswith("refresh_rejected")
    assert isinstance(failure["at"], int)
    auth.clear_auth_failure()
    assert auth.auth_failure()["reason"] is None


def _seed_session(tmp_path, *, expires_in: int = -60):  # noqa: ANN001, ANN202
    from flowmusic_cli.auth.session import Session, SessionStore

    from flowmusic_api.config import Settings
    from flowmusic_api.engine import auth

    # cookie_file MUST be redirected too: it defaults to Path("cookie") relative
    # to the current working directory, which is the developer's real export.
    settings = Settings(data_dir=tmp_path, cookie_file=tmp_path / "cookie")
    settings.ensure_dirs()
    fm = auth.build_fm_settings(settings)
    store = SessionStore(fm.profile_dir())
    store.save(
        Session(
            access_token="stale-access",
            refresh_token="newest-refresh-token",
            expires_at=int(time.time()) + expires_in,
            user={"email": "someone@example.com", "id": "uid-1"},
        )
    )
    return settings, store


def test_session_status_reports_failed_credentials(tmp_path) -> None:
    """A stored session with a rejected token must not look healthy."""
    from flowmusic_api.engine import auth

    settings, _store = _seed_session(tmp_path)
    auth.mark_auth_failure("refresh_rejected: Invalid Refresh Token")
    try:
        status = auth.session_status(settings)
    finally:
        auth.clear_auth_failure()
    assert status["logged_in"] is False
    assert status["action"] == "reimport"
    assert status["email"] == "someone@example.com"
    assert "Invalid Refresh Token" in status["error"]


def test_session_status_healthy_when_no_failure(tmp_path) -> None:
    from flowmusic_api.engine import auth

    settings, _store = _seed_session(tmp_path, expires_in=3600)
    auth.clear_auth_failure()
    status = auth.session_status(settings)
    assert status["logged_in"] is True
    assert status["action"] is None
    assert status["needs_refresh"] is False


def test_import_session_does_not_overwrite_live_credentials(tmp_path, monkeypatch) -> None:
    """Regression: a rejected refresh used to replace the stored token with the
    older cookie-file token, destroying the only credential that could work."""
    from flowmusic_api.engine import auth

    settings, store = _seed_session(tmp_path)
    settings.cookie_file.write_text(
        "sb-sb-auth-token.0\tbase64-bad\twww.flowmusic.app\t/\t0\t" + "\n", "utf-8"
    )

    def reject(*_args, **_kwargs):  # noqa: ANN002, ANN003
        raise RuntimeError("Invalid Refresh Token: Already Used")

    monkeypatch.setattr(auth, "refresh_session", reject)
    try:
        outcome = auth.import_session_if_needed(settings)
        assert outcome["imported"] is False
        assert outcome["action"] == "reimport"
        assert "Invalid Refresh Token" in outcome["error"]
        # The critical invariant: the stored refresh token must survive.
        assert store.load().refresh_token == "newest-refresh-token"
    finally:
        auth.clear_auth_failure()


def test_forced_reimport_recovers_from_expired_credentials(tmp_path, monkeypatch) -> None:
    """Once upstream rejects the token, a forced reimport must adopt new cookies."""
    import base64
    import json as _json
    import time as _time

    from flowmusic_api.engine import auth

    settings, store = _seed_session(tmp_path)
    auth.mark_auth_failure("refresh_rejected: Invalid Refresh Token")

    payload = {
        "access_token": "fresh-access",
        "refresh_token": "fresh-refresh",
        "expires_at": int(_time.time()) + 3600,
        "user": {"email": "someone@example.com", "id": "uid-1"},
    }
    encoded = base64.urlsafe_b64encode(_json.dumps(payload).encode()).decode().rstrip("=")
    settings.cookie_file.write_text(
        f"sb-sb-auth-token.0\tbase64-{encoded}\twww.flowmusic.app\t/\t0\t\n", "utf-8"
    )
    try:
        outcome = auth.import_session_if_needed(settings, force=True)
        assert outcome["imported"] is True
        assert store.load().refresh_token == "fresh-refresh"
        status = auth.session_status(settings)
        assert status["logged_in"] is True
        assert status["action"] is None
    finally:
        auth.clear_auth_failure()


def test_metrics_error_counter() -> None:
    metrics = Metrics()
    metrics.begin_request()
    metrics.end_request("POST", "/v1/x", 500, 3.0)
    assert metrics.snapshot()["requests"]["errors_5xx"] == 1
