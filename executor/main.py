"""Executor service entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from executor.api.internal import router as internal_router
from executor.api.health import router as health_router
from executor.core.logging import setup_logging
from executor.core.settings import get_settings
from executor.services.callback_worker import get_executor_callback_worker_service
from executor.services.reconcile_worker import get_executor_reconcile_worker_service


@asynccontextmanager
async def lifespan(app: FastAPI):
    del app
    setup_logging()
    callback_worker = get_executor_callback_worker_service()
    reconcile_worker = get_executor_reconcile_worker_service()
    await callback_worker.start()
    await reconcile_worker.start()
    try:
        yield
    finally:
        await callback_worker.stop()
        await reconcile_worker.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        lifespan=lifespan,
    )
    app.include_router(health_router)
    app.include_router(internal_router)
    return app


app = create_app()
