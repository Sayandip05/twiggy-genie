"""FastAPI dependencies for bearer-token authentication and client IP extraction."""

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import UnauthorizedError
from app.modules.auth import service
from app.modules.auth.models import User


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def extract_bearer_token(authorization: str | None = Header(default=None)) -> str:
    if not authorization:
        raise UnauthorizedError("Authorization header with Bearer token is required.")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise UnauthorizedError("Authorization header must use 'Bearer <token>'.")
    return parts[1].strip()


def get_current_user(
    raw_token: str = Depends(extract_bearer_token),
    db: Session = Depends(get_db),
) -> User:
    return service.authenticate_token(db, raw_token)
