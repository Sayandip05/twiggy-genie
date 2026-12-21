"""HTTP routes for restaurant search and menu browsing."""

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth import service as auth_service
from app.modules.auth.models import User
from app.modules.catalog import service
from app.modules.catalog.schemas import (
    MenuResponse,
    RestaurantDetail,
    RestaurantSummary,
    SearchFilters,
)

router = APIRouter(prefix="/api/restaurants", tags=["catalog"])


def _optional_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User | None:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return None
    return auth_service.authenticate_token(db, parts[1].strip())


@router.get("", response_model=list[RestaurantSummary | RestaurantDetail])
def search_restaurants(
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    query: str | None = Query(default=None),
    veg_only: bool = Query(default=False),
    jain_only: bool = Query(default=False),
    max_price: int | None = Query(default=None, gt=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, gt=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    exclude_allergens: list[str] = Query(default_factory=list),
    open_only: bool = Query(default=True),
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(_optional_user),
) -> list[RestaurantSummary | RestaurantDetail]:
    filters = SearchFilters(
        city=city,
        cuisine=cuisine,
        query=query,
        veg_only=veg_only,
        jain_only=jain_only,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        min_spice=min_spice,
        max_spice=max_spice,
        exclude_allergens=exclude_allergens,
        open_only=open_only,
        limit=limit,
    )
    return service.search_restaurants(
        db,
        filters,
        user=current_user,
        include_description=True,
        respect_user_profile=current_user is not None,
    )


@router.get("/{restaurant_id}/menu", response_model=MenuResponse)
def get_menu(
    restaurant_id: str,
    safe_only: bool = Query(default=False),
    veg_only: bool = Query(default=False),
    jain_only: bool = Query(default=False),
    max_price: int | None = Query(default=None, gt=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(_optional_user),
) -> MenuResponse:
    return service.get_menu(
        db,
        restaurant_id,
        user=current_user,
        safe_only=safe_only and current_user is not None,
        veg_only=veg_only,
        jain_only=jain_only,
        max_price=max_price,
        min_spice=min_spice,
        max_spice=max_spice,
        include_description=True,
    )
