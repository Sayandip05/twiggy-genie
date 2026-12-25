"""HTTP routes for the authenticated user's profile."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.orders import service as orders_service
from app.modules.orders.schemas import RecommendationsResponse, UserFavoritesOut
from app.modules.profile import service
from app.modules.profile.schemas import ProfileResponse, ProfileUpdateRequest

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.get("", response_model=ProfileResponse)
def get_profile(current_user: User = Depends(get_current_user)) -> ProfileResponse:
    return ProfileResponse.model_validate(current_user)


@router.patch("", response_model=ProfileResponse)
def patch_profile(
    payload: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProfileResponse:
    updated = service.update_profile(db, current_user, payload)
    return ProfileResponse.model_validate(updated)


@router.get("/favorites", response_model=UserFavoritesOut)
def get_favorites(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserFavoritesOut:
    return orders_service.get_user_favorites(db, current_user, limit=3)


@router.get("/recommendations", response_model=RecommendationsResponse)
def get_recommendations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RecommendationsResponse:
    return orders_service.get_recommendations(db, current_user, limit=6)
