"""HTTP routes for previewing, placing, tracking, streaming, listing, and cancelling orders."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import get_db, get_session_factory
from app.core.errors import NotFoundError, UnauthorizedError
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import (
    extract_bearer_token,
    get_client_ip,
    get_current_user,
)
from app.modules.auth.models import User
from app.modules.orders import service
from app.modules.orders.schemas import (
    CancelOrderRequest,
    OrderOut,
    PlaceOrderRequest,
    PreviewOrderResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/orders", tags=["orders"])

TERMINAL_ORDER_STATUSES: frozenset[str] = frozenset({"DELIVERED", "CANCELLED"})
ORDER_STREAM_POLL_SECONDS = 3.0
ORDER_STREAM_KEEPALIVE_SECONDS = 15.0
ORDER_STREAM_MAX_SECONDS = 300.0
_DISCONNECT_CHECK_SLICE_SECONDS = 0.5


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def _poll_order_tick(
    session_factory: sessionmaker[Session],
    raw_token: str,
    order_id: str,
) -> OrderOut:
    """Short-lived DB tick that re-verifies auth and advances/reads order status."""
    with session_factory() as tick_db:
        user = auth_service.authenticate_token(tick_db, raw_token)
        return service.track_order(tick_db, user, order_id=order_id)


@router.post("/preview", response_model=PreviewOrderResponse)
def preview_order(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PreviewOrderResponse:
    return service.preview_order(db, current_user)


@router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def place_order(
    payload: PlaceOrderRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    return service.place_order(
        db,
        current_user,
        confirmation_id=payload.confirmation_id,
        extra_confirmation=payload.extra_confirmation,
    )


@router.get("", response_model=list[OrderOut])
def list_orders(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[OrderOut]:
    return service.list_orders(db, current_user)


@router.get("/{order_id}/events")
async def stream_order_events(
    order_id: str,
    request: Request,
    raw_token: str = Depends(extract_bearer_token),
    session_factory: sessionmaker[Session] = Depends(get_session_factory),
) -> StreamingResponse:
    """Stream live order status transitions over SSE without pinning a DB connection."""
    settings = get_settings()
    with session_factory() as db:
        current_user = auth_service.authenticate_token(db, raw_token)
        auth_service.enforce_rate_limit(
            db,
            scope="order_events",
            client_ip=get_client_ip(request),
            limit_per_min=settings.chat_rate_limit_per_min,
        )
        db.commit()
        initial_order = service.track_order(db, current_user, order_id=order_id)

    async def event_generator() -> AsyncIterator[str]:
        last_status = initial_order.status
        now = time.monotonic()
        last_emit = now
        deadline = now + ORDER_STREAM_MAX_SECONDS

        yield _format_sse("order", initial_order.model_dump(mode="json"))
        if last_status in TERMINAL_ORDER_STATUSES:
            yield _format_sse("end", {"reason": "terminal", "status": last_status})
            return

        while time.monotonic() < deadline:
            # Sleep in short slices so disconnected clients stop polling promptly.
            slept = 0.0
            poll_interval = max(0.05, ORDER_STREAM_POLL_SECONDS)
            while slept < poll_interval:
                if await request.is_disconnected():
                    return
                step = min(_DISCONNECT_CHECK_SLICE_SECONDS, poll_interval - slept)
                await asyncio.sleep(step)
                slept += step

            if await request.is_disconnected():
                return

            try:
                current = await asyncio.to_thread(
                    _poll_order_tick,
                    session_factory,
                    raw_token,
                    order_id,
                )
            except UnauthorizedError:
                yield _format_sse(
                    "error",
                    {"error": "unauthorized", "message": "Session ended."},
                )
                return
            except NotFoundError:
                yield _format_sse(
                    "error",
                    {"error": "not_found", "message": "Order no longer available."},
                )
                return
            except Exception:
                logger.exception("Order event stream tick failed")
                yield _format_sse(
                    "error",
                    {
                        "error": "stream_error",
                        "message": "Live tracking paused. Use Refresh to check status.",
                    },
                )
                return

            now = time.monotonic()
            if current.status != last_status:
                last_status = current.status
                last_emit = now
                yield _format_sse("order", current.model_dump(mode="json"))
                if last_status in TERMINAL_ORDER_STATUSES:
                    yield _format_sse("end", {"reason": "terminal", "status": last_status})
                    return
            elif now - last_emit >= ORDER_STREAM_KEEPALIVE_SECONDS:
                last_emit = now
                yield ": keepalive\n\n"

        yield _format_sse("end", {"reason": "timeout", "status": last_status})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{order_id}", response_model=OrderOut)
def track_order(
    order_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    return service.track_order(db, current_user, order_id=order_id)


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel_order(
    order_id: str,
    payload: CancelOrderRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    reason = payload.reason if payload else None
    return service.cancel_order(db, current_user, order_id=order_id, reason=reason)
