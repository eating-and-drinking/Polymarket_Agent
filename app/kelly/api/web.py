"""Kelly Agent web UI and SSE streaming endpoint."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated, AsyncGenerator

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_db
from app.kelly.api.deps import get_kelly_user_id, get_store
from app.kelly.services.agent.agent import KellyAgentService
from app.kelly.services.store import KellyStore

router = APIRouter(tags=["Kelly-Web"])

_WEB_DIR = Path(__file__).resolve().parents[2] / "web"


@router.get("/web", response_class=HTMLResponse, include_in_schema=False)
async def serve_web_ui() -> HTMLResponse:
    html = (_WEB_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)


class StreamMessageRequest(BaseModel):
    content: str


async def _stream_reply(
    service: KellyAgentService,
    user_id: int,
    session_id: str,
    content: str,
) -> AsyncGenerator[str, None]:
    """Run generate_reply and stream the result as SSE."""

    yield "data: {}\n\n"

    try:
        reply = await service.generate_reply(user_id, session_id, content)
    except Exception as exc:
        payload = json.dumps({"error": str(exc)}, ensure_ascii=False)
        yield f"data: {payload}\n\n"
        return

    reply = reply or ""

    words = reply.split(" ")
    chunk_size = 4
    for i in range(0, len(words), chunk_size):
        chunk = " ".join(words[i : i + chunk_size])
        if i + chunk_size < len(words):
            chunk += " "
        payload = json.dumps({"chunk": chunk}, ensure_ascii=False)
        yield f"data: {payload}\n\n"
        await asyncio.sleep(0.02)

    payload = json.dumps({"done": True, "content": reply}, ensure_ascii=False)
    yield f"data: {payload}\n\n"
    yield "data: [DONE]\n\n"


@router.post("/agent/sessions/{session_id}/stream")
async def stream_agent_message(
    session_id: str,
    payload: StreamMessageRequest,
    user_id: Annotated[int, Depends(get_kelly_user_id)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
    kelly_store: Annotated[KellyStore, Depends(get_store)],
) -> StreamingResponse:
    content = payload.content.strip()

    # append user + placeholder assistant message to store
    created = kelly_store.append_message(user_id, session_id, content)
    if created is None:
        from fastapi import HTTPException, status
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="kelly_agent_session_not_found")

    assistant_msg = next((m for m in created if m.get("role") == "assistant"), None)

    service = KellyAgentService(db, kelly_store)

    async def _generate() -> AsyncGenerator[str, None]:
        full_reply = ""
        async for chunk_data in _stream_reply(service, user_id, session_id, content):
            yield chunk_data
            # accumulate final content
            if chunk_data.startswith("data: ") and not chunk_data.startswith("data: [DONE]"):
                raw = chunk_data[6:].strip()
                if raw and raw != "{}":
                    try:
                        evt = json.loads(raw)
                        if evt.get("done") and evt.get("content"):
                            full_reply = evt["content"]
                    except Exception:
                        pass

        # persist final reply
        if assistant_msg and full_reply:
            kelly_store.update_message(session_id, assistant_msg["message_id"], content=full_reply)

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
