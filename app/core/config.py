from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ALL_SOURCES: tuple[str, ...] = (
    "aniliberty",
    "shikimori",
    "animego",
    "kodik",
    "links",
)


class Settings(BaseSettings):
    """Настройки сервиса. Все переменные окружения имеют префикс ADDICTION_."""

    model_config = SettingsConfigDict(
        env_prefix="ADDICTION_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Addiction v2"
    environment: str = "production"
    debug: bool = False
    grpc_api_key: str = ""
    grpc_bind: str = ""
    grpc_reflection: bool = False
    grpc_tls_cert: str = ""
    grpc_tls_key: str = ""
    grpc_client_ca: str = ""
    grpc_admin: bool = False
    rest_enabled: bool = True
    timing_gateway: str = "http://gateway:8080"
    poster_base_url: str = ""
    poster_grpc_bind: str = "127.0.0.1:50052"
    poster_grpc_target: str = "127.0.0.1:50052"
    preview_concurrency: int = Field(default=12, ge=1, le=16)
    poster_dir: str = "/data/posters"
    log_level: str = "INFO"

    api_key: str = ""
    admin_api_key: str = ""
    cors_origins: str = "*"

    database_url: str = "postgresql+asyncpg://addiction:addiction@localhost:5432/addiction"
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout_s: float = Field(default=5, gt=0, le=60)
    db_statement_timeout_ms: int = Field(default=500, ge=10, le=60_000)
    db_connect_timeout_s: float = Field(default=3.0, gt=0, le=60)

    redis_url: str = "redis://localhost:6379/0"
    redis_ratelimit_url: str = ""
    redis_socket_timeout_ms: int = Field(default=100, ge=10, le=5_000)
    redis_connect_timeout_ms: int = Field(default=100, ge=10, le=5_000)
    redis_breaker_cooldown_s: float = Field(default=5.0, ge=0.5, le=60)
    cache_prefix: str = "addiction:v2"
    cache_max_ttl_s: int = Field(default=60, ge=1, le=3600)

    worker_metrics_port: int = Field(default=9101, ge=0, le=65_535)
    worker_heartbeat_seconds: float = Field(default=15.0, ge=0.5, le=300)
    worker_poll_interval_s: float = Field(default=0.5, ge=0.05, le=10.0)
    sources: str = ",".join(ALL_SOURCES)

    # Ingestion / resilience. HTTP-шаг 2–5 с, операция 15–20 с.
    upstream_http_timeout_s: float = Field(default=4.0, ge=1.0, le=10.0)
    upstream_operation_timeout_s: float = Field(default=20.0, ge=1.0, le=60.0)
    upstream_max_attempts: int = Field(default=3, ge=1, le=10)
    upstream_retry_base_delay_s: float = Field(default=0.5, ge=0.0, le=10.0)
    upstream_retry_max_delay_s: float = Field(default=5.0, ge=0.0, le=30.0)
    upstream_breaker_failures: int = Field(default=5, ge=1, le=100)
    upstream_breaker_cooldown_s: float = Field(default=60.0, ge=1.0, le=600.0)
    upstream_breaker_max_cooldown_s: float = Field(default=120.0, ge=1.0, le=3600.0)
    upstream_user_agent: str = "Addiction0.1"
    aniliberty_base_url: str = "https://aniliberty.top/api/v1"
    jikan_base_url: str = "https://api.jikan.moe"
    shikimori_base_url: str = "https://shikimori.io"
    raw_snapshot_ttl_days: int = Field(default=30, ge=1, le=3650)

    # Scheduler: периодические задачи с jitter.
    scheduler_tick_s: float = Field(default=0.5, ge=0.05, le=10.0)
    scheduler_schedule_interval_s: float = Field(default=600.0, ge=1.0, le=86_400)
    scheduler_updates_interval_s: float = Field(default=720.0, ge=1.0, le=86_400)
    scheduler_season_interval_s: float = Field(default=720.0, ge=1.0, le=86_400)
    scheduler_catalog_interval_s: float = Field(default=3600.0, ge=1.0, le=86_400)
    scheduler_jitter_ratio: float = Field(default=0.15, ge=0.0, le=0.5)
    section_queue_limit: int = Field(default=500, ge=1, le=100_000)
    scheduler_max_queue_depth: int = Field(default=500, ge=1, le=1_000_000)

    proxy: str = ""
    profile_sync_enabled: bool = False
    tmdb_token: str = Field(default="", repr=False)
    studio_translate_url: str = ""
    studio_translate_key: str = Field(default="", repr=False)
    anilib_token: str = Field(default="", repr=False)
    alloha_token: str = Field(default="", repr=False)
    aniboom_allowed_origin: str = ""
    playback_resolver_url: str = ""
    playback_resolver_token: str = Field(default="", repr=False)
    extra_players: bool = False
    kodik_token: str = Field(default="", repr=False)
    kodik_token_file: str = ""
    rate_limit_rps: float = Field(default=120, ge=0)
    rate_limit_burst: int = Field(default=240, ge=1)
    max_inflight: int = Field(default=128, ge=1)
    otlp_endpoint: str = ""
    secret_key: str = Field(default="", repr=False)

    @property
    def cors_origins_list(self) -> list[str]:
        raw = self.cors_origins.strip()
        if not raw or raw == "*":
            return ["*"]
        return [item.strip() for item in raw.split(",") if item.strip()]

    @property
    def sources_list(self) -> list[str]:
        return [item.strip().lower() for item in self.sources.split(",") if item.strip()]

    @property
    def redis_url_or_none(self) -> str | None:
        value = self.redis_url.strip()
        return value or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
