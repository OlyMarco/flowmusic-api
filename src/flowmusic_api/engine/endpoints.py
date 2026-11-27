"""Catalogue of upstream endpoints exposed through the raw proxy.

The upstream backend has roughly 300 routes. Most are admin, cron, webhook
receivers or WebSocket internals and stay blocked. This list documents the
handful that a normal account may call through ``/v1/raw/{path}``.
"""

from __future__ import annotations

PUBLIC_ENDPOINTS: list[dict[str, str]] = [
    # account
    {"method": "GET", "path": "/users/me", "summary": "Current user flags"},
    {"method": "GET", "path": "/subscription", "summary": "Subscription tier"},
    {"method": "GET", "path": "/billing/credits", "summary": "Credits and token transactions"},
    {"method": "GET", "path": "/producer/access-granted", "summary": "FlowMusic access flag"},
    {"method": "GET", "path": "/users/settings/onboarding", "summary": "Onboarding flags"},
    {"method": "GET", "path": "/users/settings/safe-mode", "summary": "Safe mode setting"},
    {"method": "GET", "path": "/users/settings/custom-instructions", "summary": "Custom producer instructions"},
    {"method": "PATCH", "path": "/users/settings/custom-instructions", "summary": "Update custom instructions"},
    {"method": "GET", "path": "/users/settings/enable-watermark", "summary": "Watermark setting"},
    {"method": "PATCH", "path": "/users/settings/enable-watermark", "summary": "Update watermark setting"},
    {"method": "GET", "path": "/users/settings/push-preferences", "summary": "Push notification preferences"},
    # models and inspiration
    {"method": "GET", "path": "/models", "summary": "Available Lyria models"},
    {"method": "GET", "path": "/suggestions", "summary": "Style suggestion vocabulary"},
    {"method": "GET", "path": "/templates", "summary": "Random sound-condition templates"},
    # library
    {"method": "GET", "path": "/clips/auth-user", "summary": "List own clips"},
    {"method": "POST", "path": "/clips", "summary": "Batch clip lookup"},
    {"method": "GET", "path": "/clips/favorites", "summary": "Favourite clips"},
    {"method": "PATCH", "path": "/clips/{clip_id}", "summary": "Update clip"},
    {"method": "POST", "path": "/clips/delete", "summary": "Delete clips"},
    {"method": "GET", "path": "/clips/user/{user_id}", "summary": "Public clips of a user"},
    {"method": "POST", "path": "/search/clips", "summary": "Search clips"},
    {"method": "GET", "path": "/stems/clip/{clip_id}", "summary": "Split stems"},
    {"method": "GET", "path": "/v2/clip/{clip_id}/transcription-status", "summary": "Lyrics transcription"},
    {"method": "POST", "path": "/v2/generations/favorite", "summary": "Favourite a clip"},
    {"method": "POST", "path": "/v2/generations/user_clip_state_preference", "summary": "Like or dislike a clip"},
    # conversations
    {"method": "GET", "path": "/conversations", "summary": "List conversations"},
    {"method": "GET", "path": "/conversations/{conversation_id}", "summary": "Conversation transcript"},
    {"method": "PATCH", "path": "/conversations/{conversation_id}", "summary": "Rename conversation"},
    {"method": "DELETE", "path": "/conversations/{conversation_id}", "summary": "Delete conversation"},
    {"method": "POST", "path": "/conversation", "summary": "Send producer message"},
    {"method": "POST", "path": "/producer/tool-call", "summary": "Send a raw producer tool call"},
    {"method": "GET", "path": "/audio-create-song-status/{operation_id}", "summary": "Render status"},
    # playlists and projects
    {"method": "GET", "path": "/playlists", "summary": "Playlists by id"},
    {"method": "POST", "path": "/playlists", "summary": "Create playlist"},
    {"method": "GET", "path": "/playlists/following", "summary": "Followed playlists"},
    {"method": "GET", "path": "/playlists/trending/daily", "summary": "Trending playlists, daily"},
    {"method": "GET", "path": "/projects", "summary": "List projects"},
    {"method": "POST", "path": "/projects", "summary": "Create project"},
    # discovery and social
    {"method": "GET", "path": "/featured/clips/{filter}", "summary": "Featured clips"},
    {"method": "GET", "path": "/featured/playlists", "summary": "Featured playlists"},
    {"method": "POST", "path": "/search/users", "summary": "Search users"},
    {"method": "GET", "path": "/users/profile/{user_id}", "summary": "User profile"},
    {"method": "GET", "path": "/followers/{user_id}", "summary": "Followers"},
    {"method": "GET", "path": "/following/{user_id}", "summary": "Following"},
    {"method": "GET", "path": "/oembed", "summary": "oEmbed for a song URL"},
    # uploads
    {"method": "GET", "path": "/producer/upload-audio/{clip_id}", "summary": "Upload audio metadata"},
    {"method": "GET", "path": "/producer/upload-audio/{clip_id}/vocal-check-status", "summary": "Vocal check"},
]

# Prefixes that must never be reachable through the raw proxy.
BLOCKED_PREFIXES: tuple[str, ...] = (
    "/admin",
    "/cron",
    "/webhooks",
    "/auth",
    "/ws",
)


def is_blocked(path: str) -> bool:
    cleaned = "/" + path.lstrip("/")
    return any(cleaned == prefix or cleaned.startswith(prefix + "/") for prefix in BLOCKED_PREFIXES)


__all__ = ["PUBLIC_ENDPOINTS", "BLOCKED_PREFIXES", "is_blocked"]
