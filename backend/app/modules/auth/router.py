"""HTTP routes for signup, login, logout, current user, and POST /api/eval/token."""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth import service
from app.modules.auth.dependencies import (
    extract_bearer_token,
    get_client_ip,
    get_current_user,
)
from app.modules.auth.models import User
from app.modules.auth.schemas import (
    AuthTokenResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    SignupRequest,
    UserPublic,
)

router = APIRouter(tags=["auth"])


@router.post(
    "/api/auth/signup",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(
    payload: SignupRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AuthTokenResponse:
    user, raw_token, expires_at = service.signup(
        db, payload, client_ip=get_client_ip(request)
    )
    return AuthTokenResponse(
        token=raw_token,
        expires_at=expires_at,
        user=UserPublic.model_validate(user),
    )


@router.post("/api/auth/login", response_model=AuthTokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> AuthTokenResponse:
    user, raw_token, expires_at = service.login(
        db, payload, client_ip=get_client_ip(request)
    )
    return AuthTokenResponse(
        token=raw_token,
        expires_at=expires_at,
        user=UserPublic.model_validate(user),
    )


@router.post("/api/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    raw_token: str = Depends(extract_bearer_token),
    db: Session = Depends(get_db),
) -> Response:
    service.logout(db, raw_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/api/auth/me", response_model=UserPublic)
def me(current_user: User = Depends(get_current_user)) -> UserPublic:
    return UserPublic.model_validate(current_user)


@router.post(
    "/api/eval/token",
    response_model=EvalTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def eval_token(
    payload: EvalTokenRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> EvalTokenResponse:
    raw_token = service.create_eval_token(
        db, payload, client_ip=get_client_ip(request)
    )
    return EvalTokenResponse(token=raw_token)
