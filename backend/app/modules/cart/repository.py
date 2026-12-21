"""Database queries for user-scoped carts and cart items."""

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.cart.models import Cart, CartItem


def get_cart_by_user(db: Session, user_id: str) -> Cart | None:
    return db.scalar(select(Cart).where(Cart.user_id == user_id))


def create_cart(db: Session, user_id: str) -> Cart:
    cart = Cart(user_id=user_id, restaurant_id=None, version=1)
    db.add(cart)
    db.flush()
    return cart


def list_cart_items(db: Session, cart_id: str) -> list[CartItem]:
    stmt = (
        select(CartItem)
        .where(CartItem.cart_id == cart_id)
        .order_by(CartItem.dish_id.asc())
    )
    return list(db.scalars(stmt).all())


def get_cart_item(db: Session, cart_id: str, dish_id: str) -> CartItem | None:
    return db.scalar(
        select(CartItem).where(CartItem.cart_id == cart_id, CartItem.dish_id == dish_id)
    )


def add_cart_item(db: Session, cart_id: str, dish_id: str, quantity: int) -> CartItem:
    item = CartItem(cart_id=cart_id, dish_id=dish_id, quantity=quantity)
    db.add(item)
    db.flush()
    return item


def delete_cart_item(db: Session, item: CartItem) -> None:
    db.delete(item)
    db.flush()


def clear_cart_items(db: Session, cart_id: str) -> None:
    db.execute(delete(CartItem).where(CartItem.cart_id == cart_id))
    db.flush()
