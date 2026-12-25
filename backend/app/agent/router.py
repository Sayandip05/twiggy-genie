"""SSE streaming chat router and DB-backed read-only session history for Genie."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from app.agent import history_repository
from app.agent.graph import run_genie_turn
from app.agent.llm_router import FRIENDLY_BUSY_MESSAGE, LLMUnavailableError
from app.agent.sessions import (
    active_session_ids,
    archive_session,
    delete_session,
    get_or_create_session,
    get_session,
    mark_session_read_only,
    record_display_turn,
)
from app.core.config import get_settings
from app.core.database import get_db, get_session_factory
from app.core.errors import ConflictError, NotFoundError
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


class ChatSessionSummaryOut(BaseModel):
    session_id: str
    title: str
    order_placed: bool
    read_only: bool
    message_count: int
    created_at: float
    updated_at: float


class DisplayMessageOut(BaseModel):
    role: str
    content: str
    timestamp: float


class ChatSessionDetailOut(BaseModel):
    session_id: str
    title: str
    order_placed: bool
    read_only: bool
    messages: list[DisplayMessageOut]


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@router.get("/sessions", response_model=list[ChatSessionSummaryOut])
def list_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ChatSessionSummaryOut]:
    rows = history_repository.list_history_sessions(
        db,
        user_id=current_user.id,
        exclude_ids=active_session_ids(current_user.id),
    )
    return [
        ChatSessionSummaryOut(
            session_id=rec.id,
            title=rec.title,
            order_placed=rec.order_placed,
            read_only=True,
            message_count=msg_count,
            created_at=rec.created_at.timestamp(),
            updated_at=rec.updated_at.timestamp(),
        )
        for rec, msg_count in rows
    ]


@router.get("/sessions/{session_id}", response_model=ChatSessionDetailOut)
def read_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatSessionDetailOut:
    rec = history_repository.get_session_record(
        db,
        session_id=session_id,
        user_id=current_user.id,
    )
    if rec is None:
        raise NotFoundError("Chat session not found.")
    return ChatSessionDetailOut(
        session_id=rec.id,
        title=rec.title,
        order_placed=rec.order_placed,
        read_only=True,
        messages=[
            DisplayMessageOut(
                role=m.role,
                content=m.content,
                timestamp=m.created_at.timestamp(),
            )
            for m in rec.messages
        ],
    )


@router.post("/sessions/{session_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_chat_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    archive_session(current_user.id, session_id)
    history_repository.mark_db_session_read_only(
        db,
        session_id=session_id,
        user_id=current_user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/stream")
async def chat_stream(
    payload: ChatStreamRequest,
    request: Request,
    raw_token: str = Depends(extract_bearer_token),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
) -> StreamingResponse:
    settings = get_settings()
    auth_service.enforce_rate_limit(
        db,
        scope="chat_stream",
        client_ip=get_client_ip(request),
        limit_per_min=settings.chat_rate_limit_per_min,
    )
    db.commit()

    # Old, completed, or pre-restart sessions are read-only and can never place orders.
    if payload.session_id:
        live = get_session(current_user.id, payload.session_id)
        if live is not None and live.read_only:
            raise ConflictError(
                "This chat session is read-only. Start a new chat to place a new order."
            )
        db_meta = history_repository.get_session_meta(
            db,
            session_id=payload.session_id,
            user_id=current_user.id,
        )
        if db_meta is not None and (db_meta.read_only or live is None):
            if not db_meta.read_only:
                history_repository.mark_db_session_read_only(
                    db,
                    session_id=payload.session_id,
                    user_id=current_user.id,
                )
            raise ConflictError(
                "This chat session is read-only. Start a new chat to place a new order."
            )

    session = get_or_create_session(current_user.id, payload.session_id)

    # Pass lightweight structured facts from the DB (never old chat transcripts).
    order_count, meal_slot, favorites, last_order = orders_service.get_user_context_facts(
        db,
        current_user,
    )
    favorites_summary = (
        ", ".join(
            f"{d.dish_name} at {d.restaurant_name} ({d.order_count}x)"
            for d in favorites.dishes
        )
        if favorites.dishes
        else None
    )
    last_order_summary = None
    if last_order is not None and last_order.can_reorder:
        items_txt = ", ".join(
            f"{it.quantity}× {it.dish_name}" for it in last_order.items
        )
        last_order_summary = (
            f"{items_txt} from {last_order.restaurant_name} "
            f"(₹{last_order.total_inr})"
        )

    async def event_generator() -> AsyncIterator[str]:
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        placed_order = False

        async def emit(event: str, data: dict[str, Any]) -> None:
            nonlocal placed_order
            if event == "tool_end" and data.get("name") == "place_order" and data.get("ok"):
                placed_order = True
            await queue.put((event, data))

        async def worker() -> None:
            try:
                user_text = payload.message.strip()
                updated_msgs, final_text = await run_genie_turn(
                    user=current_user,
                    bearer_token=raw_token,
                    history=session.messages,
                    user_text=user_text,
                    preview_state=session.preview,
                    emit=emit,
                    favorites_summary=favorites_summary,
                    order_count=order_count,
                    last_order_summary=last_order_summary,
                    meal_slot=meal_slot,
                )
                record_display_turn(session, user_text, final_text)
                if placed_order:
                    mark_session_read_only(session, order_placed=True)
                else:
                    session.messages = updated_msgs

                # Persist display-only text in PostgreSQL (zero tool calls or confirmation IDs).
                try:
                    with session_factory() as save_db:
                        history_repository.save_display_turn(
                            save_db,
                            session_id=session.session_id,
                            user_id=current_user.id,
                            title=session.title,
                            user_text=user_text,
                            assistant_text=final_text,
                            read_only=session.read_only,
                            order_placed=session.order_placed,
                        )
                except Exception:
                    logger.exception("Failed to persist display chat turn")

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
                        "read_only": session.read_only,
                    },
                )
            except LLMUnavailableError as exc:
                busy_msg = str(exc) or FRIENDLY_BUSY_MESSAGE
                await emit("token", {"text": busy_msg})
                await emit(
                    "done",
                    {
                        "session_id": session.session_id,
                        "pending_confirmation_id": session.preview.confirmation_id,
                        "requires_extra_confirmation": session.preview.requires_extra_confirmation,
                        "read_only": session.read_only,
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
    db: Session = Depends(get_db),
) -> Response:
    delete_session(current_user.id, session_id)
    history_repository.delete_db_session(
        db,
        session_id=session_id,
        user_id=current_user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
