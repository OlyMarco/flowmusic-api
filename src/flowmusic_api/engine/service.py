"""High-level FlowMusic operations: account, clips, conversations, generation."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from flowmusic_cli.api import generate as gen
from flowmusic_cli.api.client import FlowMusicClient
from flowmusic_cli.api.download import ALLOWED_HOSTS, clip_metadata, fetch_to
from flowmusic_cli.auth.session import SessionStore
from flowmusic_cli.config import DEFAULT_MODEL
from flowmusic_cli.errors import ApiError, AuthExpired, NotLoggedIn, UsageError

from ..config import Settings
from ..errors import ApiException
from ..metrics import get_metrics
from ..resilience import get_breaker
from .auth import auth_failure, build_fm_settings, mark_auth_failure
from .endpoints import is_blocked

ProgressFn = Callable[[str, dict], None]

AUDIO_FORMATS = {"m4a": "audio_url", "wav": "wav_url"}


def _duration_seconds(clip: dict) -> float | None:
    duration = clip.get("duration")
    if isinstance(duration, dict):
        value = duration.get("value")
    else:
        value = duration
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _lyrics_text(clip: dict) -> str | None:
    lyrics = clip.get("lyrics")
    if isinstance(lyrics, dict):
        value = lyrics.get("value")
        if isinstance(value, dict):
            return value.get("text")
        if isinstance(value, str):
            return value
    return None


def clip_to_public(clip: dict) -> dict[str, Any]:
    """Normalise an upstream clip object into the API's stable shape."""
    operation = clip.get("operation") or {}
    clip_id = clip.get("id")
    return {
        "id": clip_id,
        "object": "music.clip",
        "title": clip.get("title"),
        "duration": _duration_seconds(clip),
        "model": operation.get("model") or operation.get("model_name"),
        "sound_prompt": operation.get("sound_prompt"),
        "lyrics": _lyrics_text(clip),
        "lyrics_id": operation.get("lyrics_id"),
        "op_type": clip.get("op_type"),
        "conversation_id": operation.get("conversation_id"),
        "source_clip_id": operation.get("source_clip_id"),
        "created_at": clip.get("created_at"),
        "privacy": clip.get("privacy"),
        "allow_public_use": clip.get("allow_public_use"),
        "has_vocals": clip.get("has_vocals"),
        "is_favorite": clip.get("is_favorite"),
        "favorite_count": clip.get("favorite_count"),
        "play_count": clip.get("play_count"),
        "image_url": clip.get("image_url"),
        "audio_url": clip.get("audio_url"),
        "wav_url": clip.get("wav_url"),
        "video_url": clip.get("video_url"),
        "web_url": f"https://www.flowmusic.app/song/{clip_id}" if clip_id else None,
        "downloads": {
            "m4a": f"/v1/music/clips/{clip_id}/download?format=m4a" if clip_id else None,
            "wav": f"/v1/music/clips/{clip_id}/download?format=wav" if clip_id else None,
            "cover": f"/v1/music/clips/{clip_id}/download?format=cover" if clip_id else None,
        },
    }


class _PooledClient(FlowMusicClient):
    """FlowMusicClient that borrows a process-wide httpx pool.

    ``FlowMusicClient.close()`` closes the underlying httpx client, which would
    destroy the shared pool, so closing a borrowed client is a no-op. The pool
    itself is closed by :meth:`Engine.close` at shutdown.
    """

    def close(self) -> None:  # noqa: D401 - intentional no-op
        return None


class Engine:
    """All upstream access goes through one FlowMusicClient factory."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.fm = build_fm_settings(settings)
        self.settings.ensure_dirs()
        # SessionStore uses a FileLock; the profile directory must exist first.
        self.fm.profile_dir().mkdir(parents=True, exist_ok=True)
        self.store = SessionStore(self.fm.profile_dir())
        self._models_cache: tuple[float, list[dict]] | None = None
        self._account_cache: tuple[float, dict] | None = None
        self._http = httpx.Client(
            timeout=httpx.Timeout(settings.upstream_timeout, connect=20),
            limits=httpx.Limits(
                max_connections=settings.upstream_max_connections,
                max_keepalive_connections=settings.upstream_max_keepalive,
            ),
            headers={
                "User-Agent": settings.upstream_user_agent,
                "Accept": "application/json",
                "Origin": "https://www.flowmusic.app",
                "Referer": "https://www.flowmusic.app/",
            },
            follow_redirects=False,
        )

    # ------------------------------------------------------------------ core
    @contextmanager
    def client(self) -> Iterator[FlowMusicClient]:
        breaker = get_breaker()
        breaker.ensure_available()
        # Do not spend a token rotation on credentials upstream already rejected:
        # every attempt fails, and each one costs a network round trip. Reimport
        # or refresh clears the flag.
        failure = auth_failure()
        if failure["reason"]:
            raise ApiException(
                401,
                "session_expired",
                f"Stored FlowMusic credentials were rejected: {failure['reason']}",
                error_type="AuthExpired",
                hint="Export fresh cookies and POST /v1/account/session/reimport?force=true.",
            )
        client = _PooledClient(self.fm, http=self._http)
        metrics = get_metrics()
        try:
            yield client
        except Exception as exc:
            status = getattr(exc, "status", None)
            if isinstance(exc, (AuthExpired, NotLoggedIn)) or status == 401:
                # Credentials, not the upstream: report it in /v1/status and skip
                # the breaker so an expired session cannot open the circuit.
                mark_auth_failure(f"{type(exc).__name__}: {exc}")
                metrics.upstream_call(False)
            elif status is None or status >= 500:
                breaker.record_failure(f"{type(exc).__name__}: {exc}")
                metrics.upstream_call(False)
            else:
                metrics.upstream_call(True)  # upstream answered, request was invalid
            raise
        else:
            breaker.record_success()
            metrics.upstream_call(True)

    def close(self) -> None:
        self._http.close()

    def session(self):  # noqa: ANN201 - upstream Session type
        return self.store.load()

    def account_summary(self, *, max_age: float = 15.0) -> dict:
        """Account snapshot, cached briefly because the dashboard polls it.

        One call fans out to four upstream endpoints, so caching for a few
        seconds keeps the dashboard responsive without hammering FlowMusic.
        """
        cached = self._account_cache
        if cached and time.time() - cached[0] < max_age:
            return cached[1]
        session = self.session()
        summary: dict[str, Any] = {
            "email": session.email,
            "user_id": session.user_id,
            "profile": self.fm.profile,
        }
        with self.client() as client:
            try:
                summary["user"] = client.me()
            except Exception as exc:  # noqa: BLE001
                summary["user_error"] = str(exc)
            for name, fn in (
                ("subscription", client.subscription),
                ("credits", client.credits),
                ("access_granted", client.access_granted),
            ):
                try:
                    payload = fn()
                    if isinstance(payload, dict) and "data" in payload:
                        summary[name] = payload["data"]
                    elif isinstance(payload, dict) and "access_granted" in payload:
                        summary[name] = payload["access_granted"]
                    else:
                        summary[name] = payload
                except Exception as exc:  # noqa: BLE001
                    summary[f"{name}_error"] = str(exc)
        self._account_cache = (time.time(), summary)
        return summary

    def models(self, *, refresh: bool = False) -> list[dict]:
        if not refresh and self._models_cache and time.time() - self._models_cache[0] < 300:
            return self._models_cache[1]
        with self.client() as client:
            raw = client.models()
        models = []
        for item in raw:
            name = item.get("public_name") or item.get("name")
            models.append(
                {
                    "id": name,
                    "object": "music.model",
                    "name": name,
                    "description": item.get("description"),
                    "version": item.get("version"),
                    "is_default": bool(item.get("is_default")),
                    "paid_tiers_only": bool(item.get("paid_tiers_only")),
                    "max_upload_duration": item.get("max_audio_upload_duration_s"),
                    "max_upload_bytes": item.get("max_audio_upload_bytes"),
                }
            )
        models.sort(key=lambda m: (not m["is_default"], m["name"] or ""))
        self._models_cache = (time.time(), models)
        return models

    def default_model(self) -> str:
        try:
            for model in self.models():
                if model["is_default"]:
                    return model["id"]
        except Exception:  # noqa: BLE001 - fall back to the documented default
            pass
        return DEFAULT_MODEL

    # ----------------------------------------------------------------- clips
    def list_clips(self, *, limit: int = 20, offset: int = 0) -> list[dict]:
        with self.client() as client:
            clips = client.my_clips(limit=limit, offset=offset)
        return [clip_to_public(c) for c in clips]

    def get_clip_raw(self, clip_id: str) -> dict:
        with self.client() as client:
            return client.get_clip(clip_id)

    def get_clip(self, clip_id: str) -> dict:
        return clip_to_public(self.get_clip_raw(clip_id))

    def update_clip(self, clip_id: str, **fields: Any) -> dict:
        payload = {k: v for k, v in fields.items() if v is not None}
        if not payload:
            raise ApiException(400, "empty_update", "No updatable fields were provided.")
        with self.client() as client:
            client.update_clip(clip_id, **payload)
        return self.get_clip(clip_id)

    def set_favorite(self, clip_id: str, is_favorite: bool) -> dict:
        with self.client() as client:
            client.post("/v2/generations/favorite", {"clip_id": clip_id, "is_favorite": is_favorite})
        return {"clip_id": clip_id, "is_favorite": is_favorite}

    def set_preference(self, clip_id: str, preference_state: str | None) -> dict:
        with self.client() as client:
            client.post(
                "/v2/generations/user_clip_state_preference",
                {"clip_id": clip_id, "preference_state": preference_state},
            )
        return {"clip_id": clip_id, "preference_state": preference_state}

    def delete_clips(self, clip_ids: list[str]) -> dict:
        with self.client() as client:
            client.delete_clips(clip_ids)
        return {"deleted": clip_ids}

    def favorites(self, *, limit: int = 20, offset: int = 0) -> list[dict]:
        with self.client() as client:
            payload = client.get("/clips/favorites", limit=limit, offset=offset) or {}
        return [clip_to_public(c) for c in payload.get("clips", [])]

    def transcription(self, clip_id: str) -> dict:
        with self.client() as client:
            return client.get(f"/v2/clip/{clip_id}/transcription-status")

    def make_loop(
        self,
        clip_id: str,
        *,
        loop_format: str = "ogg",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Download the clip's WAV and write seamless game-loop files locally."""
        if loop_format not in ("ogg", "wav", "both"):
            raise ApiException(400, "invalid_format", "loop_format must be ogg, wav or both")
        wav_path, _ = self.download_clip_file(clip_id, fmt="wav")
        out_dir = self.settings.cache_dir / "loops" / clip_id
        base = clip_id
        if not overwrite and (out_dir / f"{base}_loop.ogg").exists():
            from flowmusic_cli.audio.wavmeta import read_smpl_loop

            points = read_smpl_loop(wav_path)
            return {
                "clip_id": clip_id,
                "cached": True,
                "loop_points": {"start_sample": points[0], "end_sample": points[1]} if points else None,
                "files": self._loop_file_urls(clip_id),
            }
        try:
            from flowmusic_cli.audio.make import make_loop_files
        except Exception as exc:  # noqa: BLE001
            raise ApiException(
                501,
                "loop_support_missing",
                "Seamless loop generation requires the optional numpy/soundfile extras.",
                hint="pip install numpy soundfile",
            ) from exc
        try:
            info = make_loop_files(wav_path, out_dir, base, loop_format)
        except Exception as exc:  # noqa: BLE001
            raise ApiException(422, "loop_failed", f"Could not analyse the audio: {exc}") from exc
        files = self._loop_file_urls(clip_id)
        for item in info.get("files", []):
            suffix = Path(item).suffix.lstrip(".")
            files[suffix] = f"/v1/music/clips/{clip_id}/loop/download?format={suffix}"
        return {
            "clip_id": clip_id,
            "cached": False,
            "quality": info.get("quality"),
            "similarity": info.get("similarity"),
            "loop_points": {
                "start_s": info.get("start_s"),
                "end_s": info.get("end_s"),
                "length_s": info.get("length_s"),
                "start_sample": info.get("start_sample"),
                "end_sample": info.get("end_sample"),
                "sample_rate": info.get("sample_rate"),
            },
            "files": files,
        }

    def _loop_file_urls(self, clip_id: str) -> dict[str, str]:
        out_dir = self.settings.cache_dir / "loops" / clip_id
        files: dict[str, str] = {}
        for suffix in ("ogg", "wav"):
            if (out_dir / f"{clip_id}_loop.{suffix}").exists():
                files[suffix] = f"/v1/music/clips/{clip_id}/loop/download?format={suffix}"
        return files

    def loop_file(self, clip_id: str, fmt: str) -> Path:
        path = self.settings.cache_dir / "loops" / clip_id / f"{clip_id}_loop.{fmt}"
        if not path.exists():
            raise ApiException(404, "loop_not_ready", "Call POST /v1/music/clips/{id}/loop first.")
        return path

    def generate_image(
        self,
        prompt: str,
        *,
        image_type: str = "clip",
        target_id: str | None = None,
    ) -> dict[str, Any]:
        """Generate cover art; optionally attach it to a clip/playlist/project."""
        if image_type not in ("clip", "playlist", "project"):
            raise ApiException(400, "invalid_type", "type must be clip, playlist or project")
        with self.client() as client:
            payload = client.post("/generate/image", {"prompt": prompt, "type": image_type}) or {}
        image_id = payload.get("image_id")
        if not image_id:
            raise ApiException(502, "image_failed", "Upstream returned no image_id.")
        image_url = f"https://storage.googleapis.com/producer-app-public/assets/{image_id}.jpg"
        attached = False
        if target_id:
            patch = {"image_id": image_id}
            path = {"clip": f"/clips/{target_id}", "playlist": f"/playlists/{target_id}",
                    "project": f"/projects/{target_id}"}[image_type]
            with self.client() as client:
                client.request("PATCH", path, json=patch)
            attached = True
        return {
            "object": "music.image",
            "image_id": image_id,
            "type": image_type,
            "prompt": prompt,
            "image_url": image_url,
            "attached_to": target_id if attached else None,
        }

    def run_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        model: str | None = None,
        conversation_id: str | None = None,
        on_progress: ProgressFn | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Call any producer tool directly (edits, effects, conversion, transcription...)."""
        emit = on_progress or (lambda kind, data: None)
        resolved = self.resolve_model(model)
        with self.client() as client:
            job_id = client.send_tool_call(tool_name, args, conversation_id=conversation_id, model=resolved)
            emit("job", {"job_id": job_id})
            outcome = gen.run_job(client, job_id, emit)
        returns = []
        clips = []
        for part in outcome.tool_returns:
            content = part.get("content")
            returns.append({"tool": part.get("tool_name"), "content": content})
            if isinstance(content, dict):
                for clip_id in (content.get("clip_id"), content.get("clip_id_b")):
                    if clip_id:
                        clips.append(clip_id)
                for output in content.get("clip_outputs") or []:
                    if isinstance(output, dict) and output.get("clip_id"):
                        clips.append(output["clip_id"])
        songs = []
        if clips:
            with self.client() as client:
                found = client.get_clips(list(dict.fromkeys(clips)))
            songs = [clip_to_public(c) for c in found.values()]
        failures = outcome.failures
        status = "failed" if failures and not returns else "completed"
        return {
            "status": status,
            "tool": tool_name,
            "conversation_id": outcome.conversation_id or conversation_id,
            "upstream_job_ids": [job_id],
            "message": outcome.text or None,
            "suggestions": outcome.suggestions,
            "tool_returns": returns,
            "songs": songs,
            "failures": failures,
        }

    def stems(self, clip_id: str) -> dict[str, str]:
        with self.client() as client:
            return client.stems(clip_id)

    def lyrics_timestamps(self, clip_id: str) -> dict[str, Any]:
        clip = self.get_clip_raw(clip_id)
        timing = clip.get("lyrics_timing") or {"status": "not_requested"}
        return {
            "clip_id": clip_id,
            "status": timing.get("status"),
            "lyrics": _lyrics_text(clip),
            "timing": timing.get("value"),
        }

    def download_clip_file(
        self,
        clip_id: str,
        *,
        fmt: str = "m4a",
        cache: bool = True,
    ) -> tuple[Path, str]:
        """Download a clip rendition to the local cache and return (path, media_type)."""
        if fmt not in ("m4a", "wav", "cover"):
            raise ApiException(400, "invalid_format", "format must be one of: m4a, wav, cover")
        clip = self.get_clip_raw(clip_id)
        if fmt == "cover":
            url = clip.get("image_url")
            media_type = "image/jpeg"
            suffix = ".jpg"
        else:
            url = clip.get(AUDIO_FORMATS[fmt])
            media_type = "audio/mp4" if fmt == "m4a" else "audio/wav"
            suffix = "." + fmt
            if not url and fmt == "wav" and clip.get("audio_url"):
                url, suffix, media_type = clip["audio_url"], ".m4a", "audio/mp4"
        if not url:
            raise ApiException(404, "rendition_unavailable", f"Clip {clip_id} has no {fmt} rendition.")
        host = urlparse(url).hostname or ""
        if not any(host == allowed or host.endswith("." + allowed) for allowed in ALLOWED_HOSTS):
            raise ApiException(502, "unexpected_media_host", f"Refusing to download from {host}.")

        self.settings.cache_dir.mkdir(parents=True, exist_ok=True)
        dest = self.settings.cache_dir / f"{clip_id}{suffix}"
        if not (cache and dest.exists() and dest.stat().st_size > 0):
            try:
                fetch_to(url, dest)
            except Exception as exc:  # noqa: BLE001
                raise ApiException(502, "download_failed", f"Could not fetch media: {exc}") from exc
        return dest, media_type

    def download_clip_urls(self, clip_id: str, *, fmt: str = "both") -> dict:
        clip = self.get_clip(clip_id)
        wanted = ("m4a", "wav") if fmt == "both" else (fmt,)
        return {"clip_id": clip_id, "urls": {k: clip["downloads"].get(k) for k in wanted if k in clip["downloads"]}}

    # ----------------------------------------------------------- conversations
    def list_conversations(self, *, limit: int = 20, offset: int = 0) -> list[dict]:
        with self.client() as client:
            return client.list_conversations(limit=limit, offset=offset)

    def get_conversation(self, conversation_id: str) -> dict:
        with self.client() as client:
            return client.get_conversation(conversation_id)

    def conversation_messages(self, conversation_id: str, *, limit: int = 100) -> list[dict]:
        conv = self.get_conversation(conversation_id)
        messages = conv.get("messages") or []
        out = []
        for message in messages[-limit:]:
            parts = []
            for part in message.get("parts") or []:
                kind = part.get("part_kind")
                if kind == "user-prompt":
                    text = part.get("content")
                    if isinstance(text, str) and "<ui-hidden>" in text:
                        continue
                    parts.append({"role": "user", "kind": "text", "content": text})
                elif kind == "text":
                    parts.append({"role": "assistant", "kind": "text", "content": part.get("content")})
                elif kind == "tool-call":
                    parts.append(
                        {
                            "role": "assistant",
                            "kind": "tool_call",
                            "tool": part.get("tool_name"),
                            "arguments": part.get("args"),
                            "tool_call_id": part.get("tool_call_id"),
                        }
                    )
                elif kind == "tool-return":
                    parts.append(
                        {
                            "role": "tool",
                            "kind": "tool_result",
                            "tool": part.get("tool_name"),
                            "content": part.get("content"),
                            "tool_call_id": part.get("tool_call_id"),
                        }
                    )
            out.append({"timestamp": message.get("timestamp"), "parts": parts})
        return out

    def conversation_clip_ids(self, conversation_id: str) -> list[str]:
        conv = self.get_conversation(conversation_id)
        ids: list[str] = []
        for message in conv.get("messages") or []:
            for part in message.get("parts") or []:
                if part.get("part_kind") != "tool-return":
                    continue
                content = part.get("content")
                if not isinstance(content, dict):
                    continue
                if content.get("clip_id"):
                    ids.append(content["clip_id"])
                if content.get("clip_id_b"):
                    ids.append(content["clip_id_b"])
                for output in content.get("clip_outputs") or []:
                    if isinstance(output, dict) and output.get("clip_id"):
                        ids.append(output["clip_id"])
        return list(dict.fromkeys(ids))

    def rename_conversation(self, conversation_id: str, title: str) -> dict:
        with self.client() as client:
            client.request("PATCH", f"/conversations/{conversation_id}", json={"title": title})
        return {"id": conversation_id, "title": title}

    def delete_conversation(self, conversation_id: str) -> dict:
        with self.client() as client:
            client.request("DELETE", f"/conversations/{conversation_id}")
        return {"deleted": conversation_id}

    # ---------------------------------------------------------------- uploads
    def upload_file(self, path: Path, *, remove_vocals: bool = False) -> dict:
        with self.client() as client:
            result = gen.upload_audio(client, path, remove_vocals=remove_vocals)
        return {
            "clip_id": result.get("clip_id"),
            "url": result.get("url"),
            "decision": (result.get("check") or {}).get("decision"),
            "has_vocals": (result.get("check") or {}).get("has_vocals"),
        }

    def import_audio_url(self, url: str, *, remove_vocals: bool = False) -> dict:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ApiException(400, "invalid_url", "Only http(s) URLs are supported.")
        suffix = Path(parsed.path).suffix.lower()
        if suffix not in (".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".aac", ".webm"):
            suffix = ".mp3"
        target = self.settings.cache_dir / "uploads" / f"{uuid.uuid4().hex}{suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with httpx.Client(timeout=httpx.Timeout(180, connect=20), follow_redirects=True) as http:
                with http.stream("GET", url) as response:
                    if response.status_code != 200:
                        raise ApiException(400, "download_failed", f"HTTP {response.status_code} from the source URL.")
                    with target.open("wb") as handle:
                        for chunk in response.iter_bytes(1 << 16):
                            handle.write(chunk)
        except ApiException:
            raise
        except httpx.HTTPError as exc:
            raise ApiException(400, "download_failed", f"Could not download the source audio: {exc}") from exc
        if target.stat().st_size > 40 * 1024 * 1024:
            target.unlink(missing_ok=True)
            raise ApiException(413, "file_too_large", "FlowMusic uploads are limited to 40 MB.")
        return self.upload_file(target, remove_vocals=remove_vocals)

    # ------------------------------------------------------------- generation
    def resolve_model(self, requested: str | None) -> str:
        if requested:
            names = {m["id"] for m in self.models()}
            if requested in names:
                return requested
            lowered = {n.lower(): n for n in names if n}
            if requested.lower() in lowered:
                return lowered[requested.lower()]
            raise ApiException(
                400,
                "unknown_model",
                f"Unknown model '{requested}'.",
                extra={"available_models": sorted(names)},
            )
        return self.default_model()

    @staticmethod
    def _merge_tags(prompt: str, tags: list[str] | None) -> str:
        if not tags:
            return prompt
        return ", ".join(tags) + ", " + prompt

    def _attachments(self, clip_ids: list[str] | None) -> list[dict]:
        if not clip_ids:
            return []
        with self.client() as client:
            found = client.get_clips(clip_ids)
        clips = []
        for clip_id in clip_ids:
            clip = found.get(clip_id)
            if not clip:
                raise ApiException(404, "clip_not_found", f"Attachment clip {clip_id} was not found.")
            clips.append(clip)
        return clips

    def generate(
        self,
        payload: dict[str, Any],
        on_progress: ProgressFn | None = None,
        *,
        timeout: float | None = None,
    ) -> dict:
        """Run a full generation request (blocking). Returns the public result payload."""
        emit = on_progress or (lambda kind, data: None)
        model = self.resolve_model(payload.get("model"))
        prompt = self._merge_tags(payload["prompt"], payload.get("tags"))
        mode = payload.get("mode", "chat")
        lyrics = payload.get("lyrics")
        instrumental = bool(payload.get("instrumental"))
        loop = bool(payload.get("loop"))
        title = payload.get("title")
        conversation_id = payload.get("conversation_id")
        timeout = timeout or self.settings.generation_timeout

        if conversation_id:
            emit("conversation", {"conversation_id": conversation_id})
        attachments = self._attachments(payload.get("audio"))

        with self.client() as client:
            if mode == "direct":
                result = gen.direct_create(
                    client,
                    prompt,
                    count=int(payload.get("count") or 1),
                    title=title,
                    lyrics=lyrics,
                    instrumental=instrumental,
                    conversation_id=conversation_id,
                    model=model,
                    loop=loop,
                    timeout=timeout,
                    on_progress=emit,
                )
                message = ""
            else:
                result = gen.chat(
                    client,
                    prompt,
                    conversation_id=conversation_id,
                    model=model,
                    lyrics=lyrics,
                    instrumental=instrumental,
                    attachments=attachments,
                    loop=loop,
                    wait=True,
                    timeout=timeout,
                    on_progress=emit,
                )
                message = result.message

            songs = [clip_to_public(clip) for clip in result.clips]
            status = "completed" if songs else ("needs_input" if message else "failed")
            return {
                "status": status,
                "model": model,
                "sound_prompt": prompt,
                "conversation_id": result.conversation_id or conversation_id,
                "upstream_job_ids": result.job_ids,
                "message": message or None,
                "title": result.title,
                "suggestions": result.suggestions,
                "songs": songs,
            }

    def continue_conversation(
        self,
        conversation_id: str,
        payload: dict[str, Any],
        on_progress: ProgressFn | None = None,
        *,
        timeout: float | None = None,
    ) -> dict:
        merged = dict(payload)
        merged["prompt"] = merged.get("message") or merged.get("prompt") or ""
        merged["conversation_id"] = conversation_id
        merged["mode"] = "chat"
        return self.generate(merged, on_progress, timeout=timeout)

    def generate_lyrics(
        self,
        prompt: str,
        model: str | None = None,
        on_progress: ProgressFn | None = None,
        *,
        timeout: float | None = None,
    ) -> dict:
        """Ask the co-producer's ``lyrics__create`` tool for a song draft."""
        emit = on_progress or (lambda kind, data: None)
        timeout = timeout or self.settings.generation_timeout
        resolved = self.resolve_model(model)
        with self.client() as client:
            job_id = client.send_tool_call("lyrics__create", {"prompt": prompt}, model=resolved)
            emit("job", {"job_id": job_id})
            outcome = gen.run_job(client, job_id, emit)
        lyrics_payload: dict[str, Any] = {}
        for part in outcome.tool_returns:
            if part.get("tool_name") != "lyrics__create":
                continue
            content = part.get("content")
            if isinstance(content, dict):
                lyrics_payload = content
                break
        if not lyrics_payload:
            failure = "; ".join(str(f) for f in outcome.failures)
            raise ApiError(f"Lyrics generation returned no result. {failure}".strip())
        return {
            "status": "completed",
            "title": lyrics_payload.get("title"),
            "lyrics": lyrics_payload.get("lyrics"),
            "lyrics_id": lyrics_payload.get("lyrics_id"),
            "sound_prompt": lyrics_payload.get("sound_prompt"),
            "conversation_id": outcome.conversation_id,
            "upstream_job_ids": [job_id],
        }

    # ------------------------------------------------------------- raw proxy
    def raw_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> tuple[int, Any]:
        cleaned = "/" + path.lstrip("/")
        if is_blocked(cleaned):
            raise ApiException(403, "endpoint_blocked", f"{cleaned} is not exposed through the raw proxy.")
        with self.client() as client:
            response = client._send(method.upper(), cleaned, params=params or {}, json=body)
            if not response.content:
                return response.status_code, None
            ctype = response.headers.get("content-type", "")
            if "json" in ctype:
                return response.status_code, response.json()
            return response.status_code, response.text

    def raw_public_endpoints(self) -> list[dict[str, str]]:
        from .endpoints import PUBLIC_ENDPOINTS

        return list(PUBLIC_ENDPOINTS)


def clip_update_fields(payload: dict[str, Any]) -> dict[str, Any]:
    mapping = {}
    if payload.get("title") is not None:
        mapping["title"] = payload["title"]
    if payload.get("privacy") is not None:
        mapping["privacy"] = payload["privacy"]
    if payload.get("allow_public_use") is not None:
        mapping["allow_public_use"] = payload["allow_public_use"]
    return mapping


__all__ = ["Engine", "clip_to_public", "clip_update_fields"]

_ = (json, UsageError, clip_metadata)



