"""Kelly agent chat APIs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_db
from app.kelly.api.deps import get_kelly_user_id, get_store
from app.kelly.schemas.agent import (
    KellyAgentMessageCreateRequest,
    KellyAgentMessageCreateResponse,
    KellyAgentMessageResponse,
    KellyAgentRecommendedPromptResponse,
    KellyAgentSessionCreateRequest,
    KellyAgentSessionDetailResponse,
    KellyAgentSessionResponse,
)
from app.kelly.services.agent.agent import KellyAgentService
from app.kelly.services.store import KellyStore

router = APIRouter(prefix="/agent", tags=["Kelly-Agent"])


@router.get("/prompts", response_model=list[KellyAgentRecommendedPromptResponse])
async def get_agent_prompts(
    db: Annotated[AsyncSession, Depends(get_async_db)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> list[KellyAgentRecommendedPromptResponse]:
    service = KellyAgentService(db, kelly_store)
    rows = await service.list_recommended_prompts()
    return [KellyAgentRecommendedPromptResponse(**item) for item in rows]


@router.get("/sessions", response_model=list[KellyAgentSessionResponse])
async def list_agent_sessions(
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> list[KellyAgentSessionResponse]:
    return [KellyAgentSessionResponse(**item) for item in kelly_store.list_sessions(user_id)]


@router.post("/sessions", response_model=KellyAgentSessionResponse, status_code=status.HTTP_201_CREATED)
async def create_agent_session(
    payload: KellyAgentSessionCreateRequest,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> KellyAgentSessionResponse:
    session = kelly_store.create_session(user_id, payload.title)
    return KellyAgentSessionResponse(**session)


@router.get("/sessions/{session_id}", response_model=KellyAgentSessionDetailResponse)
async def get_agent_session(
    session_id: str,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> KellyAgentSessionDetailResponse:
    session = kelly_store.get_session(user_id, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="kelly_agent_session_not_found")
    messages = [KellyAgentMessageResponse(**item) for item in kelly_store.list_messages(session_id)]
    return KellyAgentSessionDetailResponse(**session, messages=messages)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_session(
    session_id: str,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> None:
    deleted = kelly_store.delete_session(user_id, session_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="kelly_agent_session_not_found")


@router.post("/sessions/{session_id}/messages", response_model=KellyAgentMessageCreateResponse)
async def create_agent_message(
    session_id: str,
    payload: KellyAgentMessageCreateRequest,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> KellyAgentMessageCreateResponse:
    created_messages = kelly_store.append_message(user_id, session_id, payload.content.strip())
    if created_messages is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="kelly_agent_session_not_found")

    assistant_message = next((item for item in created_messages if item.get("role") == "assistant"), None)
    if assistant_message is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="kelly_agent_message_create_failed")

    service = KellyAgentService(db, kelly_store)
    reply = await service.generate_reply(user_id, session_id, payload.content)
    updated_message = kelly_store.update_message(session_id, assistant_message["message_id"], content=reply)
    if updated_message is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="kelly_agent_message_update_failed")

    session = kelly_store.get_session(user_id, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="kelly_agent_session_not_found")

    return KellyAgentMessageCreateResponse(
        session=KellyAgentSessionResponse(**session),
        messages=[KellyAgentMessageResponse(**created_messages[0]), KellyAgentMessageResponse(**updated_message)],
    )
