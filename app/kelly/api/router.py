"""Kelly aggregated API router."""

from fastapi import APIRouter

from app.kelly.api import (
    admin,
    agent,
    bindings,
    execution,
    home,
    leaderboard,
    notifications,
    portfolio,
    revisions,
    runtime,
    strategies,
    tasks,
    trades,
    wallet,
    watchlist,
    web,
)

router = APIRouter()

router.include_router(home.router)
router.include_router(leaderboard.router)
router.include_router(watchlist.router)
router.include_router(notifications.router)
router.include_router(wallet.router)
router.include_router(execution.router)
router.include_router(agent.router)
router.include_router(tasks.router)
router.include_router(trades.router)
router.include_router(strategies.router)
router.include_router(portfolio.router)
router.include_router(revisions.router)
router.include_router(bindings.router)
router.include_router(runtime.router)
router.include_router(admin.router)
router.include_router(web.router)
