"""Database queries for restaurants and dishes."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.catalog.models import Dish, Restaurant


def get_restaurant_by_id(db: Session, restaurant_id: str) -> Restaurant | None:
    return db.get(Restaurant, restaurant_id)


def get_dish_by_id(db: Session, dish_id: str) -> Dish | None:
    return db.get(Dish, dish_id)


def get_dishes_by_ids(db: Session, dish_ids: list[str]) -> list[Dish]:
    if not dish_ids:
        return []
    return list(db.scalars(select(Dish).where(Dish.id.in_(dish_ids))).all())


def list_restaurants(
    db: Session,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    min_rating: float | None = None,
    open_only: bool = True,
) -> list[Restaurant]:
    stmt = select(Restaurant)
    if city:
        stmt = stmt.where(Restaurant.city.ilike(city.strip()))
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if open_only:
        stmt = stmt.where(Restaurant.is_open.is_(True))
    stmt = stmt.order_by(Restaurant.rating.desc(), Restaurant.id.asc())
    return list(db.scalars(stmt).all())


def list_dishes_for_restaurants(db: Session, restaurant_ids: list[str]) -> list[Dish]:
    if not restaurant_ids:
        return []
    stmt = (
        select(Dish)
        .where(Dish.restaurant_id.in_(restaurant_ids))
        .order_by(Dish.restaurant_id.asc(), Dish.rating.desc(), Dish.price.asc())
    )
    return list(db.scalars(stmt).all())


def list_dishes_for_restaurant(db: Session, restaurant_id: str) -> list[Dish]:
    stmt = (
        select(Dish)
        .where(Dish.restaurant_id == restaurant_id)
        .order_by(Dish.rating.desc(), Dish.price.asc(), Dish.id.asc())
    )
    return list(db.scalars(stmt).all())
