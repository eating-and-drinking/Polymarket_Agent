"""Executor database primitives."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from executor.core.settings import get_settings


class Base(DeclarativeBase):
    """Executor-local declarative base."""


_database_url_override: str | None = None
_async_engine = None
_session_factory = None


def _database_url() -> str:
    raw_url = _database_url_override or get_settings().EXECUTOR_DB_URL
    if raw_url.startswith("postgresql://"):
        return raw_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return raw_url


def _get_async_engine():
    global _async_engine
    if _async_engine is None:
        _async_engine = create_async_engine(
            _database_url(),
            pool_pre_ping=True,
            echo=False,
        )
    return _async_engine


def _get_session_factory():
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=_get_async_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
            autocommit=False,
        )
    return _session_factory


def AsyncSessionLocal():
    """Return a new async session from the current executor session factory."""

    return _get_session_factory()()


def configure_executor_database(url: str) -> None:
    """Override the executor database URL for the current process."""

    global _database_url_override, _async_engine, _session_factory
    _database_url_override = url
    _async_engine = None
    _session_factory = None


async def dispose_executor_database() -> None:
    """Dispose any initialized executor async engine."""

    global _async_engine, _session_factory
    if _async_engine is not None:
        await _async_engine.dispose()
    _async_engine = None
    _session_factory = None
