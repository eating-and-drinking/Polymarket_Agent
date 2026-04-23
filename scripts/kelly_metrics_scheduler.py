#!/usr/bin/env python
"""Periodic Kelly smart + leaderboard snapshot rebuild and profile metric writeback."""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env")

from app.core.config import settings  # noqa: E402
from app.core.database import AsyncSessionLocal  # noqa: E402
from app.core.redis_client import close_redis, ensure_redis  # noqa: E402
from app.kelly.services.leaderboard.metrics import LeaderboardMetricsService  # noqa: E402
from app.kelly.services.leaderboard.rebuild import LeaderboardRebuildService  # noqa: E402
from app.kelly.services.leaderboard.runtime import LeaderboardRuntimeService  # noqa: E402
from app.kelly.services.smart.metrics import SmartMetricsService  # noqa: E402
from app.kelly.services.smart.rebuild import SmartRebuildService  # noqa: E402
from app.kelly.services.smart.runtime import SmartRuntimeService  # noqa: E402


logger = logging.getLogger("kelly_metrics_scheduler")


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


async def run_once() -> dict[str, dict | None]:
    redis_ready = await ensure_redis()
    if not redis_ready:
        raise RuntimeError("Redis is unavailable; scheduled Kelly metrics rebuild requires Redis")

    async with AsyncSessionLocal() as db:
        smart_metrics = SmartMetricsService(db)
        smart_runtime = SmartRuntimeService()
        smart_rebuild_service = SmartRebuildService(smart_metrics, smart_runtime)

        leaderboard_metrics = LeaderboardMetricsService(db)
        leaderboard_runtime = LeaderboardRuntimeService()
        leaderboard_rebuild_service = LeaderboardRebuildService(leaderboard_metrics, leaderboard_runtime)

        smart_result = await smart_rebuild_service.rebuild_and_writeback_profiles(trigger="scheduled")
        leaderboard_result = await leaderboard_rebuild_service.rebuild_and_writeback_profiles(trigger="scheduled")
        return {
            "smart": smart_result,
            "leaderboard": leaderboard_result,
        }


async def main(*, once: bool = False) -> None:
    refresh_seconds = settings.KELLY_SMART_REFRESH_SECONDS
    logger.info("Kelly metrics scheduler started refresh_seconds=%s once=%s", refresh_seconds, once)
    try:
        while True:
            try:
                result = await run_once()
                logger.info("Kelly metrics scheduled rebuild finished: %s", result)
            except Exception:
                logger.exception("Kelly metrics scheduled rebuild failed")

            if once:
                return

            await asyncio.sleep(refresh_seconds)
    finally:
        await close_redis()


if __name__ == "__main__":
    setup_logging()
    run_once_only = "--once" in sys.argv
    try:
        asyncio.run(main(once=run_once_only))
    except KeyboardInterrupt:
        logger.info("Kelly metrics scheduler stopped by user")
