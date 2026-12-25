from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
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
    log_format: str = "json"

    database_url: str = "postgresql+asyncpg://playbook:playbook@localhost:5432/playbook"
    redis_url: str = "redis://localhost:6379/0"
    cache_ttl_seconds: int = Field(default=300, ge=0)
    cache_prefix: str = "playbook:v1"

    rate_limit_enabled: bool = True
    rate_limit_requests: int = Field(default=60, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    trust_proxy_headers: bool = False
    trusted_proxies: list[str] = Field(
        default_factory=lambda: [
            "127.0.0.1/32",
            "::1/128",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
        ]
    )
    seed_on_startup: bool = True

    plays_json_path: Path = Path("/app/data/plays.json")
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])
    allowed_hosts: list[str] = Field(default_factory=lambda: ["*"])

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        if isinstance(value, str):
            trimmed = value.strip()
            if trimmed.startswith("postgres://"):
                return "postgresql+asyncpg://" + trimmed[len("postgres://") :]
            if trimmed.startswith("postgresql://"):
                return "postgresql+asyncpg://" + trimmed[len("postgresql://") :]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
