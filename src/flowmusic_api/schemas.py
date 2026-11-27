"""Pydantic request/response models for the public API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

GenerationMode = Literal["chat", "direct"]
AudioFormat = Literal["m4a", "wav", "both"]


class MusicGenerationRequest(BaseModel):
    model_config = {"extra": "forbid"}

    prompt: str = Field(..., min_length=1, max_length=4000, description="Style / vibe description.")
    model: str | None = Field(default=None, description="Model public_name from /v1/models.")
    tags: list[str] | None = Field(default=None, description="Structured style tags, merged into the prompt.")
    lyrics: str | None = Field(default=None, max_length=20000)
    instrumental: bool = False
    title: str | None = Field(default=None, max_length=200)
    count: int = Field(default=1, ge=1, le=4, description="Only honoured in direct mode.")
    mode: GenerationMode = "chat"
    conversation_id: str | None = Field(default=None, description="Continue an existing conversation.")
    audio: list[str] | None = Field(default=None, description="Clip ids to attach as reference audio.")
    loop: bool = False
    webhook_url: str | None = None
    metadata: dict[str, Any] | None = Field(default=None, description="Echoed back on the task.")

    @field_validator("prompt")
    @classmethod
    def _prompt_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("prompt must not be blank")
        return value.strip()

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        tags = [t.strip() for t in value if t and t.strip()]
        return tags or None

    @model_validator(mode="after")
    def _mode_rules(self) -> MusicGenerationRequest:
        if self.mode == "chat" and self.count != 1:
            raise ValueError("count > 1 is only supported in direct mode")
        return self


class LyricsRequest(BaseModel):
    model_config = {"extra": "forbid"}

    prompt: str = Field(..., min_length=1, max_length=4000, description="What the song should be about.")
    model: str | None = None
    webhook_url: str | None = None
    metadata: dict[str, Any] | None = None


class ChatRequest(BaseModel):
    model_config = {"extra": "forbid"}

    message: str = Field(..., min_length=1, max_length=8000)
    model: str | None = None
    lyrics: str | None = None
    instrumental: bool = False
    audio: list[str] | None = None
    loop: bool = False
    webhook_url: str | None = None
    metadata: dict[str, Any] | None = None


class UrlImportRequest(BaseModel):
    model_config = {"extra": "forbid"}

    url: str = Field(..., min_length=8)
    remove_vocals: bool = False


class ClipUpdateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    title: str | None = Field(default=None, max_length=200)
    privacy: Literal["public", "unlisted", "private"] | None = None
    allow_public_use: bool | None = None
    is_favorite: bool | None = None
    preference_state: Literal["liked", "disliked"] | None = None


class TaskListResponse(BaseModel):
    tasks: list[dict[str, Any]]
    total: int
    limit: int
    offset: int


class SessionImportRequest(BaseModel):
    model_config = {"extra": "forbid"}

    value: str = Field(..., min_length=10, description="Cookie header, base64-... cookie value, or session JSON.")


class WebhookTestRequest(BaseModel):
    model_config = {"extra": "forbid"}

    url: str
    payload: dict[str, Any] | None = None

