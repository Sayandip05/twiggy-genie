"""Auth, opaque bearer tokens, eval-user creation, and DB-backed rate limiting."""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import (
    AppError,
    ConflictError,
    RateLimitError,
    UnauthorizedError,
)
from app.core.security import (
    generate_api_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.modules.auth import repository
from app.modules.auth.models import ApiToken, User
from app.modules.auth.schemas import EvalTokenRequest, LoginRequest, SignupRequest
from app.modules.safety.service import normalize_allergens, normalize_diet

# Approximate city centers computed from data/restaurants.json for default ETA calculations.
CITY_DEFAULT_COORDS: dict[str, tuple[float, float]] = {
    "bengaluru": (12.96801, 77.58710),
    "chennai": (13.06893, 80.27467),
    "delhi": (28.62248, 77.21457),
    "hyderabad": (17.38923, 78.48036),
    "mumbai": (19.05897, 72.87822),
    "pune": (18.51159, 73.87447),
}

# Used on failed login lookups so Argon2 work runs regardless of whether the email exists.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime) -> datetime:
    """SQLite drops tzinfo on read; restore UTC so comparisons stay consistent."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def default_coords_for_city(city: str) -> tuple[float | None, float | None]:
    return CITY_DEFAULT_COORDS.get(city.strip().lower(), (None, None))


def _require_valid_allergens(allergens: list[str]) -> list[str]:
    normalized = normalize_allergens(allergens)
    if normalized is None:
        raise AppError("Allergens must be a list of non-empty strings.", error_code="invalid_data")
    return normalized


def enforce_rate_limit(
    db: Session,
    *,
    scope: str,
    client_ip: str,
    limit_per_min: int,
    window_seconds: int = 60,
) -> None:
    """Sliding-window DB-backed rate limit keyed by scope + hashed client IP."""
    now = _utcnow()
    since = now - timedelta(seconds=window_seconds)
    client_key = f"{scope}:{hash_token(client_ip)[:48]}"

    # Opportunistically clean old entries so the table stays small.
    repository.prune_old_rate_limit_hits(db, now - timedelta(minutes=5))

    hits = repository.count_rate_limit_hits(db, client_key, since)
    if hits >= limit_per_min:
        db.commit()
        raise RateLimitError(
            f"Too many requests for {scope}. Please retry shortly.",
        )
    repository.record_rate_limit_hit(db, client_key, now)
    db.flush()


def _issue_token(db: Session, user_id: str, ttl_hours: int) -> tuple[str, datetime]:
    raw_token = generate_api_token()
    expires_at = _utcnow() + timedelta(hours=ttl_hours)
    repository.create_api_token(
        db,
        ApiToken(
            user_id=user_id,
            token_hash=hash_token(raw_token),
            expires_at=expires_at,
        ),
    )
    return raw_token, expires_at


def signup(db: Session, payload: SignupRequest, *, client_ip: str) -> tuple[User, str, datetime]:
    settings = get_settings()
    enforce_rate_limit(
        db,
        scope="auth_signup",
        client_ip=client_ip,
        limit_per_min=settings.auth_signup_rate_limit_per_min,
    )

    existing = repository.get_user_by_email(db, payload.email)
    if existing is not None:
        raise ConflictError("An account with this email already exists.")

    allergens = _require_valid_allergens(payload.allergens)
    lat, lng = payload.lat, payload.lng
    if lat is None or lng is None:
        lat, lng = default_coords_for_city(payload.city)

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        is_eval_user=False,
        full_name=payload.full_name.strip() if payload.full_name else None,
        address=payload.address.strip() if payload.address else None,
        city=payload.city,
        lat=lat,
        lng=lng,
        diet=payload.diet,
        allergens=allergens,
        default_budget=payload.default_budget,
    )
    repository.create_user(db, user)
    raw_token, expires_at = _issue_token(db, user.id, settings.token_ttl_hours)
    db.commit()
    db.refresh(user)
    return user, raw_token, expires_at


def login(db: Session, payload: LoginRequest, *, client_ip: str) -> tuple[User, str, datetime]:
    settings = get_settings()
    enforce_rate_limit(
        db,
        scope="auth_login",
        client_ip=client_ip,
        limit_per_min=settings.auth_login_rate_limit_per_min,
    )

    user = repository.get_user_by_email(db, payload.email)
    if user is None:
        verify_password(payload.password, _DUMMY_PASSWORD_HASH)
        db.commit()
        raise UnauthorizedError("Invalid email or password.")

    if user.is_eval_user or not verify_password(payload.password, user.password_hash):
        db.commit()
        raise UnauthorizedError("Invalid email or password.")

    raw_token, expires_at = _issue_token(db, user.id, settings.token_ttl_hours)
    db.commit()
    return user, raw_token, expires_at


def logout(db: Session, raw_token: str) -> None:
    record = repository.get_api_token_by_hash(db, hash_token(raw_token))
    if record is not None and record.revoked_at is None:
        repository.revoke_api_token(db, record, _utcnow())
        db.commit()


def create_eval_token(db: Session, payload: EvalTokenRequest, *, client_ip: str) -> str:
    """Always creates a brand-new isolated eval user and returns a fresh bearer token."""
    settings = get_settings()
    enforce_rate_limit(
        db,
        scope="eval_token",
        client_ip=client_ip,
        limit_per_min=settings.eval_token_rate_limit_per_min,
    )

    diet = normalize_diet(payload.diet)
    if diet is None:
        raise AppError("Invalid diet value.", error_code="invalid_diet")
    allergens = _require_valid_allergens(payload.allergens)
    lat, lng = default_coords_for_city(payload.city)

    # Synthetic email guarantees uniqueness and never returns an existing user.
    synthetic_email = f"eval-{uuid.uuid4()}@twiggy.local"
    user = User(
        email=synthetic_email,
        password_hash=hash_password(secrets.token_urlsafe(32)),
        is_eval_user=True,
        full_name="Eval User",
        address=f"Central {payload.city}",
        city=payload.city,
        lat=lat,
        lng=lng,
        diet=diet,
        allergens=allergens,
        default_budget=payload.budget,
    )
    repository.create_user(db, user)
    raw_token, _expires_at = _issue_token(db, user.id, settings.eval_token_ttl_hours)
    db.commit()
    return raw_token


def authenticate_token(db: Session, raw_token: str) -> User:
    """Verify a raw opaque bearer token and return the owning User."""
    if not raw_token or len(raw_token) < 16:
        raise UnauthorizedError("Missing or invalid bearer token.")

    record = repository.get_api_token_by_hash(db, hash_token(raw_token))
    if record is None or record.revoked_at is not None:
        raise UnauthorizedError("Invalid or revoked bearer token.")
    if _as_utc(record.expires_at) <= _utcnow():
        raise UnauthorizedError("Bearer token has expired.")

    user = repository.get_user_by_id(db, record.user_id)
    if user is None:
        raise UnauthorizedError("Token user no longer exists.")
    return user


def get_user_by_id(db: Session, user_id: str) -> User | None:
    return repository.get_user_by_id(db, user_id)


def update_user_profile(db: Session, user: User, updates: dict[str, Any]) -> User:
    """Persist validated profile updates for the authenticated user."""
    if "city" in updates and ("lat" not in updates or "lng" not in updates):
        lat, lng = default_coords_for_city(updates["city"])
        updates.setdefault("lat", lat)
        updates.setdefault("lng", lng)

    for key, value in updates.items():
        setattr(user, key, value)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user
