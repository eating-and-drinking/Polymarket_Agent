"""Kelly watchlist endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.kelly.api.deps import get_kelly_user_id, get_store
from app.core.database import get_async_db
from app.kelly.schemas.page import (
    WatchlistAlert,
    WatchlistAlertCreateRequest,
    WatchlistAlertUpdateRequest,
    WatchlistCreateRequest,
    WatchlistEntity,
    WatchlistSearchResult,
    WatchlistSummary,
)
from app.kelly.services.polymarket import PolymarketReadService
from app.kelly.services.store import KellyStore

router = APIRouter(prefix="/watchlist", tags=["Kelly-Watchlist"])


@router.get("", response_model=list[WatchlistEntity])
async def get_watchlist(
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> list[WatchlistEntity]:
    return [WatchlistEntity(**item) for item in kelly_store.list_watchlist(user_id)]


@router.get("/summary", response_model=WatchlistSummary)
async def get_watchlist_summary(
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> WatchlistSummary:
    return WatchlistSummary(**kelly_store.get_watchlist_summary(user_id))


@router.get("/search", response_model=list[WatchlistSearchResult])
async def search_watchlist(
    q: str,
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> list[WatchlistSearchResult]:
    service = PolymarketReadService(db)
    return [WatchlistSearchResult(**item) for item in await service.search_watchlist_candidates(q)]


@router.post("", response_model=WatchlistEntity, status_code=status.HTTP_201_CREATED)
async def create_watchlist_entity(
    payload: WatchlistCreateRequest,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> WatchlistEntity:
    return WatchlistEntity(**kelly_store.create_watchlist_entity(user_id, payload.model_dump()))


@router.delete("/{entity_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_watchlist_entity(
    entity_id: str,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> None:
    deleted = kelly_store.delete_watchlist_entity(user_id, entity_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="watchlist 实体不存在")


@router.get("/{entity_id}/alerts", response_model=list[WatchlistAlert])
async def get_watchlist_alerts(
    entity_id: str,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> list[WatchlistAlert]:
    entity = next((item for item in kelly_store.list_watchlist(user_id) if item["entity_id"] == entity_id), None)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="watchlist 实体不存在")
    return [WatchlistAlert(**item) for item in entity["alerts"]]


@router.post("/{entity_id}/alerts", response_model=WatchlistAlert, status_code=status.HTTP_201_CREATED)
async def create_watchlist_alert(
    entity_id: str,
    payload: WatchlistAlertCreateRequest,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> WatchlistAlert:
    alert = kelly_store.create_watchlist_alert(user_id, entity_id, payload.model_dump())
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="watchlist 实体不存在")
    return WatchlistAlert(**alert)


@router.patch("/{entity_id}/alerts/{alert_id}", response_model=WatchlistAlert)
async def update_watchlist_alert(
    entity_id: str,
    alert_id: str,
    payload: WatchlistAlertUpdateRequest,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> WatchlistAlert:
    alert = kelly_store.update_watchlist_alert(user_id, entity_id, alert_id, payload.model_dump(exclude_unset=True))
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="告警不存在")
    return WatchlistAlert(**alert)


@router.delete("/{entity_id}/alerts/{alert_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_watchlist_alert(
    entity_id: str,
    alert_id: str,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> None:
    deleted = kelly_store.delete_watchlist_alert(user_id, entity_id, alert_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="告警不存在")
