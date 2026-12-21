"""Database queries for user-scoped order confirmations, orders, items, and events."""

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.modules.orders.models import Order, OrderConfirmation, OrderEvent, OrderItem


def create_confirmation(db: Session, confirmation: OrderConfirmation) -> OrderConfirmation:
    db.add(confirmation)
    db.flush()
    return confirmation


def get_confirmation_for_user(
    db: Session,
    *,
    confirmation_id: str,
    user_id: str,
) -> OrderConfirmation | None:
    return db.scalar(
        select(OrderConfirmation).where(
            OrderConfirmation.id == confirmation_id,
            OrderConfirmation.user_id == user_id,
        )
    )


def invalidate_pending_confirmations(
    db: Session,
    *,
    user_id: str,
    cart_id: str,
    invalidated_at: datetime,
) -> None:
    db.execute(
        update(OrderConfirmation)
        .where(
            OrderConfirmation.user_id == user_id,
            OrderConfirmation.cart_id == cart_id,
            OrderConfirmation.used_at.is_(None),
            OrderConfirmation.invalidated_at.is_(None),
        )
        .values(invalidated_at=invalidated_at)
    )
    db.flush()


def create_order_with_items_and_event(
    db: Session,
    *,
    order: Order,
    items: list[OrderItem],
    initial_event: OrderEvent,
) -> Order:
    db.add(order)
    db.flush()
    for item in items:
        item.order_id = order.id
        db.add(item)
    initial_event.order_id = order.id
    db.add(initial_event)
    db.flush()
    return order


def get_order_for_user(db: Session, *, order_id: str, user_id: str) -> Order | None:
    stmt = (
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.events))
        .where(Order.id == order_id, Order.user_id == user_id)
    )
    return db.scalar(stmt)


def list_orders_for_user(db: Session, *, user_id: str) -> list[Order]:
    stmt = (
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.events))
        .where(Order.user_id == user_id)
        .order_by(Order.created_at.desc())
    )
    return list(db.scalars(stmt).all())


def add_order_event(db: Session, event: OrderEvent) -> OrderEvent:
    db.add(event)
    db.flush()
    return event
