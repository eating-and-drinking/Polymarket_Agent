"""Executor health endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from executor.core.settings import get_settings

router = APIRouter(tags=["Executor-Health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ok",
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
    }


@router.get("/readyz")
async def readyz() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ready",
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
    }
