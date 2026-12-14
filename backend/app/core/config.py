"""Environment-based application settings (12-factor). Model routing lives in config/models.yaml."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(BACKEND_DIR / ".env", BACKEND_DIR.parent / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = Field(default="development", description="development | production | test")
    log_level: str = "INFO"

    # Database
    database_url: str = "postgresql+asyncpg://lectureforge:lectureforge@localhost:5433/lectureforge"
    db_pool_size: int = 10

    # Security
    secret_key: str = Field(default="dev-insecure-change-me-please-0123456789", min_length=16)
    access_token_expire_minutes: int = 60 * 12
    cookie_name: str = "lf_session"
    cookie_secure: bool = False
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]
    rate_limit_default: str = "300/minute"
    rate_limit_auth: str = "10/minute"
    rate_limit_generate: str = "20/minute"

    # Storage & uploads
    storage_dir: Path = BACKEND_DIR / "data"
    max_upload_mb: int = 60

    # AI
    gemini_api_key: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    models_config_path: Path = BACKEND_DIR / "config" / "models.yaml"

    # Jobs
    embedded_worker: bool = True  # run the background worker inside the API process (dev convenience)
    worker_concurrency: int = 2
    gpu_exclusive_jobs: bool = True  # never run two GPU-heavy jobs (ingestion / generation) at once
    job_poll_interval_s: float = 1.0

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip().startswith("["):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.is_production and s.secret_key.startswith("dev-insecure"):
        raise RuntimeError("SECRET_KEY must be set in production")
    s.storage_dir.mkdir(parents=True, exist_ok=True)
    return s
