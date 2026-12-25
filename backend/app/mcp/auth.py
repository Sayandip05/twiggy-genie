"""Bearer-token ASGI authentication middleware for the remote /mcp endpoint.

Verifies every HTTP request to /mcp (initialize, tools/list, tools/call, etc.)
against api_tokens in the database and binds the verified user_id to a per-request
ContextVar so no MCP tool ever accepts user_id as input.
"""

import json
from contextvars import ContextVar

from sqlalchemy.orm import Session, sessionmaker
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.database import get_session_factory
from app.core.errors import UnauthorizedError
from app.modules.auth import service as auth_service
from app.modules.auth.models import User

_current_user_id: ContextVar[str | None] = ContextVar("mcp_current_user_id", default=None)
_current_user: ContextVar[User | None] = ContextVar("mcp_current_user", default=None)


def get_authenticated_user_id() -> str:
    """Return the verified user_id for the active MCP request."""
    user_id = _current_user_id.get()
    if not user_id:
        raise UnauthorizedError("Missing verified user context for MCP request.")
    return user_id


def get_authenticated_user() -> User | None:
    """Return the detached verified User snapshot for the active MCP request, if set."""
    return _current_user.get()


def _snapshot_user(user: User) -> User:
    """Copy scalar columns into a transient User so closing the auth DB session is safe."""
    return User(
        id=user.id,
        email=user.email,
        password_hash="",
        is_eval_user=user.is_eval_user,
        full_name=user.full_name,
        address=user.address,
        city=user.city,
        lat=user.lat,
        lng=user.lng,
        diet=user.diet,
        allergens=list(user.allergens or []),
        default_budget=user.default_budget,
    )


def _extract_bearer(headers: list[tuple[bytes, bytes]]) -> str | None:
    for key, value in headers:
        if key.lower() == b"authorization":
            decoded = value.decode("latin-1").strip()
            parts = decoded.split(" ", 1)
            if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
                return parts[1].strip()
    return None


async def _send_unauthorized(send: Send, message: str) -> None:
    body = json.dumps({"error": "unauthorized", "message": message}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"www-authenticate", b"Bearer"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class MCPBearerAuthMiddleware:
    """ASGI middleware enforcing per-user Bearer token authentication on /mcp."""

    def __init__(
        self,
        app: ASGIApp,
        session_factory_getter=get_session_factory,
    ) -> None:
        self.app = app
        self._session_factory_getter = session_factory_getter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Allow CORS preflight requests through untouched.
        if scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return

        raw_token = _extract_bearer(scope.get("headers", []))
        if not raw_token:
            await _send_unauthorized(send, "Authorization: Bearer <token> header is required.")
            return

        session_factory: sessionmaker[Session] = self._session_factory_getter()
        with session_factory() as db:
            try:
                user = auth_service.authenticate_token(db, raw_token)
            except UnauthorizedError as exc:
                await _send_unauthorized(send, exc.message)
                return
            user_id = user.id
            user_snapshot = _snapshot_user(user)

        # Rewrite exact "/mcp" to "/" when mounted at "/mcp" so Starlette never emits a 307.
        tok_id = _current_user_id.set(user_id)
        tok_user = _current_user.set(user_snapshot)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_user.reset(tok_user)
            _current_user_id.reset(tok_id)
