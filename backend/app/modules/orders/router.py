"""HTTP routes for previewing, placing, tracking, listing, and cancelling orders."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.orders import service
from app.modules.orders.schemas import (
    CancelOrderRequest,
    OrderOut,
    PlaceOrderRequest,
    PreviewOrderResponse,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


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
