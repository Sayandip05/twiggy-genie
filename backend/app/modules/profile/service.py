"""Profile business rules (delegates persistence to auth.service)."""

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.auth import service as auth_service
from app.modules.auth.models import User
from app.modules.profile.schemas import ProfileUpdateRequest
from app.modules.safety.service import normalize_allergens


def update_profile(db: Session, user: User, payload: ProfileUpdateRequest) -> User:
    raw_updates = payload.model_dump(exclude_unset=True)
    if not raw_updates:
        return user

    if "full_name" in raw_updates and raw_updates["full_name"] is not None:
        raw_updates["full_name"] = raw_updates["full_name"].strip()
    if "address" in raw_updates and raw_updates["address"] is not None:
        raw_updates["address"] = raw_updates["address"].strip()

    if "allergens" in raw_updates:
        normalized = normalize_allergens(raw_updates["allergens"])
        if normalized is None:
            raise AppError(
                "Allergens must be a list of non-empty strings.",
                error_code="invalid_data",
            )
        raw_updates["allergens"] = normalized

    return auth_service.update_user_profile(db, user, raw_updates)
