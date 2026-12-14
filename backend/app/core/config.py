from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    """The repo's data/ folder. With an editable install it sits next to the source; with a normal install (Docker, Render, the
    refresh workflow) the source lives in site-packages, so look from the working directory instead (the API and CLI run from backend/)."""
    here = Path(__file__).resolve().parents[3] / "data"
    if (here / "raw").is_dir():
        return here
    cwd = Path.cwd().resolve()
    for base in (cwd, *cwd.parents):
        if (base / "data").is_dir() and ((base / "data" / "raw").is_dir() or (base / "backend").is_dir()):
            return base / "data"
    return here


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="QSMF_", extra="ignore")

    database_url: str = "postgresql+psycopg://qsmf:qsmf@localhost:5433/qsmf"
    cors_origins: list[str] = ["http://localhost:3000"]
    # Optional pattern for allowed origins, e.g. ^https://[a-z0-9-]+\.vercel\.app$ so a Vercel deployment (and its previews) need no CORS setup.
    # Safe because sign-in uses a bearer token the page itself holds, not a cookie, so another origin cannot borrow a visitor's session.
    cors_origin_regex: str | None = None
    log_level: str = "INFO"
    environment: str = "development"
    # New backtests load the whole NAV universe (about 1 GB). Switch off on small hosts; stored results are still served.
    enable_backtests: bool = True
    max_backtests: int = 1  # how many may run at once (each needs about 1 GB)
    # Abuse limits (app/core/limits.py). Per-client rate limits, and how many memory-hungry calculations may run at once.
    rate_limits: bool = True
    max_heavy_requests: int = 4
    # Number of trusted proxies in front of the API that append to X-Forwarded-For (Render: 1). 0 = use the socket peer address.
    proxy_hops: int = 0
    # Self-ping (app/core/keepalive.py), secondary to an external uptime monitor. The URL defaults to Render's RENDER_EXTERNAL_URL.
    keep_alive: bool = True
    keep_alive_interval_s: int = 300
    server_url: str | None = None
    admin_token: str | None = None  # enables /api/v1/admin/* for the scheduler; unset = endpoints return 404
    anthropic_api_key: str | None = None  # optional: enables the assistant's validated model interpretation
    # bronze/silver/gold and reference files live here (set QSMF_DATA_DIR in containers)
    data_dir: Path = Field(default_factory=_default_data_dir)

    @model_validator(mode="after")
    def _normalise_database_url(self) -> "Settings":
        # Render (and Heroku-style hosts) hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the psycopg 3 driver named.
        for prefix in ("postgres://", "postgresql://"):
            if self.database_url.startswith(prefix):
                self.database_url = "postgresql+psycopg://" + self.database_url[len(prefix):]
        return self

    @model_validator(mode="after")
    def _production_safety(self) -> "Settings":
        if self.environment == "production":
            if "qsmf:qsmf@" in self.database_url:
                raise ValueError("QSMF_DATABASE_URL still uses the development password; set real credentials from a secret manager")
            if any("localhost" in o for o in self.cors_origins):
                raise ValueError("QSMF_CORS_ORIGINS must list the real frontend origin in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
