"""Executor service settings."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


EXECUTOR_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    """Executor service configuration."""

    model_config = SettingsConfigDict(
        env_file=EXECUTOR_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "executor"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"

    EXECUTOR_HOST: str = os.getenv("EXECUTOR_HOST", "0.0.0.0")
    EXECUTOR_PORT: int = int(os.getenv("EXECUTOR_PORT", "8010"))

    EXECUTOR_INTERNAL_API_KEY: str = os.getenv(
        "EXECUTOR_INTERNAL_API_KEY",
        "",
    )
    KELLY_BASE_URL: str = os.getenv("KELLY_BASE_URL", "http://localhost:8000")
    KELLY_CALLBACK_API_KEY: str = os.getenv(
        "KELLY_CALLBACK_API_KEY",
        "",
    )

    EXECUTOR_DB_URL: str = os.getenv(
        "EXECUTOR_DB_URL",
        "postgresql://postgres:postgres@localhost:5432/binance_trading",
    )
    EXECUTOR_REDIS_URL: str = os.getenv("EXECUTOR_REDIS_URL", "redis://localhost:6379/0")
    EXECUTOR_CALLBACK_WORKER_ENABLED: bool = os.getenv("EXECUTOR_CALLBACK_WORKER_ENABLED", "true").lower() == "true"
    EXECUTOR_CALLBACK_POLL_INTERVAL_SECONDS: float = float(os.getenv("EXECUTOR_CALLBACK_POLL_INTERVAL_SECONDS", "1"))
    EXECUTOR_CALLBACK_BATCH_SIZE: int = int(os.getenv("EXECUTOR_CALLBACK_BATCH_SIZE", "20"))
    EXECUTOR_CALLBACK_MAX_ATTEMPTS: int = int(os.getenv("EXECUTOR_CALLBACK_MAX_ATTEMPTS", "3"))


@lru_cache
def get_settings() -> Settings:
    """Return cached executor settings."""

    return Settings()
