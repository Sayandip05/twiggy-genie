"""SSE streaming chat router for the Genie ordering agent."""

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.agent.graph import run_genie_turn
from app.agent.sessions import delete_session, get_or_create_session
from app.core.config import get_settings
from app.core.database import get_db
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import (
    extract_bearer_token,
    get_client_ip,
    get_current_user,
)
from app.modules.auth.models import User
from app.modules.orders import service as orders_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatStreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=1000)
    session_id: str | None = Field(default=None, max_length=64)


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@router.post("/stream")
async def chat_stream(
    payload: ChatStreamRequest,
    request: Request,
    raw_token: str = Depends(extract_bearer_token),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    settings = get_settings()
    auth_service.enforce_rate_limit(
        db,
        scope="chat_stream",
        client_ip=get_client_ip(request),
        limit_per_min=settings.chat_rate_limit_per_min,
    )
    db.commit()

    session = get_or_create_session(current_user.id, payload.session_id)
    favorites = orders_service.get_user_favorites(db, current_user, limit=3)
    favorites_summary = (
        ", ".join(
            f"{d.dish_name} at {d.restaurant_name} ({d.order_count}x)"
            for d in favorites.dishes
        )
        if favorites.dishes
        else None
    )

    async def event_generator() -> AsyncIterator[str]:
        import asyncio

        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def emit(event: str, data: dict[str, Any]) -> None:
            await queue.put((event, data))

        async def worker() -> None:
            try:
                updated_msgs, final_text = await run_genie_turn(
                    user=current_user,
                    bearer_token=raw_token,
                    history=session.messages,
                    user_text=payload.message.strip(),
                    preview_state=session.preview,
                    emit=emit,
                    favorites_summary=favorites_summary,
                )
                session.messages = updated_msgs
                # Emit reply in small chunks for incremental rendering.
                if final_text:
                    chunk_size = 24
                    for start in range(0, len(final_text), chunk_size):
                        await emit("token", {"text": final_text[start : start + chunk_size]})
                await emit(
                    "done",
                    {
                        "session_id": session.session_id,
                        "pending_confirmation_id": session.preview.confirmation_id,
                        "requires_extra_confirmation": session.preview.requires_extra_confirmation,
                    },
                )
            except Exception as exc:
                logger.exception("Genie chat stream failed")
                await emit(
                    "error",
                    {
                        "error": "agent_error",
                        "message": str(exc) or "Genie ran into an error. Please try again.",
                    },
                )
            finally:
                await queue.put(None)

        task = asyncio.create_task(worker())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event, data = item
                yield _format_sse(event, data)
        finally:
            await task

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def reset_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
) -> Response:
    delete_session(current_user.id, session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
