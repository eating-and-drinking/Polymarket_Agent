"""Kelly shared dependencies."""

from typing import Optional

from fastapi import Depends, HTTPException, status

from app.api.endpoints.hyperliquid_auth import HLUser, get_current_hl_user_optional
from app.core.config import settings
from app.kelly.services.store import store


def get_store():
    return store


async def get_kelly_user_id(
    current_user: Optional[HLUser] = Depends(get_current_hl_user_optional),
) -> int:
    if current_user is not None:
        return int(current_user.id)
    if settings.DEBUG or settings.KELLY_AGENT_DEV_BYPASS_AUTH:
        return 0
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
