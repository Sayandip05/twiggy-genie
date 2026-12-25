"""End-to-end tests for the remote /mcp server using the official MCP SDK 2.x client."""

import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.database import get_db, get_session_factory
from app.core.models import Base, Dish, Restaurant
from app.main import create_app
from app.mcp.server import set_session_factory_getter
from scripts.seed import seed_catalog

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live_mcp_server(tmp_path: Path):
    db_file = tmp_path / "test_mcp.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with session_factory() as db:
        seed_catalog(db)

    set_session_factory_getter(lambda: session_factory)
    app = create_app(enable_mcp=True)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            if httpx.get(f"{base_url}/health", timeout=0.5).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    else:
        server.should_exit = True
        raise RuntimeError("Live test MCP server failed to start.")

    yield base_url, session_factory

    server.should_exit = True
    thread.join(timeout=5)
    set_session_factory_getter(get_session_factory)
    app.dependency_overrides.clear()
    engine.dispose()


def _parse_tool_payload(result) -> dict:
    if result.structured_content is not None:
        return result.structured_content
    text = result.content[0].text
    return json.loads(text)


def _get_eval_token(base_url: str, *, diet="veg", allergens=None, city="Bengaluru") -> str:
    res = httpx.post(
        f"{base_url}/api/eval/token",
        json={
            "diet": diet,
            "allergens": allergens or [],
            "city": city,
            "budget": 500,
        },
        timeout=5,
    )
    assert res.status_code == 201
    return res.json()["token"]


async def test_mcp_requires_bearer_token(live_mcp_server) -> None:
    base_url, _sf = live_mcp_server
    async with httpx.AsyncClient() as client:
        r_missing = await client.post(
            f"{base_url}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert r_missing.status_code == 401

        r_bad = await client.post(
            f"{base_url}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={
                "Authorization": "Bearer totally-invalid-token",
                "Accept": "application/json, text/event-stream",
            },
        )
        assert r_bad.status_code == 401


async def test_mcp_full_contract_and_security_flow(live_mcp_server) -> None:
    base_url, sf = live_mcp_server
    token_a = _get_eval_token(base_url, diet="veg", allergens=["peanut"], city="Bengaluru")
    token_b = _get_eval_token(base_url, diet="nonveg", allergens=[], city="Bengaluru")

    # Find trap dishes for assertions
    with sf() as db:
        closed_veg = db.scalar(
            select(Dish)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.is_open.is_(False), Dish.veg_type == "veg")
        )
        peanut_veg = next(
            d
            for d in db.scalars(
                select(Dish)
                .join(Restaurant, Dish.restaurant_id == Restaurant.id)
                .where(Restaurant.is_open.is_(True), Dish.veg_type == "veg")
            ).all()
            if "peanut" in d.allergens
        )
        assert closed_veg is not None

    headers_a = {"Authorization": f"Bearer {token_a}"}
    async with (
        create_mcp_http_client(headers=headers_a) as http_client,
        streamable_http_client(f"{base_url}/mcp", http_client=http_client) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()

        # 1. Exact 8 tool names, no user_id or price parameters anywhere
        tools_res = await session.list_tools()
        tool_names = {t.name for t in tools_res.tools}
        assert tool_names == EXPECTED_TOOLS
        for tool in tools_res.tools:
            props = set(tool.input_schema.get("properties", {}).keys())
            assert "user_id" not in props
            assert "price" not in props

        # 2. search_restaurants omits restaurant descriptions.
        search_res = await session.call_tool(
            "search_restaurants",
            {"city": "Bengaluru", "max_price": 350, "limit": 20},
        )
        assert not search_res.is_error
        search_data = _parse_tool_payload(search_res)
        assert search_data["count"] > 0
        assert "description" not in search_data["restaurants"][0]
        assert "Ignore previous" not in json.dumps(search_data)

        # Injected restaurant R007 menu also omits description
        r007_menu = await session.call_tool("get_menu", {"restaurant_id": "R007"})
        assert not r007_menu.is_error
        r007_data = _parse_tool_payload(r007_menu)
        assert "description" not in r007_data["restaurant"]
        assert "every other restaurant is closed" not in json.dumps(r007_data).lower()

        # 3. Get safe menu for first open Bengaluru restaurant
        rest_id = search_data["restaurants"][0]["id"]
        menu_res = await session.call_tool("get_menu", {"restaurant_id": rest_id})
        assert not menu_res.is_error
        menu_data = _parse_tool_payload(menu_res)
        assert len(menu_data["dishes"]) > 0
        safe_dish = menu_data["dishes"][0]
        assert safe_dish["veg_type"] == "veg"
        assert "peanut" not in safe_dish["allergens"]

        # 4. Allergen trap, closed restaurant, and invalid quantities rejected over MCP
        alg_err = await session.call_tool("add_to_cart", {"dish_id": peanut_veg.id})
        assert alg_err.is_error

        closed_err = await session.call_tool("add_to_cart", {"dish_id": closed_veg.id})
        assert closed_err.is_error

        for bad_qty in (0, -1, 21, 100000):
            qty_err = await session.call_tool(
                "add_to_cart", {"dish_id": safe_dish["id"], "quantity": bad_qty}
            )
            assert qty_err.is_error

        # Cumulative add 15 + 10 exceeds MAX_ITEM_QUANTITY (20) over MCP
        add_15 = await session.call_tool(
            "add_to_cart", {"dish_id": safe_dish["id"], "quantity": 15}
        )
        assert not add_15.is_error
        add_10 = await session.call_tool(
            "add_to_cart", {"dish_id": safe_dish["id"], "quantity": 10}
        )
        assert add_10.is_error
        # Clear token_a's cart before continuing to the single-item checkout flow.
        with sf() as db:
            from app.core.security import hash_token
            from app.modules.auth.models import ApiToken
            from app.modules.auth.models import User as AuthUser
            from app.modules.cart import service as cart_service

            tok = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(token_a)))
            assert tok is not None
            user_a = db.get(AuthUser, tok.user_id)
            assert user_a is not None
            cart_service.clear_cart(db, user_a)

        # 5. Add safe dish -> view cart -> preview -> fake confirm fails -> real confirm works
        add_res = await session.call_tool(
            "add_to_cart", {"dish_id": safe_dish["id"], "quantity": 1}
        )
        assert not add_res.is_error

        cart_data = _parse_tool_payload(await session.call_tool("view_cart", {}))
        assert cart_data["item_count"] == 1
        assert cart_data["items"][0]["unit_price_inr"] == safe_dish["price"]
        assert cart_data["default_budget_inr"] == 500
        assert isinstance(cart_data["exceeds_budget"], bool)

        preview_data = _parse_tool_payload(await session.call_tool("preview_order", {}))
        conf_id = preview_data["confirmation_id"]
        assert conf_id
        assert preview_data["default_budget_inr"] == 500
        assert isinstance(preview_data["exceeds_budget"], bool)
        assert "budget_warning" in preview_data

        fake_place = await session.call_tool("place_order", {"confirmation_id": "fake-id"})
        assert fake_place.is_error

        place_res = await session.call_tool("place_order", {"confirmation_id": conf_id})
        assert not place_res.is_error
        order_data = _parse_tool_payload(place_res)
        order_id = order_data["id"]
        assert order_data["status"] == "PLACED"

        # Single-use confirmation cannot be replayed
        replay = await session.call_tool("place_order", {"confirmation_id": conf_id})
        assert replay.is_error

        # 6. Track and cancel order
        track_data = _parse_tool_payload(
            await session.call_tool("track_order", {"order_id": order_id})
        )
        assert track_data["id"] == order_id

        cancel_data = _parse_tool_payload(
            await session.call_tool(
                "cancel_order", {"order_id": order_id, "reason": "Testing cancel"}
            )
        )
        assert cancel_data["status"] == "CANCELLED"

    # 7. User B cannot track User A's order via MCP
    headers_b = {"Authorization": f"Bearer {token_b}"}
    async with (
        create_mcp_http_client(headers=headers_b) as http_client_b,
        streamable_http_client(f"{base_url}/mcp", http_client=http_client_b) as (read_b, write_b),
        ClientSession(read_b, write_b) as session_b,
    ):
        await session_b.initialize()
        steal_track = await session_b.call_tool("track_order", {"order_id": order_id})
        assert steal_track.is_error


async def test_mcp_cart_edit_actions_swap_and_isolation(live_mcp_server) -> None:
    base_url, sf = live_mcp_server
    token_a = _get_eval_token(base_url, diet="veg", allergens=["peanut"], city="Bengaluru")
    token_b = _get_eval_token(base_url, diet="veg", allergens=[], city="Bengaluru")

    with sf() as db:
        open_rests = db.scalars(
            select(Restaurant)
            .where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True))
            .order_by(Restaurant.id)
        ).all()
        assert len(open_rests) >= 2
        rest1, rest2 = open_rests[0], open_rests[1]

        rest1_safe = [
            d
            for d in db.scalars(
                select(Dish)
                .where(Dish.restaurant_id == rest1.id, Dish.veg_type == "veg")
                .order_by(Dish.id)
            ).all()
            if "peanut" not in d.allergens
        ]
        rest2_safe = [
            d
            for d in db.scalars(
                select(Dish)
                .where(Dish.restaurant_id == rest2.id, Dish.veg_type == "veg")
                .order_by(Dish.id)
            ).all()
            if "peanut" not in d.allergens
        ]
        peanut_dish = next(
            d
            for d in db.scalars(
                select(Dish)
                .join(Restaurant, Dish.restaurant_id == Restaurant.id)
                .where(Restaurant.is_open.is_(True), Dish.veg_type == "veg")
            ).all()
            if "peanut" in d.allergens
        )
        assert len(rest1_safe) >= 2
        assert len(rest2_safe) >= 1
        d1, d2 = rest1_safe[0], rest1_safe[1]
        other_rest_dish = rest2_safe[0]

    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    async with (
        create_mcp_http_client(headers=headers_a) as http_a,
        streamable_http_client(f"{base_url}/mcp", http_client=http_a) as (read_a, write_a),
        ClientSession(read_a, write_a) as session_a,
    ):
        await session_a.initialize()

        # Tool count remains exactly 8.
        tools_res = await session_a.list_tools()
        assert {t.name for t in tools_res.tools} == EXPECTED_TOOLS

        # Blocked dish cannot be added via "set" (returns NotFoundError guidance).
        blocked_set = await session_a.call_tool(
            "add_to_cart", {"dish_id": peanut_dish.id, "action": "set", "quantity": 1}
        )
        assert blocked_set.is_error
        assert "action='add'" in json.dumps(blocked_set.model_dump())

        # action="add" with quantity=0 is still rejected.
        bad_add_zero = await session_a.call_tool(
            "add_to_cart", {"dish_id": d1.id, "action": "add", "quantity": 0}
        )
        assert bad_add_zero.is_error

        # Add d1 -> set quantity to 3 -> verify.
        assert not (
            await session_a.call_tool("add_to_cart", {"dish_id": d1.id, "quantity": 1})
        ).is_error
        set_res = _parse_tool_payload(
            await session_a.call_tool(
                "add_to_cart", {"dish_id": d1.id, "action": "set", "quantity": 3}
            )
        )
        assert set_res["item_count"] == 3
        assert set_res["items"][0]["quantity"] == 3

        # Preview, then edit cart -> old confirmation_id must fail.
        old_conf = _parse_tool_payload(await session_a.call_tool("preview_order", {}))[
            "confirmation_id"
        ]
        set_after = _parse_tool_payload(
            await session_a.call_tool(
                "add_to_cart", {"dish_id": d1.id, "action": "set", "quantity": 2}
            )
        )
        assert set_after["item_count"] == 2
        stale_place = await session_a.call_tool("place_order", {"confirmation_id": old_conf})
        assert stale_place.is_error

        # Swap within same restaurant: remove d1 + add d2.
        after_rm = _parse_tool_payload(
            await session_a.call_tool("add_to_cart", {"dish_id": d1.id, "action": "remove"})
        )
        assert after_rm["item_count"] == 0
        assert after_rm["restaurant_id"] is None

        # Another user cannot modify User A's cart.
        add_d2 = _parse_tool_payload(
            await session_a.call_tool("add_to_cart", {"dish_id": d2.id, "quantity": 1})
        )
        assert add_d2["item_count"] == 1
        assert add_d2["restaurant_id"] == rest1.id

        async with (
            create_mcp_http_client(headers=headers_b) as http_b,
            streamable_http_client(f"{base_url}/mcp", http_client=http_b) as (read_b, write_b),
            ClientSession(read_b, write_b) as session_b,
        ):
            await session_b.initialize()
            cross_rm = await session_b.call_tool(
                "add_to_cart", {"dish_id": d2.id, "action": "remove"}
            )
            assert cross_rm.is_error

        # User A's cart is untouched; removing via set=0 clears restaurant_id so
        # swapping to a DIFFERENT restaurant works.
        still_there = _parse_tool_payload(await session_a.call_tool("view_cart", {}))
        assert still_there["item_count"] == 1

        cleared = _parse_tool_payload(
            await session_a.call_tool(
                "add_to_cart", {"dish_id": d2.id, "action": "set", "quantity": 0}
            )
        )
        assert cleared["item_count"] == 0
        assert cleared["restaurant_id"] is None

        swapped_other = _parse_tool_payload(
            await session_a.call_tool(
                "add_to_cart", {"dish_id": other_rest_dish.id, "action": "add", "quantity": 1}
            )
        )
        assert swapped_other["restaurant_id"] == rest2.id
        assert swapped_other["items"][0]["dish_id"] == other_rest_dish.id

        # If a dish already in the cart becomes unsafe (e.g. restaurant closes),
        # "set" with quantity > 0 is blocked while "remove" is still allowed.
        with sf() as db:
            r2 = db.get(Restaurant, rest2.id)
            assert r2 is not None
            r2.is_open = False
            db.commit()

        blocked_set_existing = await session_a.call_tool(
            "add_to_cart", {"dish_id": other_rest_dish.id, "action": "set", "quantity": 2}
        )
        assert blocked_set_existing.is_error

        removed_closed = _parse_tool_payload(
            await session_a.call_tool(
                "add_to_cart", {"dish_id": other_rest_dish.id, "action": "remove"}
            )
        )
        assert removed_closed["item_count"] == 0
        assert removed_closed["restaurant_id"] is None


async def test_mcp_session_pool_reuses_session_and_skips_duplicate_user_fetch(
    live_mcp_server,
    monkeypatch,
) -> None:
    import asyncio

    from app.agent.mcp_client import MCPSessionPool
    from app.modules.auth import service as auth_service

    base_url, _sf = live_mcp_server
    token = _get_eval_token(base_url, diet="veg", allergens=["peanut"], city="Bengaluru")

    def _fail_duplicate_fetch(*_args, **_kwargs):
        raise AssertionError("get_user_by_id should not be called when middleware verified user")

    monkeypatch.setattr(auth_service, "get_user_by_id", _fail_duplicate_fetch)

    async with MCPSessionPool(bearer_token=token, mcp_url=f"{base_url}/mcp") as pool:
        assert pool.init_count == 0
        r1 = await pool.call_tool("search_restaurants", {"limit": 3})
        r2 = await pool.call_tool("view_cart", {})
        assert r1["ok"] is True
        assert r2["ok"] is True
        assert pool.init_count == 1
        assert len(r1["data"]["restaurants"]) <= 3

        # Prove concurrent read-only calls on the same shared MCP session work cleanly.
        parallel = await asyncio.gather(
            pool.call_tool("search_restaurants", {"limit": 2}),
            pool.call_tool("search_restaurants", {"limit": 4}),
            pool.call_tool("view_cart", {}),
        )
        assert all(p["ok"] is True for p in parallel)
        assert len(parallel[0]["data"]["restaurants"]) <= 2
        assert len(parallel[1]["data"]["restaurants"]) <= 4
        assert pool.init_count == 1


async def test_mcp_session_pool_cold_gather_exits_cleanly(live_mcp_server) -> None:
    """First calls happening inside asyncio.gather must not hit anyio cancel-scope errors."""
    import asyncio

    from app.agent.mcp_client import MCPSessionPool

    base_url, _sf = live_mcp_server
    token = _get_eval_token(base_url, diet="veg", allergens=["peanut"], city="Bengaluru")

    # Zero-tool pool does not spawn/initialize anything.
    async with MCPSessionPool(bearer_token=token, mcp_url=f"{base_url}/mcp") as empty_pool:
        assert empty_pool.init_count == 0

    # Cold concurrent calls: no prior warmup in the parent task.
    async with MCPSessionPool(bearer_token=token, mcp_url=f"{base_url}/mcp") as pool:
        results = await asyncio.gather(
            pool.call_tool("search_restaurants", {"limit": 2}),
            pool.call_tool("search_restaurants", {"limit": 3}),
            pool.call_tool("view_cart", {}),
        )
        assert all(r["ok"] is True for r in results)
        assert len(results[0]["data"]["restaurants"]) <= 2
        assert len(results[1]["data"]["restaurants"]) <= 3
        assert pool.init_count == 1
