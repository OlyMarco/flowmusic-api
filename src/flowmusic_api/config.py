"""Runtime configuration loaded from ``FLOWMUSIC_*`` environment variables / ``.env``."""

from __future__ import annotations

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# src/flowmusic_api/config.py -> repository root
BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """All tunables for the service. Every field maps to ``FLOWMUSIC_<NAME>``."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_prefix="FLOWMUSIC_",
        case_sensitive=False,
        extra="ignore",
    )

    # --- server ---------------------------------------------------------
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    log_json: bool = False
    api_key: str = ""
    cors_origins: str = "*"  # comma separated, or "*" for any
    public_base_url: str = ""  # e.g. https://music-api.example.com
    docs_enabled: bool = True
    dashboard_enabled: bool = True
    dashboard_refresh_ms: int = 3000
    rate_limit_per_minute: int = 0  # 0 disables the per-client limiter

    # --- storage --------------------------------------------------------
    data_dir: Path = Path("data")
    cookie_file: Path = Path("cookie")
    profile: str = "default"
    media_cache_ttl: float = 0.0  # 0 = keep downloaded media forever
    event_retention_days: int = 14

    # --- generation -----------------------------------------------------
    max_concurrent_jobs: int = 2
    generation_timeout: float = 600.0
    render_poll_interval: float = 3.0
    max_count: int = 4
    #: Refresh the session on a timer even when no requests arrive. Supabase access
    #: tokens last 3600s, so 1800s keeps every rotation well inside the window.
    #: Set to 0 to disable (the session then only refreshes on demand).
    session_keepalive_seconds: float = 1800.0
    upstream_timeout: float = 60.0
    upstream_user_agent: str = "flowmusic-api/1.0.0 (+https://github.com/flowmusic-api)"
    upstream_max_connections: int = 20
    upstream_max_keepalive: int = 10
    webhook_timeout: float = 15.0
    webhook_secret: str = ""
    webhook_max_attempts: int = 3

    # --- resilience -----------------------------------------------------
    circuit_breaker_threshold: int = 8
    circuit_breaker_cooldown: float = 30.0

    # --- feature switches ----------------------------------------------
    expose_raw_proxy: bool = True

    @field_validator("data_dir", "cookie_file", mode="after")
    @classmethod
    def _resolve_path(cls, value: Path) -> Path:
        return value if value.is_absolute() else (BASE_DIR / value).resolve()

    @property
    def cors_origin_list(self) -> list[str]:
        raw = (self.cors_origins or "").strip()
        if not raw or raw == "*":
            return ["*"]
        return [part.strip() for part in raw.split(",") if part.strip()]

    @property
    def fmusic_home(self) -> Path:
        return self.data_dir / "fmusic_home"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "flowmusic.db"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.fmusic_home, self.cache_dir):
            path.mkdir(parents=True, exist_ok=True)

    @property
    def auth_required(self) -> bool:
        return bool(self.api_key.strip())

