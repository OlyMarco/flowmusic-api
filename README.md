# FlowMusic API

> Self-hosted REST gateway for **Google Flow Music** (`flowmusic.app`, Lyria), built on the
> real web session instead of browser automation.

<p align="center">
  <img src="https://img.shields.io/badge/Release-v1.0.0-2496ED?style=flat-square" alt="Release 1.0.0">
  <img src="https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square" alt="FastAPI">
  <img src="https://img.shields.io/badge/OpenAPI-3.1-6BA539?style=flat-square" alt="OpenAPI 3.1">
  <img src="https://img.shields.io/badge/Tests-20_passed-2ea44f?style=flat-square" alt="Tests">
  <img src="https://img.shields.io/badge/License-MIT-green.svg?style=flat-square" alt="License MIT">
</p>

FlowMusic API turns one FlowMusic account into a documented, observable HTTP service:
asynchronous generation jobs, server-sent-event progress, a live control-room dashboard,
clip downloads, stem splitting, seamless game loops, cover art, music videos, playlists,
projects, search, social reads and a typed pass-through for the remaining upstream routes.

> [!IMPORTANT]
> This is an unofficial client for an undocumented private API. It exists for protocol
> research and personal use. Use a dedicated Google account, never your primary one.
> Credits are real: every generation spends them.

---

## Table of contents

- [Why this exists](#why-this-exists)
- [Feature highlights](#feature-highlights)
- [Quick start](#quick-start)
- [Credentials: exactly which cookies and tokens you must provide](#credentials-exactly-which-cookies-and-tokens-you-must-provide)
- [Configuration](#configuration)
- [API reference](#api-reference)
- [Task lifecycle and progress](#task-lifecycle-and-progress)
- [Server-sent events](#server-sent-events)
- [Webhooks](#webhooks)
- [Dashboard](#dashboard)
- [Error model](#error-model)
- [Operations](#operations)
- [Docker and reverse proxy](#docker-and-reverse-proxy)
- [Project layout](#project-layout)
- [Development](#development)
- [Coverage of upstream features](#coverage-of-upstream-features)
- [Troubleshooting](#troubleshooting)
- [Disclaimer](#disclaimer)

---

## Why this exists

FlowMusic's web client talks to a private backend at `https://www.flowmusic.app/__api/*` and
keeps its Supabase session in chunked browser cookies. The upstream work is done by
[`flowmusic-cli`](https://github.com/JvanLeeuwen4/flowmusic-cli), an MIT-licensed Python package
that implements login, token rotation, SSE job streaming, render polling and downloads.

This project is the service layer around that engine:

| Concern | This repository |
|---|---|
| Public interface | Versioned REST + OpenAPI 3.1 at `/docs` |
| Long-running work | Queue, worker threads, SQLite-backed task state |
| Progress | Stage-based, monotonic, explicitly labelled *estimate* |
| Observability | `/health`, `/ready`, `/v1/metrics`, request ids, structured logs |
| Resilience | Shared HTTP pool, circuit breaker, retry mapping, cancellation |
| Operations | Docker, Nginx example, retention, cache control, dashboard |

It is a **gateway**, not a reimplementation: no OAuth flow is reinvented, no fake progress is
invented, and no upstream token is ever returned to an API consumer.

---

## Feature highlights

- **Async by default.** `POST /v1/music/generations` answers `202` with a task id in milliseconds.
- **Real stage progress.** `queued -> agent_working -> rendering -> completed`, persisted and streamed.
- **Two generation modes.** `chat` (the co-producer agent decides, may ask a follow-up) and
  `direct` (verbatim `sound_prompt`, exact lyrics, `count` takes).
- **Control-room dashboard.** Live task table, progress bars, event log, credits, breaker state.
- **Everything the web client can do.** Library, favorites, stems, loops, covers, videos,
  playlists, projects, search, discovery, settings, social reads, plus a raw proxy.
- **Album-art pipeline.** Generate a cover and attach it to a clip, playlist or project in one call.
- **Game audio.** Seamless loop detection with `smpl` chunk tagging for Godot and Unity.
- **Production guards.** Optional API key, per-client rate limit, body limits, HMAC webhooks,
  restart recovery, event retention and request tracing.

---

## Quick start

### Local (Windows, PowerShell)

```powershell
cd flowmusic-api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
copy .env.example .env          # then edit .env
.\run.bat
```

### Local (macOS / Linux)

```bash
cd flowmusic-api
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env            # then edit .env
.venv/bin/python -m flowmusic_api
```

Open:

| URL | Purpose |
|---|---|
| `http://127.0.0.1:8000/` | Live dashboard |
| `http://127.0.0.1:8000/docs` | Swagger UI (interactive OpenAPI) |
| `http://127.0.0.1:8000/redoc` | ReDoc |
| `http://127.0.0.1:8000/health` | Liveness |
| `http://127.0.0.1:8000/ready` | Readiness with dependency checks |

The first start imports your cookie file once and logs `Session bootstrap: {...}`.
If you set `FLOWMUSIC_API_KEY`, the dashboard asks for it and stores it in `localStorage`.

---

## Credentials: exactly which cookies and tokens you must provide

This is the part that breaks most deployments, so it is spelled out precisely.

### 1. What the service needs

Exactly **one** thing: a valid **Supabase session** for `flowmusic.app`.
That session is a JSON object with four fields:

```json
{
  "access_token": "<JWT, about 1 hour lifetime>",
  "refresh_token": "<opaque single-use token>",
  "expires_at": 1795763952,
  "user": { "id": "<supabase user uuid>", "email": "<google account email>" }
}
```

Nothing else is required. You do **not** need an API key from FlowMusic, a Google OAuth client,
a billing token, or any `__Secure-*PSID` Google cookie.

### 2. Where that session lives in a browser

The site stores it in **chunked cookies** named:

| Cookie | Required | Notes |
|---|---|---|
| `sb-sb-auth-token.0` | **yes** | First chunk, usually 3000-4000 chars |
| `sb-sb-auth-token.1` | **yes if present** | Continue with `.2`, `.3`, ... if exported |
| `sb-sb-auth-token` (no suffix) | alternative | Some exports store it unsplit |

Rules:

- Concatenate the chunks **in numeric order** (`.0`, then `.1`, then ...) with **no separator**.
- The joined value starts with `base64-` and decodes to the JSON above.
- The domain must be `www.flowmusic.app`; cookie names are case-sensitive.
- A `%`-encoded value is accepted (the importer URL-decodes first).

These cookies are **not** needed and are ignored:

`SID`, `SSID`, `HSID`, `APISID`, `SAPISID`, `__Secure-1PSID*`, `__Secure-3PSID*`,
`NID`, `AEC`, `SEARCH_SAMESITE`, `_ga*`, `theme`, `ph_phc_*_posthog`.

They are ordinary Google and posthog cookies; dropping them keeps your export small and reduces
the blast radius if the file leaks.

**"Only `.0` and `.1`" includes the refresh token.** `sb-sb-auth-token` is not a plain token but a
base64 JSON blob holding `access_token`, `refresh_token`, `expires_at` and `user`. Browsers split
one oversized cookie into `.0`, `.1`, ...; joining them restores the blob. There is no separate
refresh-token cookie to hunt for. If only `.0` exists and it is ~3000+ characters, that is the
complete value.

### 2b. `FLOWMUSIC_API_KEY` is a different thing

| | `sb-sb-auth-token*` cookie | `FLOWMUSIC_API_KEY` |
|---|---|---|
| Issued by | FlowMusic / Supabase | **you**, for this server |
| Protects | your FlowMusic account | your endpoint and credits |
| Required | always | only when exposed beyond loopback |
| Default | — | empty, meaning no auth |

Use `127.0.0.1` and leave the key empty for a local setup. Set a long random key the moment
anything else can reach the port (LAN, Docker network, reverse proxy, public host):

```bash
# generate one and put it in .env
python -c "import secrets; print('FLOWMUSIC_API_KEY=' + secrets.token_urlsafe(32))"
```

Then send `X-API-Key: <key>` or `Authorization: Bearer <key>` with every `/v1` request. The
dashboard prompts for it once and keeps it in `localStorage`.

The two are independent: a valid API key does not make an expired FlowMusic session work, and a
fresh FlowMusic cookie does not bypass a configured API key. The dashboard distinguishes them —
it only shows the key dialog for `invalid_api_key`, never for `session_expired`.

### 3. Accepted input formats

The importer accepts three shapes.

**A. Netscape / tab-separated cookie export** (recommended), one cookie per line:

```
sb-sb-auth-token.0	base64-eyJhY2Nlc3NfdG9rZW4i...	www.flowmusic.app	/	2027-01-01T00:00:00.000Z	3180
sb-sb-auth-token.1	...continued...	www.flowmusic.app	/	2027-01-01T00:00:00.000Z	961
```

Save it at `./cookie`, or point `FLOWMUSIC_COOKIE_FILE` at it. Browser "Export cookies"
extensions, `yt-dlp --cookies`, and DevTools "Copy as cURL" all produce something close.

**B. A `Cookie:` request header** (single line, semicolon separated):

```
sb-sb-auth-token.0=base64-...; sb-sb-auth-token.1=...
```

**C. The raw `base64-...` value** of the joined cookie, or the decoded session JSON itself.

All three shapes are accepted by `POST /v1/account/session/import`, so you never have to
hand-split a chunked cookie:

```bash
# A: tab-separated export (pass the file contents as one string)
curl -X POST http://127.0.0.1:8000/v1/account/session/import \
  -H "Content-Type: application/json" \
  -d "{\"value\": \"$(cat cookie)\"}"

# B: a Cookie: header
curl -X POST http://127.0.0.1:8000/v1/account/session/import \
  -H "Content-Type: application/json" \
  -d '{"value": "sb-sb-auth-token.0=base64-...; sb-sb-auth-token.1=..."}'

# C: a ready session object
curl -X POST http://127.0.0.1:8000/v1/account/session/import \
  -H "Content-Type: application/json" \
  -d '{"access_token": "eyJ...", "refresh_token": "v1.M..."}'
```

A value with no `sb-sb-auth-token` entry is rejected with `400 cookie_session_missing`
instead of being written as a broken session.

### 4. How to extract it (Chrome or Edge, 60 seconds)

1. Sign in at <https://www.flowmusic.app>.
2. Press `F12` -> **Application** -> **Storage** -> **Cookies** -> `https://www.flowmusic.app`.
3. Find `sb-sb-auth-token.0` and `.1`, and copy each **Value**.
4. Join them with no spaces and save:

```powershell
'base64-eyJ...' + '...rest...' | Set-Content -Encoding utf8 cookie
```

Verify without starting the service:

```powershell
.\.venv\Scripts\python.exe -c "from flowmusic_api.engine.auth import session_from_cookie_file; from pathlib import Path; s=session_from_cookie_file(Path('cookie')); print(s.email, s.expires_at)"
```

`fmusic auth import` from `flowmusic-cli` works too; the file format is identical.

### 5. Token rotation: read this before you move servers

Supabase **refresh tokens are single use**. Every refresh returns a new pair and invalidates the
old one. Consequences:

1. On first start the cookie file is decoded and written to
   `data/fmusic_home/profiles/default/session.json`.
2. That import refreshes once, so **the refresh token in your cookie file is now dead**.
3. From then on `session.json` is the credential. Back it up and treat it like a password.
4. Never run two instances, or the CLI, against the same `session.json` at the same time.
   Inside one process the service serialises refreshes with a process lock plus a file lock.
5. To migrate hosts, copy `session.json`, not `cookie`.

If `session.json` is lost, export fresh cookies from the browser again.

### 6. When the refresh token dies

The service detects this instead of hiding it. `session.json` can still contain an email and an
`expires_at`, which used to make `/v1/status` report `logged_in: true` while every real call
returned `401 session_expired`. Now:

- any 401 from upstream flips the session to `logged_in: false`, with the upstream reason in
  `error` and `action: "reimport"`;
- **a rejected token is never overwritten by the older cookie file.** Refresh tokens are single use,
  so the stored file is normally the only valid credential; downgrading it silently would turn a
  recoverable outage into a permanent one.

Recovery:

```bash
# 1. Export fresh sb-sb-auth-token.0 / .1 cookies and write them to ./cookie
# 2. Adopt them; force is implied while a rejection is recorded
curl -X POST -H "X-API-Key: $KEY" http://127.0.0.1:8000/v1/account/session/reimport?force=true

# or rotate the token in place
curl -X POST -H "X-API-Key: $KEY" http://127.0.0.1:8000/v1/account/session/refresh
```

The dashboard shows `session expired — re-export cookies` in the header instead of a green dot,
and stops retrying `/v1/models` in the background so the log stays readable.

### 6b. Which update path to use

Two different things can expire. Identify which one first:

```bash
curl -s http://127.0.0.1:8000/v1/account/session
```

| Response | Meaning | Fix |
|---|---|---|
| `logged_in: true`, `needs_refresh: false` | Healthy | Nothing to do |
| `logged_in: true`, `needs_refresh: true` | Access token is inside its last 60 s | Nothing — the next call, or the keep-alive timer, rotates it |
| `logged_in: false`, `action: "reimport"`, `error` mentions `refresh_rejected` | **The refresh token itself is dead** | Import a fresh cookie, see below |
| `logged_in: false`, no `error` | `session.json` is missing or unreadable | Import a fresh cookie, see below |

**Case 1 — only the access token expired (self-healing).**

The service handles this alone. `session_keepalive_seconds` (default `1800`) makes a background
thread rotate the token once it is past half its life, even with zero traffic. Nothing to do.

**Case 2 — the refresh token is dead (manual).**

This happens after signing out, revoking the session, or leaving the service off long enough for
the token chain to be invalidated. A refresh token is single use, so the copy in `cookie` is spent
the moment the service first starts; re-importing the same file cannot help.

```bash
# 1. Sign in at https://www.flowmusic.app and export sb-sb-auth-token.0/.1 again
# 2. Paste it directly — no need to write ./cookie at all
curl -X POST http://127.0.0.1:8000/v1/account/session/import \
  -H "Content-Type: application/json" \
  -d '{"value": "sb-sb-auth-token.0=base64-...; sb-sb-auth-token.1=..."}'

# 3. Confirm
curl -s http://127.0.0.1:8000/v1/account/session
```

No restart is needed: the import writes `session.json`, clears the recorded failure, and the next
upstream call succeeds. If you prefer the file route instead, replace `./cookie` and use
`POST /v1/account/session/reimport?force=true`.

**Case 3 — rotate in place (only when the token still works).**

`POST /v1/account/session/refresh` forces a rotation immediately. It cannot repair a dead token;
it returns `401 refresh_failed` in that situation. Rotating twice invalidates the first token, so
do not script it on a timer — the keep-alive thread already does the right thing.

### 7. Verifying the session

```bash
curl -H "X-API-Key: $KEY" http://127.0.0.1:8000/v1/account/session
curl -H "X-API-Key: $KEY" http://127.0.0.1:8000/v1/account
curl -H "X-API-Key: $KEY" http://127.0.0.1:8000/v1/models
```

Expected: `logged_in: true`, an email, `access_granted: true`, a non-null credit balance and at
least one model. `POST /v1/account/session/refresh` forces a rotation.

### 8. Security checklist

- [ ] `FLOWMUSIC_API_KEY` is a long random string.
- [ ] `cookie` and `data/` are **not** committed (`.gitignore` covers them).
- [ ] The service is not exposed to the internet without TLS.
- [ ] The account is dedicated and has no payment method you care about.
- [ ] `FLOWMUSIC_EXPOSE_RAW_PROXY=false` if you do not need the pass-through.

---

## Configuration

All settings are environment variables prefixed `FLOWMUSIC_` (see `.env.example`).

### Server

| Variable | Default | Description |
|---|---|---|
| `FLOWMUSIC_HOST` | `127.0.0.1` | Bind address |
| `FLOWMUSIC_PORT` | `8000` | Bind port |
| `FLOWMUSIC_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO` or `WARNING` |
| `FLOWMUSIC_LOG_JSON` | `false` | Emit one JSON object per log line |
| `FLOWMUSIC_API_KEY` | empty | Enables `X-API-Key` / `Bearer` auth |
| `FLOWMUSIC_CORS_ORIGINS` | `*` | Comma separated list, or `*` |
| `FLOWMUSIC_PUBLIC_BASE_URL` | empty | Prefix for `poll_url` and `events_url` |
| `FLOWMUSIC_DOCS_ENABLED` | `true` | Serve `/docs`, `/redoc`, `/openapi.json` |
| `FLOWMUSIC_DASHBOARD_ENABLED` | `true` | Serve `/` and `/dashboard` |
| `FLOWMUSIC_RATE_LIMIT_PER_MINUTE` | `0` | Per-key or per-IP sliding window; `0` disables |

### Storage

| Variable | Default | Description |
|---|---|---|
| `FLOWMUSIC_DATA_DIR` | `data` | SQLite, session, media cache |
| `FLOWMUSIC_COOKIE_FILE` | `cookie` | Cookie export path |
| `FLOWMUSIC_PROFILE` | `default` | Profile under `data/fmusic_home/profiles/` |
| `FLOWMUSIC_EVENT_RETENTION_DAYS` | `14` | Purge SSE history older than this on boot |
| `FLOWMUSIC_MEDIA_CACHE_TTL` | `0` | Seconds; `0` keeps downloads forever |

### Generation and upstream

| Variable | Default | Description |
|---|---|---|
| `FLOWMUSIC_MAX_CONCURRENT_JOBS` | `2` | Worker threads |
| `FLOWMUSIC_GENERATION_TIMEOUT` | `600` | Max seconds waiting for render |
| `FLOWMUSIC_MAX_COUNT` | `4` | Max takes in `direct` mode |
| `FLOWMUSIC_UPSTREAM_TIMEOUT` | `60` | Upstream HTTP timeout |
| `FLOWMUSIC_UPSTREAM_MAX_CONNECTIONS` | `20` | Shared pool size |
| `FLOWMUSIC_UPSTREAM_MAX_KEEPALIVE` | `10` | Keep-alive sockets |
| `FLOWMUSIC_UPSTREAM_USER_AGENT` | versioned UA | Outbound user agent |

### Resilience

| Variable | Default | Description |
|---|---|---|
| `FLOWMUSIC_CIRCUIT_BREAKER_THRESHOLD` | `8` | Consecutive upstream failures before pausing |
| `FLOWMUSIC_CIRCUIT_BREAKER_COOLDOWN` | `30` | Seconds before a probe is allowed |
| `FLOWMUSIC_WEBHOOK_TIMEOUT` | `15` | Per-attempt timeout |
| `FLOWMUSIC_WEBHOOK_MAX_ATTEMPTS` | `3` | Retries per webhook |
| `FLOWMUSIC_WEBHOOK_SECRET` | empty | Enables HMAC-SHA256 signatures |
| `FLOWMUSIC_EXPOSE_RAW_PROXY` | `true` | Enables `/v1/raw/{path}` |

---

## API reference

Base URL: `http://127.0.0.1:8000`. Every `/v1/*` route accepts `X-API-Key` or
`Authorization: Bearer` when auth is enabled. Payloads use `snake_case` and never return upstream
tokens.

### System

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Liveness; always `200` while the process is up |
| `GET` | `/ready` | Readiness: session, breaker, worker count |
| `GET` | `/v1/status` | Version, session, task counters, runner snapshot |
| `GET` | `/v1/metrics` | Request, latency, task, webhook and upstream counters |
| `GET` | `/v1/tasks/stats` | Task counters plus event row count |
| `POST` | `/v1/maintenance/purge-events` | Delete old SSE history |
| `GET` | `/v1/tools` | Catalogue of callable producer tools |

### Account and models

| Method | Path | Description |
|---|---|---|
| `GET` | `/v1/account` | Email, subscription, access, credits |
| `GET` | `/v1/account/credits` | Balance plus top-up transactions |
| `GET` | `/v1/account/session` | Session state (never the tokens) |
| `POST` | `/v1/account/session/import` | Import cookie header, base64 or JSON |
| `POST` | `/v1/account/session/reimport` | Re-seed from the cookie file (`?force=true` to override) |
| `POST` | `/v1/account/session/refresh` | Force a token rotation |
| `GET` | `/v1/models` | Live model catalogue with default marker |
| `GET` | `/v1/models/{id}` | One model |
| `GET` | `/v1/suggestions` | Style vocabulary |
| `GET` | `/v1/templates` | Sound-condition templates |

### Generation

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/music/generations` | Queue generation, returns `202` |
| `GET` | `/v1/music/generations/{task_id}` | Generation-only lookup |
| `GET` | `/v1/music/tasks` | List with `status`, `kind`, `query`, `active_only` |
| `GET` | `/v1/music/tasks/{task_id}` | Full task with `result` and `error` |
| `GET` | `/v1/music/tasks/{task_id}/events` | SSE stream with replay |
| `POST` | `/v1/music/tasks/{task_id}/cancel` | Cooperative cancel |
| `DELETE` | `/v1/music/tasks/{task_id}` | Delete a finished task |

Request body:

```json
{
  "prompt": "nostalgic Mandopop about summer evenings",
  "tags": ["Mandopop", "Dreamy", "Female Vocals", "92 BPM"],
  "model": "Lyria 3.5",
  "lyrics": "[Verse 1]\nThe summer wind...",
  "instrumental": false,
  "title": "Summer Memories",
  "mode": "chat",
  "count": 1,
  "conversation_id": null,
  "audio": ["<clip_id>"],
  "loop": false,
  "webhook_url": "https://example.com/hooks/flowmusic"
}
```

- `tags` are prepended to the prompt (`"a, b, prompt"`); upstream has no separate tag field.
- `mode: "chat"` lets the producer agent choose takes and possibly ask a question.
- `mode: "direct"` calls `audio__create_song` with your exact prompt; `count` applies here only.
- `audio` attaches existing clip ids as reference audio.
- `loop` asks for loop-friendly output; use the loop endpoint for real seamless cutting.

### Lyrics and conversations

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/music/lyrics` | Async lyrics generation task |
| `GET` | `/v1/music/conversations` | Conversation list |
| `GET` | `/v1/music/conversations/{id}` | Conversation plus clip ids |
| `GET` | `/v1/music/conversations/{id}/messages` | Normalised transcript |
| `POST` | `/v1/music/conversations/{id}/messages` | Continue or modify, async task |
| `PATCH` | `/v1/music/conversations/{id}` | Rename |
| `DELETE` | `/v1/music/conversations/{id}` | Delete |

### Clips

| Method | Path | Description |
|---|---|---|
| `GET` | `/v1/music/clips` | Paginated library |
| `GET` | `/v1/music/clips/favorites` | Favorites |
| `GET` | `/v1/music/clips/{id}` | Metadata, lyrics, URLs |
| `PATCH` | `/v1/music/clips/{id}` | Title, privacy, public use, favorite, preference |
| `POST` | `/v1/music/clips/batch` | Metadata for many ids |
| `DELETE` | `/v1/music/clips/{id}` | Delete one |
| `POST` | `/v1/music/clips/delete` | Delete many |
| `POST` / `DELETE` | `/v1/music/clips/{id}/favorite` | Favorite toggle |
| `GET` | `/v1/music/clips/{id}/download?format=m4a\|wav\|cover` | Proxied, cached download |
| `GET` | `/v1/music/clips/{id}/urls` | Service download URLs |
| `GET` | `/v1/music/clips/{id}/transcription` | Vocal transcription |
| `GET` | `/v1/music/clips/{id}/lyrics-timestamps` | Timed lyrics if available |
| `GET` | `/v1/music/clips/{id}/lineage` | Remix lineage |
| `POST` | `/v1/music/clips/{id}/stems` | Split into four stems |
| `GET` | `/v1/music/clips/{id}/stems/{name}` | Download a stem |
| `POST` | `/v1/music/clips/{id}/loop?loop_format=ogg\|wav\|both` | Seamless loop |
| `GET` | `/v1/music/clips/{id}/loop/download?format=ogg\|wav` | Download loop |

### Media, uploads and tools

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/images` | Generate cover art, optional attach |
| `POST` | `/v1/music/tools/{tool_name}` | Direct producer tool call (async task) |
| `POST` | `/v1/music/uploads` | Multipart audio upload, 40 MB max |
| `POST` | `/v1/music/uploads/from-url` | Upload from a URL |
| `POST` | `/v1/music/images` | Multipart image upload |
| `POST` | `/v1/media/clips/{id}/video` | Render shareable video |
| `GET` | `/v1/media/clips/{id}/video-status` | Video status |
| `GET` | `/v1/media/videos` | My videos |
| `GET` | `/v1/media/videos/quota` | Social video quota |
| `GET` | `/v1/media/videos/{id}` | Video metadata |
| `GET` | `/v1/media/videos/{id}/status` | Video status |
| `POST` / `DELETE` | `/v1/media/videos/{id}/favorite` | Favorite toggle |
| `DELETE` | `/v1/media/videos/{id}` | Delete |
| `POST` | `/v1/media/videos/generate` | Generate a music video |
| `POST` | `/v1/media/videos/upload` | Upload a video |

### Library, discovery and social

| Method | Path | Description |
|---|---|---|
| `GET` / `POST` | `/v1/playlists` | List mine or create |
| `GET` | `/v1/playlists/following` | Followed playlists |
| `GET` | `/v1/playlists/trending/{period}` | `daily`, `weekly` or `monthly` |
| `GET` / `PATCH` / `DELETE` | `/v1/playlists/{id}` | Read, update or delete |
| `POST` | `/v1/playlists/add` | Add clips |
| `POST` | `/v1/playlists/{id}/reorder` | Reorder |
| `DELETE` | `/v1/playlists/{id}/tracks` | Remove clips |
| `POST` / `DELETE` | `/v1/playlists/{id}/favorite` | Favorite toggle |
| `GET` | `/v1/users/{id}/playlists` | Another user's playlists |
| `GET` / `POST` | `/v1/projects` | List or create |
| `GET` / `PATCH` / `DELETE` | `/v1/projects/{id}` | Read, update or delete |
| `GET` | `/v1/projects/{id}/clips` | Project clip ids |
| `GET` / `POST` | `/v1/projects/{id}/conversations` | Project conversations |
| `POST` | `/v1/search` | `type`: `clips`, `users` or `playlists` |
| `GET` | `/v1/discover/clips` | `filter`: featured, live, today, week, month, all |
| `GET` | `/v1/discover/playlists` | Featured playlists |
| `GET` | `/v1/discover/videos` | Featured videos |
| `GET` | `/v1/discover/spaces` | Featured spaces |
| `GET` | `/v1/library/audio` | Audio asset library |
| `GET` | `/v1/library/lyrics` | Lyrics library |
| `GET` | `/v1/spaces` | My spaces |
| `GET` | `/v1/settings` | Settings bundle |
| `PATCH` | `/v1/settings/custom-instructions` | Producer instructions |
| `PATCH` | `/v1/settings/safe-mode` | Safe mode |
| `PATCH` | `/v1/settings/watermark` | Watermark |
| `GET` / `PATCH` | `/v1/profile` | Profile and pinned clips |
| `GET` | `/v1/social/users/{id}` | Public profile, username, stats |
| `GET` | `/v1/social/users/{id}/clips` | Public clips |
| `GET` | `/v1/social/users/{id}/followers` | Followers |
| `GET` | `/v1/social/users/{id}/following` | Following |
| `GET` | `/v1/social/users/{id}/is-following` | Follow state |
| `POST` | `/v1/social/users/{id}/follow?follow=true\|false` | Follow or unfollow |
| `GET` | `/v1/social/users/{id}/clip-pins` | Pinned clips |
| `GET` | `/v1/social/usernames/{name}` | Resolve a username |

### Raw proxy

| Method | Path | Description |
|---|---|---|
| `GET` | `/v1/raw/endpoints` | Curated allow-list |
| `GET` / `POST` / `PATCH` / `DELETE` | `/v1/raw/{path}` | Authenticated upstream pass-through |

`/admin/*`, `/cron/*`, `/webhooks/*`, `/auth/*` and `/ws/*` are always blocked with `403`
`endpoint_blocked`. Upstream `4xx` bodies are mapped into the standard error envelope.

---

## Task lifecycle and progress

```
queued -> running/starting -> running/agent_working -> running/rendering -> completed
                                   |                        |
                                   +-> needs_input          +-> failed
                                   +-> failed                   (policy, credits, network)
```

Every task row stores `status`, `stage`, `progress`, timestamps, `result_json` and `error_json`.

`progress` is a **monotonic estimate** derived from the current stage, and every payload sets
`progress_is_estimate: true`. It never goes backwards and never invents a frame-accurate
percentage:

| Stage | Progress |
|---|---|
| `queued` | 0 |
| `starting` | 5 |
| `agent_working` | 20 |
| `tool_result` | 42 |
| `rendering` | 55 |
| `clip_ready` | 80 |
| `done` | 100 |

`needs_input` means the co-producer asked a question; answer with
`POST /v1/music/conversations/{id}/messages`.

Cancellation is cooperative: a queued task is skipped, a running one keeps its upstream work but
the local result is discarded, and the task stays `cancelled`.

---

## Server-sent events

```
GET /v1/music/tasks/{task_id}/events?follow=true
Last-Event-ID: 42
```

- Frames follow the SSE spec: `id:`, `event:` and `data:` (JSON).
- Persisted events are replayed first, then live events stream.
- `Last-Event-ID` (header or `last_event_id` query) resumes without duplicates.
- A `: ping` comment every 15 s keeps proxies from closing the connection.
- The stream ends after `task.completed`, `task.failed`, `task.needs_input` or `task.cancelled`.
- `follow=false` returns the backlog and closes immediately.

```
id: 12
event: task.progress
data: {"seq":12,"type":"task.progress","stage":"rendering","data":{"kind":"clip_ready","progress":80}}
```

---

## Webhooks

Add `webhook_url` to any task. On completion the service POSTs one event:

```json
{
  "event": "music.generation.completed",
  "task_id": "fm_1a2b3c4d5e6f7788",
  "status": "completed",
  "created_at": 1795764000.12,
  "data": { "songs": [ ... ] }
}
```

With `FLOWMUSIC_WEBHOOK_SECRET` set, each request also carries:

```
X-FlowMusic-Timestamp: 1795764000
X-FlowMusic-Signature: sha256=<hex hmac of "timestamp.body">
```

Verify with `HMAC_SHA256(secret, timestamp + "." + raw_body)`. Delivery uses up to
`FLOWMUSIC_WEBHOOK_MAX_ATTEMPTS` attempts with backoff, and the outcome is stored on the task as
`webhook.status` and `webhook.attempts`.

---

## Dashboard

`http://127.0.0.1:8000/` (also `/dashboard`) is a zero-build control room:

- Session badge, credit balance and subscription tier.
- Live counters: running, queued, completed, failed, p95 latency and breaker state.
- Composer for chat or direct generation with tags, lyrics, title, model and takes.
- Live task table with progress bars, stage labels and elapsed time.
- Drawer with full JSON, an SSE event log and per-song `m4a`, `wav` and open links.
- Filter tabs (all, active, completed, failed) plus id and prompt search.
- API key dialog stored only in `localStorage`.

The theme follows the Anthropic/Claude palette: warm paper `#F0EFEA`, near-black ink `#191919`,
terracotta accent `#D0684E`, serif headings and white cards with hairline borders. No external
fonts, no build step, no framework — every asset is served from `src/flowmusic_api/web/`.

The header degrades honestly: if the upstream session dies it shows
`session expired — re-export cookies` (with the upstream reason in the tooltip) rather than a
green dot, and it does not open the API-key dialog for a problem a key cannot fix.

Disable with `FLOWMUSIC_DASHBOARD_ENABLED=false` if you only want the JSON API.

---

## Error model

Every failure returns one envelope, including validation errors:

```json
{
  "error": {
    "type": "OutOfCredits",
    "code": "out_of_credits",
    "message": "Insufficient credits",
    "retryable": false,
    "hint": "Credits refill daily or with your subscription.",
    "upstream_status": 402,
    "request_id": "5f2c9d1e8a7b4c3d"
  }
}
```

| HTTP | Code | Meaning |
|---|---|---|
| 400 | `invalid_request`, `count_too_large`, `unknown_model` | Bad input |
| 401 | `invalid_api_key`, `session_expired`, `not_logged_in` | Auth or session |
| 402 | `out_of_credits` | Quota exhausted |
| 403 | `no_access`, `endpoint_blocked` | Region or plan gate, blocked proxy path |
| 404 | `task_not_found`, `not_found`, `unknown_tool` | Missing resource |
| 409 | `task_finished`, `task_active` | Illegal state transition |
| 413 | `payload_too_large` | Body limit |
| 422 | `validation_failed`, `content_blocked` | Schema or content policy |
| 429 | `rate_limited`, `client_rate_limited` | Upstream or local limiter |
| 502 / 503 / 504 | `generation_failed`, `upstream_unavailable`, `upstream_timeout` | Upstream failure |

`X-Request-Id` is echoed on every response and included in error bodies.

---

## Operations

- **Logs**: one line per request with method, path, status, latency and request id.
- **Metrics**: `/v1/metrics` returns counters plus a bucketed latency histogram (p50, p95, p99).
- **Readiness**: `/ready` checks session, breaker and workers; use it behind load balancers.
- **Restart recovery**: unfinished tasks are marked `failed` with `service_restarted` on boot.
- **Retention**: SSE history older than `FLOWMUSIC_EVENT_RETENTION_DAYS` is purged at startup and
  on demand via `POST /v1/maintenance/purge-events`.
- **Cache**: downloads land in `data/cache/`; loops and stems are cached per clip id.
- **Concurrency**: keep `FLOWMUSIC_MAX_CONCURRENT_JOBS` low (2-3). Each worker holds one upstream
  stream plus one render poll.
- **Single process**: SQLite and the session file assume one writer. Do not run `--workers > 1`
  against the same `data/` directory.

---

## Docker and reverse proxy

```bash
docker compose up -d --build
docker compose logs -f flowmusic-api
```

`docker-compose.yml` mounts `./data` (durable) and `./cookie` (read-only seed) and reads `.env`.

Nginx essentials, with the full example in `deploy/nginx.conf.example`:

```nginx
location ~ ^/v1/music/tasks/.*/events$ {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Connection '';
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 1800s;
}
```

SSE needs `proxy_buffering off`; audio downloads need a generous `proxy_read_timeout` and
`client_max_body_size 48m`.

---

## Project layout

```
flowmusic-api/
├── src/flowmusic_api/
│   ├── main.py               app factory, lifespan, error handlers
│   ├── __main__.py           `python -m flowmusic_api`
│   ├── config.py             FLOWMUSIC_* settings
│   ├── middleware.py         request id, body limits, rate limiter
│   ├── metrics.py            in-process counters and latency histogram
│   ├── resilience.py         circuit breaker
│   ├── security.py           API key auth
│   ├── database.py           SQLite tasks, events, cache
│   ├── presenters.py         task and SSE serialisation
│   ├── progress.py           stage to progress mapping
│   ├── schemas.py            request models
│   ├── errors.py             upstream to HTTP error mapping
│   ├── webhooks.py           signed webhook delivery
│   ├── engine/
│   │   ├── auth.py           cookie import, session, token lock
│   │   ├── service.py        all upstream operations
│   │   └── endpoints.py      raw-proxy allow-list
│   ├── workers/runner.py     queue, workers, event bus
│   ├── api/                  routers by domain
│   └── web/                  dashboard (HTML, CSS, JS, no build step)
├── tests/                    pytest suite, no network
├── deploy/nginx.conf.example
├── examples/                 client scripts and curl cookbook
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
└── .env.example
```

---

## Development

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest tests -q
.venv/bin/python -m ruff check src tests
.venv/bin/python -m flowmusic_api --reload
```

The test suite uses a temporary data directory and monkeypatched engine methods, so it never
spends credits or touches the real account.

> **Credential safety:** `Settings.cookie_file` defaults to `./cookie` resolved against the
> repository root, so a test that builds `Settings()` without overriding it would read and write
> your real export. `tests/conftest.py` installs an autouse fixture that chdirs every test into a
> throwaway directory, making that impossible. Keep it, and still pass
> `cookie_file=tmp_path / "cookie"` in any fixture that touches credentials.

---

## Coverage of upstream features

The FlowMusic backend exposes roughly 300 routes. About 90 are usable by a normal account; the
rest are admin, cron, webhook receivers, feature flags or WebSocket internals.

| Area | Status |
|---|---|
| Models, account, credits, subscription | Typed |
| Generation (chat and direct), lyrics | Typed, async |
| Conversations (read, continue, rename, delete) | Typed |
| Clips (list, detail, update, delete, favorites) | Typed |
| Downloads (m4a, wav, cover), transcription, timestamps | Typed |
| Stems, seamless loops | Typed |
| Cover art, image upload | Typed |
| Videos (clip render, generate, list, status, quota) | Typed |
| Audio upload (multipart, URL) | Typed |
| Playlists, projects, search, discovery | Typed |
| Settings, profile, social reads | Typed |
| Producer tools (27 tools) | Typed dispatcher |
| Everything else a normal account can call | `/v1/raw/{path}` |
| Admin, cron, webhooks, auth, WebSocket | Permanently blocked |

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `cookie_session_missing` on boot | Cookie file has no `sb-sb-auth-token*` | Re-export and keep the `.0` / `.1` suffix |
| `cookie_undecodable` | Chunks joined out of order or truncated | Concatenate `.0` then `.1`, no separators |
| `session_expired` | Refresh token already rotated or revoked | `POST /v1/account/session/reimport?force=true` with fresh cookies |
| `no_access` | Account has no FlowMusic access | Check plan and region in the official app |
| `out_of_credits` | Quota exhausted | Wait for a refill or top up |
| `rate_limited` | Producer busy | Retry with backoff and lower concurrency |
| Task stuck in `queued` | All workers busy | Raise `FLOWMUSIC_MAX_CONCURRENT_JOBS` |
| `upstream_unavailable` | Breaker open | Wait for the cooldown and check `/ready` |
| SSE closes immediately | Task already finished | Use `follow=false` for backlog only |
| Download returns `404` | Rendition not ready | Poll the task until `completed` |

---

## Disclaimer

This project is provided for protocol research and personal use only. It is not affiliated with
Google or FlowMusic. Using an unofficial client may violate the upstream terms of service and can
lead to rate limits or account restrictions. You are responsible for the account, credits and
content you use with it. Prefer the official client, never share credentials and never resell
access.

MIT licensed. See [LICENSE](LICENSE).
