"""Schemas for Kelly agent chat APIs."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class KellyAgentSessionResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str
    title: str
    status: str
    created_at: str
    updated_at: str
    message_count: int


class KellyAgentMessageResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message_id: str
    role: str
    content: str
    created_at: str


class KellyAgentSessionDetailResponse(KellyAgentSessionResponse):
    messages: list[KellyAgentMessageResponse] = Field(default_factory=list)


class KellyAgentSessionCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=120)


class KellyAgentMessageCreateRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=12000)


class KellyAgentMessageCreateResponse(BaseModel):
    session: KellyAgentSessionResponse
    messages: list[KellyAgentMessageResponse]


class KellyAgentRecommendedPromptResponse(BaseModel):
    id: str
    title: str
    prompt: str
    category: str
