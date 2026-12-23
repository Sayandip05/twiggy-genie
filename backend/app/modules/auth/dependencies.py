"""FastAPI dependencies for bearer-token authentication and client IP extraction."""

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import UnauthorizedError
from app.modules.auth import service
from app.modules.auth.models import User

bearer_scheme = HTTPBearer(auto_error=False)


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def extract_bearer_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise UnauthorizedError("Authorization header with Bearer token is required.")
    return credentials.credentials.strip()


def get_current_user(
    raw_token: str = Depends(extract_bearer_token),
    db: Session = Depends(get_db),
) -> User:
    return service.authenticate_token(db, raw_token)
