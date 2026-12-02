"""Account/session bootstrap: import our cookie export and locate the upstream session.

The cookie file is a tab-separated cookie export (one cookie per line:
``name<TAB>value<TAB>domain<TAB>path<TAB>expiry<TAB>...``). The Supabase session
used by flowmusic.app lives in the chunked ``sb-sb-auth-token.0`` / ``.1``
cookies; their joined value is ``base64-<base64url(JSON)>``.

``flowmusic-cli`` keeps its own token pair in ``<FMUSIC_HOME>/profiles/<name>/session.json``
and rotates the refresh token on every refresh, so this module only ever
imports: never overwrite a fresher stored session with the (older) cookie file.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from flowmusic_cli.auth.session import (
    Session,
    SessionStore,
    decode_cookie_value,
    join_cookie_chunks,
    parse_cookie_header,
)
from flowmusic_cli.auth.supabase import refresh_session
from flowmusic_cli.config import Settings as FmSettings

from ..config import Settings
from ..errors import ApiException

# Supabase refresh tokens are single-use. ``flowmusic-cli`` protects refreshes
# with a file lock, which only serialises separate *processes*; inside this API
# several worker threads share one profile, so refresh must also be serialised
# in-process or two threads would burn the same token.
_TOKEN_LOCK = threading.RLock()

#: Set when upstream rejects our credentials. ``session.json`` can still *look*
#: healthy (it holds a token pair with an email), so without this flag
#: ``/v1/status`` would report ``logged_in: true`` while every real call 401s.
_AUTH_FAILURE: dict[str, Any] = {"reason": None, "at": None}

def mark_auth_failure(reason: str) -> None:
    """Record that the stored credentials were rejected upstream."""
    _AUTH_FAILURE["reason"] = reason
    _AUTH_FAILURE["at"] = int(time.time())

def clear_auth_failure() -> None:
    """Clear the failure flag after a successful refresh or session import."""
    _AUTH_FAILURE["reason"] = None
    _AUTH_FAILURE["at"] = None

def auth_failure() -> dict[str, Any]:
    """Return the last credential failure, if any."""
    return dict(_AUTH_FAILURE)


def install_thread_safe_token_manager() -> None:
    """Wrap ``TokenManager.access_token`` with a process-wide lock.

    The FileLock inside ``SessionStore`` is process-scoped on Windows, so two
    worker threads can otherwise enter the refresh block together. The wrapper
    keeps the upstream read-refresh-save sequence atomic per process.
    """
    from flowmusic_cli.auth import supabase as sb

    manager = sb.TokenManager
    if getattr(manager, "_fm_thread_safe", False):
        return

    def access_token(self, force_refresh: bool = False) -> str:  # noqa: ANN001
        current = self.session
        if not force_refresh and not current.needs_refresh():
            return current.access_token
        with _TOKEN_LOCK:
            with self.store.lock:
                disk = self.store.load()
                if disk.refresh_token != current.refresh_token and not disk.needs_refresh():
                    self._session = disk  # another thread/process refreshed meanwhile
                    return disk.access_token
                new = sb.refresh_session(self.settings, disk.refresh_token, self.http)
                if not new.user:
                    new.user = disk.user
                self.store.save(new)
                self._session = new
                clear_auth_failure()
                return new.access_token

    access_token._fm_thread_safe = True  # type: ignore[attr-defined]
    manager.access_token = access_token
    manager._fm_thread_safe = True  # type: ignore[attr-defined]

def read_cookie_jar(path: Path) -> dict[str, str]:
    """Read a Netscape/tab-separated export (or plain ``Cookie:`` header) into a dict."""
    if not path.exists():
        raise ApiException(
            500,
            "cookie_file_missing",
            f"Cookie file not found: {path}",
            hint="Put the browser cookie export next to the app or set FLOWMUSIC_COOKIE_FILE.",
        )
    text = path.read_text("utf-8", errors="ignore")
    jar: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip("\ufeff\r\n")
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) >= 2:
            jar[fields[0]] = fields[1]
    if not jar:
        jar = parse_cookie_header(text)
    return jar


def build_fm_settings(settings: Settings) -> FmSettings:
    """Upstream Settings pointing FMUSIC_HOME inside our data dir."""
    return FmSettings(
        home=settings.fmusic_home,
        output_dir=settings.cache_dir,
        profile=settings.profile,
        site_url="https://www.flowmusic.app",
        supabase_url="https://sb.flowmusic.app",
        supabase_anon_key=(
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImVkbmpjY3FjbWJ4ZWF4YmlkaW5yIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzE1NjEwNjQsImV4cCI6MjA4NzEzNzA2NH0."
            "XCXSuL7Th1xHecfRrP0vAOFmKwJxwBqVFLu06SxtVzg"
        ),
        user_agent=settings.upstream_user_agent,
        timeout=settings.upstream_timeout,
    )


def refresh_under_lock(fm: FmSettings, refresh_token: str) -> Session:
    """Refresh a token while holding the process-wide refresh lock."""
    with _TOKEN_LOCK:
        return refresh_session(fm, refresh_token)


def session_from_cookie_file(path: Path) -> Session:
    jar = read_cookie_jar(path)
    joined = join_cookie_chunks(jar)
    if not joined:
        raise ApiException(
            500,
            "cookie_session_missing",
            "The cookie file does not contain an sb-sb-auth-token / sb-sb-auth-token.N entry.",
            hint="Export cookies for www.flowmusic.app while signed in.",
        )
    try:
        return Session.from_dict(decode_cookie_value(joined))
    except Exception as exc:  # noqa: BLE001 - upstream raises UsageError/JSON errors
        raise ApiException(500, "cookie_undecodable", f"Could not decode the Supabase cookie: {exc}") from exc


def session_from_cookie_value(value: str) -> Session:
    """Build a Session from any of the accepted textual cookie shapes.

    Callers paste credentials in three ways, so all three are accepted here
    instead of forcing the user to hand-split a chunked cookie:

    * a raw ``base64-...`` blob (what you get by joining the chunks)
    * a ``Cookie:`` header, ``name=value; name=value``
    * a tab-separated export, one cookie per line

    The value is normalised into a name -> value mapping and then handed to the
    same ``join_cookie_chunks`` / ``decode_cookie_value`` pair used by the file
    importer, so there is exactly one decoding path.
    """
    text = (value or "").strip()
    if not text:
        raise ApiException(400, "invalid_session", "The value is empty.")

    if text.startswith("base64-") or text.startswith("{"):
        joined = text
    else:
        jar: dict[str, str] = {}
        for raw in text.splitlines():
            line = raw.strip("\ufeff\r\n")
            if not line or line.startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) >= 2:
                jar[fields[0].strip()] = fields[1].strip()
        if not jar:
            jar = parse_cookie_header(text)
        joined = join_cookie_chunks(jar) or ""
        if not joined:
            raise ApiException(
                400,
                "cookie_session_missing",
                "No sb-sb-auth-token entry found in the supplied value.",
                hint="Paste the base64- value, a Cookie: header, or a tab-separated export.",
            )

    try:
        return Session.from_dict(decode_cookie_value(joined))
    except Exception as exc:  # noqa: BLE001 - upstream raises UsageError/JSON errors
        raise ApiException(400, "cookie_undecodable", f"Could not decode the cookie: {exc}") from exc

def import_session_if_needed(settings: Settings, *, force: bool = False) -> dict[str, Any]:
    """Seed ``session.json`` from the cookie file, but never destroy a better credential.

    Refresh tokens are single use, so a stored session is normally the *newest*
    credential we have: the cookie file still holds the token that was already
    spent. Overwriting the store with that stale cookie would silently break
    authentication. We therefore only fall back to the cookie file when there is
    no usable stored session at all.
    """
    fm = build_fm_settings(settings)
    store = SessionStore(fm.profile_dir())
    settings.ensure_dirs()

    if store.exists() and not force:
        try:
            existing = store.load()
        except Exception as exc:  # noqa: BLE001 - unreadable file; keep it for inspection
            return {
                "imported": False,
                "error": f"Stored session is unreadable ({exc}). Re-export cookies to recover.",
                "action": "reimport",
            }
        if not existing.needs_refresh():
            return {"imported": False, "reason": "existing session is valid", "email": existing.email}
        try:
            with _TOKEN_LOCK:
                fresh = refresh_session(fm, existing.refresh_token)
        except Exception as exc:  # noqa: BLE001 - token spent or revoked
            mark_auth_failure(f"refresh_rejected: {exc}")
            return {
                "imported": False,
                "reason": "stored refresh token was rejected",
                "error": str(exc),
                "action": "reimport",
                "hint": (
                    "Export fresh sb-sb-auth-token cookies from the browser, then POST "
                    "/v1/account/session/reimport?force=true (or restart the service)."
                ),
                "email": existing.email,
            }
        if not fresh.user:
            fresh.user = existing.user
        store.save(fresh)
        clear_auth_failure()
        return {"imported": False, "refreshed": True, "email": fresh.email}

    session = session_from_cookie_file(settings.cookie_file)
    store.save(session)
    # Importing a cookie proves nothing about whether upstream still accepts it:
    # an export taken after logout decodes fine and is already dead. A cookie
    # that is still inside its own lifetime is the best evidence we can get
    # without a network round trip, so it clears the failure state.
    if session.needs_refresh():
        mark_auth_failure("cookie_session_expired: imported session is already past its expiry")
        return {
            "imported": True,
            "email": session.email,
            "expires_at": session.expires_at,
            "expires_in": int(session.expires_at - time.time()),
            "action": "reimport",
            "error": "The cookie file contains an expired session. Export fresh cookies.",
        }
    clear_auth_failure()
    return {
        "imported": True,
        "email": session.email,
        "expires_at": session.expires_at,
        "expires_in": int(session.expires_at - time.time()),
    }


def session_status(settings: Settings) -> dict[str, Any]:
    fm = build_fm_settings(settings)
    store = SessionStore(fm.profile_dir())
    if not store.exists():
        return {"logged_in": False}
    try:
        session = store.load()
    except Exception as exc:  # noqa: BLE001
        return {"logged_in": False, "error": str(exc)}
    failure = auth_failure()
    return {
        "logged_in": not failure["reason"],
        "email": session.email,
        "user_id": session.user_id,
        "expires_at": session.expires_at,
        "expires_in": int(session.expires_at - time.time()),
        "needs_refresh": session.needs_refresh(),
        "error": failure["reason"],
        "failed_at": failure["at"],
        "action": "reimport" if failure["reason"] else None,
    }


def write_session_json(settings: Settings, payload: dict[str, Any]) -> dict[str, Any]:
    fm = build_fm_settings(settings)
    store = SessionStore(fm.profile_dir())
    settings.ensure_dirs()
    session = Session.from_dict(payload)
    store.save(session)
    clear_auth_failure()
    return {"saved": True, "email": session.email}

__all__ = [
    "auth_failure",
    "build_fm_settings",
    "clear_auth_failure",
    "import_session_if_needed",
    "install_thread_safe_token_manager",
    "mark_auth_failure",
    "read_cookie_jar",
    "refresh_under_lock",
    "session_from_cookie_file",
    "session_from_cookie_value",
    "session_status",
    "write_session_json",
]

# Silence unused-import warnings for re-exports used by other modules.
_ = json

