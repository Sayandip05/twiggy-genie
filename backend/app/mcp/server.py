"""Remote Twiggy Genie MCP server (official Python SDK 2.x, MCPServer).

Thin wrapper over the exact same domain services used by the REST API.
Contains zero business logic, never accepts user_id or prices, and excludes
untrusted restaurant descriptions from tool responses.
"""

from collections.abc import Callable
from typing import Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import get_session_factory
from app.core.errors import AppError
from app.mcp.auth import (
    MCPBearerAuthMiddleware,
    get_authenticated_user,
    get_authenticated_user_id,
)
from app.modules.auth import service as auth_service
from app.modules.auth.models import User
from app.modules.cart import service as cart_service
from app.modules.cart.schemas import CartOut
from app.modules.catalog import service as catalog_service
from app.modules.catalog.schemas import MenuResponse, RestaurantSummary, SearchFilters
from app.modules.orders import service as orders_service
from app.modules.orders.schemas import OrderOut, PreviewOrderResponse

# Overridable in tests to point MCP at a temporary database.
_session_factory_getter: Callable[[], sessionmaker[Session]] = get_session_factory


def set_session_factory_getter(getter: Callable[[], sessionmaker[Session]]) -> None:
    global _session_factory_getter
    _session_factory_getter = getter


def _with_user(action: Callable[[Session, User], Any]) -> Any:
    user_id = get_authenticated_user_id()
    cached_user = get_authenticated_user()
    session_factory = _session_factory_getter()
    with session_factory() as db:
        if cached_user is not None and cached_user.id == user_id:
            user = cached_user
        else:
            user = auth_service.get_user_by_id(db, user_id)
            if user is None:
                raise ToolError("Authenticated user no longer exists.")
        try:
            return action(db, user)
        except AppError as exc:
            db.rollback()
            raise ToolError(f"[{exc.error_code}] {exc.message}") from exc


class RestaurantSearchResult(BaseModel):
    """Typed output wrapper for search_restaurants."""

    count: int
    restaurants: list[RestaurantSummary] = Field(default_factory=list)


mcp_server = MCPServer(
    name="Twiggy Genie",
    version="0.1.0",
    instructions=(
        "Twiggy food ordering tools. User identity, diet, and allergen rules are "
        "enforced server-side from the bearer token. Always call preview_order and "
        "obtain the user's explicit confirmation before calling place_order. "
        "Orders strictly above Rs 2,000 require extra_confirmation=true."
    ),
)


@mcp_server.tool(name="search_restaurants")
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    veg_only: bool = False,
    jain_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    exclude_allergens: list[str] | None = None,
    open_only: bool = True,
    limit: int = 20,
) -> RestaurantSearchResult:
    """Search open restaurants and return up to 3 safe matching dishes per restaurant."""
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
        exclude_allergens=exclude_allergens or [],
        open_only=open_only,
        limit=max(1, min(50, limit)),
    )
    rows = _with_user(
        lambda db, user: catalog_service.search_restaurants(
            db,
            filters,
            user=user,
            include_description=False,
            respect_user_profile=True,
        )
    )
    summaries = [RestaurantSummary.model_validate(r.model_dump()) for r in rows]
    return RestaurantSearchResult(count=len(summaries), restaurants=summaries)


@mcp_server.tool(name="get_menu")
def get_menu(
    restaurant_id: str,
    safe_only: bool = True,
    veg_only: bool = False,
    jain_only: bool = False,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
) -> MenuResponse:
    """Get a restaurant's menu (excludes untrusted descriptions; filters safe dishes by default)."""
    return _with_user(
        lambda db, user: catalog_service.get_menu(
            db,
            restaurant_id,
            user=user,
            safe_only=safe_only,
            veg_only=veg_only,
            jain_only=jain_only,
            max_price=max_price,
            min_spice=min_spice,
            max_spice=max_spice,
            include_description=False,
        )
    )


@mcp_server.tool(name="add_to_cart")
def add_to_cart(
    dish_id: str,
    quantity: int = Field(default=1, ge=0, le=20),
    action: Literal["add", "set", "remove"] = "add",
) -> CartOut:
    """Edit the current user's cart: add, set quantity, or remove a dish.

    - action="add" (default): adds quantity (1..20) to the cart and enforces diet,
      allergen, closed-restaurant, and max-quantity (20) rules.
    - action="set": sets the dish's exact quantity (1..20 with safety checks, or 0 to remove).
    - action="remove": removes the dish from the cart (always allowed;
      quantity is ignored for action='remove').
    To swap dishes, call action="remove" on the old dish and action="add" on the new dish.
    Every edit bumps cart version and cancels earlier order confirmations.
    """
    if action == "remove":
        return _with_user(lambda db, user: cart_service.remove_item(db, user, dish_id=dish_id))
    if action == "set":
        return _with_user(
            lambda db, user: cart_service.update_item_quantity(
                db,
                user,
                dish_id=dish_id,
                quantity=quantity,
            )
        )
    return _with_user(
        lambda db, user: cart_service.add_to_cart(
            db,
            user,
            dish_id=dish_id,
            quantity=quantity,
        )
    )


@mcp_server.tool(name="view_cart")
def view_cart() -> CartOut:
    """View the current user's cart with server-computed prices and ETA."""
    return _with_user(lambda db, user: cart_service.view_cart(db, user))


@mcp_server.tool(name="preview_order")
def preview_order() -> PreviewOrderResponse:
    """Preview the current cart and issue a short-lived, single-use confirmation_id."""
    return _with_user(lambda db, user: orders_service.preview_order(db, user))


@mcp_server.tool(name="place_order")
def place_order(confirmation_id: str, extra_confirmation: bool = False) -> OrderOut:
    """Place an order using a valid confirmation_id from preview_order.

    Orders strictly above Rs 2,000 require extra_confirmation=true after explicit user approval.
    """
    return _with_user(
        lambda db, user: orders_service.place_order(
            db,
            user,
            confirmation_id=confirmation_id,
            extra_confirmation=extra_confirmation,
        )
    )


@mcp_server.tool(name="track_order")
def track_order(order_id: str) -> OrderOut:
    """Track an order belonging to the current user and return its lifecycle events."""
    return _with_user(lambda db, user: orders_service.track_order(db, user, order_id=order_id))


@mcp_server.tool(name="cancel_order")
def cancel_order(order_id: str, reason: str | None = None) -> OrderOut:
    """Cancel an order belonging to the current user if it is still PLACED or ACCEPTED."""
    return _with_user(
        lambda db, user: orders_service.cancel_order(
            db,
            user,
            order_id=order_id,
            reason=reason,
        )
    )


def build_mcp_asgi_app() -> MCPBearerAuthMiddleware:
    """Create the stateless Streamable HTTP MCP ASGI app wrapped in Bearer auth."""
    # Allow deployed proxy Host headers; requests are authenticated by MCPBearerAuthMiddleware.
    transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    starlette_app = mcp_server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        transport_security=transport_security,
    )
    return MCPBearerAuthMiddleware(
        starlette_app,
        session_factory_getter=lambda: _session_factory_getter(),
    )
