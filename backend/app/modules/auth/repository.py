"""Database queries for users, API tokens, and DB-backed rate limits."""

from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.auth.models import ApiToken, EvalRateLimit, User


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email))


def get_user_by_id(db: Session, user_id: str) -> User | None:
    return db.get(User, user_id)


def create_user(db: Session, user: User) -> User:
    db.add(user)
    db.flush()
    return user


def create_api_token(db: Session, token: ApiToken) -> ApiToken:
    db.add(token)
    db.flush()
    return token


def get_api_token_by_hash(db: Session, token_hash: str) -> ApiToken | None:
    return db.scalar(select(ApiToken).where(ApiToken.token_hash == token_hash))


def revoke_api_token(db: Session, token: ApiToken, revoked_at: datetime) -> None:
    token.revoked_at = revoked_at
    db.flush()


def count_rate_limit_hits(db: Session, client_key: str, since: datetime) -> int:
    count = db.scalar(
        select(func.count(EvalRateLimit.id)).where(
            EvalRateLimit.client_key == client_key,
            EvalRateLimit.created_at >= since,
        )
    )
    return int(count or 0)


def record_rate_limit_hit(db: Session, client_key: str, now: datetime) -> None:
    db.add(EvalRateLimit(client_key=client_key, created_at=now))
    db.flush()


def prune_old_rate_limit_hits(db: Session, older_than: datetime) -> None:
    db.execute(delete(EvalRateLimit).where(EvalRateLimit.created_at < older_than))
