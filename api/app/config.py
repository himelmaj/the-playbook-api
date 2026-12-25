from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Playbook API"
    app_env: str = "production"
    api_version: str = "1.0.0"
    api_prefix: str = "/api/v1"
    public_base_url: str = "http://localhost:8000"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://playbook:playbook@localhost:5432/playbook"
    redis_url: str = "redis://localhost:6379/0"
    cache_ttl_seconds: int = Field(default=300, ge=0)
    cache_prefix: str = "playbook:v1"

    rate_limit_enabled: bool = True
    rate_limit_requests: int = Field(default=60, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    trust_proxy_headers: bool = False

    plays_json_path: Path = Path("/app/data/plays.json")
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])


@lru_cache
def get_settings() -> Settings:
    return Settings()
