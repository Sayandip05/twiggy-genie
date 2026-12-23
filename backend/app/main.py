"""FastAPI application entrypoint for Twiggy Genie (REST API + remote /mcp server)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.agent.router import router as chat_router
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import configure_logging
from app.mcp.server import build_mcp_asgi_app, mcp_server
from app.modules.auth.router import router as auth_router
from app.modules.cart.router import router as cart_router
from app.modules.catalog.router import router as catalog_router
from app.modules.orders.router import router as orders_router
from app.modules.profile.router import router as profile_router
from app.modules.voice.router import router as voice_router


class _McpTrailingSlashMiddleware:
    """Rewrite exact /mcp -> /mcp/ so Starlette never returns a 307 redirect on POST."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") == "/mcp":
            scope = dict(scope)
            scope["path"] = "/mcp/"
        await self.app(scope, receive, send)


def create_app(*, enable_mcp: bool = True) -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    mcp_asgi_app = build_mcp_asgi_app() if enable_mcp else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if enable_mcp:
            async with mcp_server.session_manager.run():
                yield
        else:
            yield

    app = FastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        description="Commerce API, remote MCP server (/mcp), and Genie ordering agent.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    if enable_mcp:
        app.add_middleware(_McpTrailingSlashMiddleware)

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.error_code, "message": exc.message},
        )

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name}

    app.include_router(auth_router)
    app.include_router(profile_router)
    app.include_router(catalog_router)
    app.include_router(cart_router)
    app.include_router(orders_router)
    app.include_router(voice_router)
    app.include_router(chat_router)

    if mcp_asgi_app is not None:
        app.mount("/mcp", mcp_asgi_app)

    return app


app = create_app()
