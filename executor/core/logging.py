"""Executor logging setup."""

from __future__ import annotations

import sys

from loguru import logger

from executor.core.settings import get_settings


def setup_logging():
    """Configure the process logger once for the executor service."""

    settings = get_settings()
    logger.remove()
    logger.add(
        sys.stderr,
        level=settings.LOG_LEVEL,
        enqueue=False,
        backtrace=False,
        diagnose=False,
    )
    return logger
