# FlowMusic API

## Getting the session cookies

You need exactly one credential: the Supabase session cookie for `www.flowmusic.app`.

| Cookie name | Required |
|---|---|
| `sb-sb-auth-token.0` | yes |
| `sb-sb-auth-token.1` | yes if present |
| `sb-sb-auth-token.2+` | yes if present |
| `sb-sb-auth-token` (unsplit) | alternative |

### The refresh token is *inside* this cookie

There is no separate cookie to export. `sb-sb-auth-token` is not a plain token: it is a
base64 JSON blob that already contains both tokens:

```json
{
  "access_token": "eyJ...",
  "refresh_token": "v1.M...",
  "expires_at": 1795763952,
  "user": { "id": "...", "email": "you@example.com" }
}
```

So "only `.0` and `.1`" means "the whole session, including the refresh token". Cookie size
limits force browsers to split one large value across `.0`, `.1`, ...; joining the chunks in
numeric order with **no separator** restores that single JSON blob.

The service needs the refresh token because access tokens live about one hour. Every hour it
POSTs the refresh token to Supabase, gets a new access+refresh pair, and writes the pair to
`data/fmusic_home/profiles/default/session.json`.

If the export is 3000+ characters and only `.0` exists, that is complete — one chunk is enough.

### Not required

`SID`, `SSID`, `HSID`, `APISID`, `SAPISID`, `__Secure-1PSID*`, `__Secure-3PSID*`, `NID`,
`AEC`, `SEARCH_SAMESITE`, `_ga*`, `theme`, `ph_phc_*_posthog`. These are Google and
posthog cookies with no bearing on FlowMusic auth.

## How to export

1. Sign in at https://www.flowmusic.app.
2. `F12` -> Application -> Storage -> Cookies -> `https://www.flowmusic.app`.
3. Copy the values of `sb-sb-auth-token.0` and `sb-sb-auth-token.1`.
4. Save them joined into `cookie` (tab separated export also works):

```powershell
'base64-eyJ...' + '...rest...' | Set-Content -Encoding utf8 cookie
```

Accepted input formats for `POST /v1/account/session/import`:

```json
{"value": "sb-sb-auth-token.0=base64-...; sb-sb-auth-token.1=..."}
{"value": "base64-eyJhY2Nlc3NfdG9rZW4i..."}
{"value": "{\"access_token\":\"eyJ...\",\"refresh_token\":\"v1.M...\"}"}
```

## Rotation warning

Supabase refresh tokens are single use. The first service start consumes the token in `cookie`
and writes a fresh pair to `data/fmusic_home/profiles/default/session.json`. From then on:

- `session.json` is the credential; back it up like a password.
- Moving hosts means copying `session.json`, not `cookie`.
- Never run two instances (or the CLI) against the same session at the same time.

See the "Credentials" section of [README.md](../README.md) for the full checklist.

## FLOWMUSIC_API_KEY is not a credential

Do not confuse the two:

| | `sb-sb-auth-token*` cookie | `FLOWMUSIC_API_KEY` |
|---|---|---|
| Belongs to | FlowMusic / Supabase | **this** service |
| Direction | you -> FlowMusic upstream | your clients -> your server |
| Purpose | proves who the generation runs as | decides who may call your endpoint |
| Default | required | empty = no auth |

The API key is optional and off by default. Set it only when the service is reachable by
something other than you — a LAN, a container network, a reverse proxy. It protects your
credits and your task history from anyone who can reach the port. It is **not** issued by
FlowMusic and it does not authenticate you to FlowMusic in any way.

```bash
# bind to loopback only: no API key needed
flowmusic-api --host 127.0.0.1

# exposed beyond loopback: set a key
FLOWMUSIC_API_KEY=$(python -c "import secrets;print(secrets.token_urlsafe(32))")
```

If it is set, send `X-API-Key: <key>` or `Authorization: Bearer <key>` on every `/v1` call,
and the dashboard will prompt for it once (stored in `localStorage`).
