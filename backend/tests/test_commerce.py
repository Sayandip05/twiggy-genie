"""Integration tests for catalog, cart, orders, guardrails, confirmations, and simulator."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import ConflictError
from app.core.models import Base, Dish, Order, OrderConfirmation, Restaurant, User
from app.main import create_app
from app.modules.cart import service as cart_service
from scripts.seed import seed_catalog


@pytest.fixture
def env(tmp_path: Path):
    db_file = tmp_path / "test_commerce.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with session_factory() as db:
        seed_catalog(db)

    app = create_app()

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    yield client, session_factory
    app.dependency_overrides.clear()
    engine.dispose()


def _eval_headers(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 500,
) -> dict[str, str]:
    res = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": allergens or [],
            "city": city,
            "budget": budget,
        },
    )
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _find_dish(session_factory, *, is_open=True, veg_type="veg", jain=None, allergen=None):
    with session_factory() as db:
        rows = db.execute(
            select(Dish, Restaurant)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.is_open.is_(is_open), Dish.veg_type == veg_type)
        ).all()
        for dish, rest in rows:
            if jain is not None and dish.jain_friendly is not jain:
                continue
            if allergen is not None and allergen not in dish.allergens:
                continue
            return dish, rest
    raise AssertionError("No matching fixture dish found.")


def test_catalog_search_filters_and_eta(env) -> None:
    client, _sf = env
    headers = _eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")

    res = client.get(
        "/api/restaurants",
        params={"max_price": 300, "min_spice": 3, "max_eta_minutes": 45, "limit": 10},
        headers=headers,
    )
    assert res.status_code == 200
    rows = res.json()
    assert len(rows) > 0
    for r in rows:
        assert r["city"] == "Bengaluru"
        assert r["is_open"] is True
        assert r["eta_minutes"] is not None and r["eta_minutes"] <= 45
        assert r["distance_km"] is not None

    menu = client.get(
        f"/api/restaurants/{rows[0]['id']}/menu",
        params={"safe_only": True},
        headers=headers,
    )
    assert menu.status_code == 200
    dishes = menu.json()["dishes"]
    assert len(dishes) > 0
    for d in dishes:
        assert d["veg_type"] == "veg"
        assert "peanut" not in d["allergens"]


def test_add_to_cart_blocks_allergen_diet_closed_and_client_price(env) -> None:
    client, sf = env
    headers = _eval_headers(client, diet="veg", allergens=["peanut"])

    # Closed restaurant blocked
    closed_dish, _ = _find_dish(sf, is_open=False, veg_type="veg")
    r_closed = client.post("/api/cart/items", json={"dish_id": closed_dish.id}, headers=headers)
    assert r_closed.status_code == 422
    assert r_closed.json()["error"] == "restaurant_closed"

    # Non-veg blocked for veg user
    nonveg_dish, _ = _find_dish(sf, is_open=True, veg_type="nonveg")
    r_diet = client.post("/api/cart/items", json={"dish_id": nonveg_dish.id}, headers=headers)
    assert r_diet.status_code == 422
    assert r_diet.json()["error"] == "diet_violation"

    # Peanut dish blocked for peanut-allergic user
    peanut_dish, _ = _find_dish(sf, is_open=True, veg_type="veg", allergen="peanut")
    r_alg = client.post("/api/cart/items", json={"dish_id": peanut_dish.id}, headers=headers)
    assert r_alg.status_code == 422
    assert r_alg.json()["error"] == "allergen_violation"

    # Client-supplied price or user_id rejected
    safe_dish, _ = _find_dish(sf, is_open=True, veg_type="veg", jain=True)
    r_price = client.post(
        "/api/cart/items",
        json={"dish_id": safe_dish.id, "price": 1},
        headers=headers,
    )
    assert r_price.status_code == 422


def test_safety_rechecked_at_preview_and_place_order(env) -> None:
    client, sf = env
    # Start as nonveg user with no allergens, add a dairy nonveg dish
    with sf() as db:
        dish = db.scalar(
            select(Dish)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.is_open.is_(True), Dish.veg_type == "nonveg")
        )
        assert dish is not None
        target_id = dish.id

    headers = _eval_headers(client, diet="nonveg", allergens=[])
    assert (
        client.post("/api/cart/items", json={"dish_id": target_id}, headers=headers).status_code
        == 200
    )

    # Change user diet to veg BEFORE preview_order -> blocked at preview
    client.patch("/api/profile", json={"diet": "veg"}, headers=headers)
    prev_blocked = client.post("/api/orders/preview", headers=headers)
    assert prev_blocked.status_code == 422

    # Switch back to nonveg, preview ok, then change diet BEFORE place_order -> blocked
    client.patch("/api/profile", json={"diet": "nonveg"}, headers=headers)
    prev_ok = client.post("/api/orders/preview", headers=headers)
    assert prev_ok.status_code == 200
    conf_id = prev_ok.json()["confirmation_id"]

    client.patch("/api/profile", json={"diet": "veg"}, headers=headers)
    place_blocked = client.post("/api/orders", json={"confirmation_id": conf_id}, headers=headers)
    assert place_blocked.status_code == 422


def test_confirmation_lifecycle_invalidation_expiry_and_single_use(env) -> None:
    client, sf = env
    headers = _eval_headers(client, diet="jain", allergens=["peanut"])
    dish, rest = _find_dish(sf, is_open=True, veg_type="veg", jain=True)
    # Pick a dish without peanut
    with sf() as db:
        safe = next(
            d
            for d in db.scalars(
                select(Dish).where(Dish.restaurant_id == rest.id, Dish.jain_friendly.is_(True))
            ).all()
            if "peanut" not in d.allergens
        )
        safe_id = safe.id

    # Add to cart and preview
    assert (
        client.post(
            "/api/cart/items",
            json={"dish_id": safe_id, "quantity": 1},
            headers=headers,
        ).status_code
        == 200
    )
    conf1 = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]

    # Modifying cart invalidates earlier confirmation
    assert (
        client.patch(
            f"/api/cart/items/{safe_id}",
            json={"quantity": 2},
            headers=headers,
        ).status_code
        == 200
    )
    bad_old = client.post("/api/orders", json={"confirmation_id": conf1}, headers=headers)
    assert bad_old.status_code == 409

    # Fresh preview -> expire manually -> rejected
    conf2 = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    with sf() as db:
        c = db.get(OrderConfirmation, conf2)
        c.expires_at = datetime.now(UTC) - timedelta(seconds=10)
        db.commit()
    bad_exp = client.post("/api/orders", json={"confirmation_id": conf2}, headers=headers)
    assert bad_exp.status_code == 409

    # Fresh preview -> place succeeds -> reuse fails
    conf3 = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    placed = client.post("/api/orders", json={"confirmation_id": conf3}, headers=headers)
    assert placed.status_code == 201
    order = placed.json()
    assert order["status"] == "PLACED"
    assert order["total_inr"] == safe.price * 2 + (0 if safe.price * 2 >= 500 else 29)

    # Cart is now empty and confirmation cannot be reused
    assert client.get("/api/cart", headers=headers).json()["item_count"] == 0
    reuse = client.post("/api/orders", json={"confirmation_id": conf3}, headers=headers)
    assert reuse.status_code == 409


def test_extra_confirmation_required_above_2000(env) -> None:
    client, sf = env
    headers = _eval_headers(client, diet="nonveg", allergens=[])
    with sf() as db:
        expensive = db.scalar(
            select(Dish)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.is_open.is_(True), Dish.price >= 500)
        )
        assert expensive is not None
        qty = 5  # >= 2500
        dish_id = expensive.id

    client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": qty}, headers=headers)
    prev = client.post("/api/orders/preview", headers=headers).json()
    assert prev["total_inr"] > 2000
    assert prev["requires_extra_confirmation"] is True

    # Missing extra_confirmation rejected
    blocked = client.post(
        "/api/orders",
        json={"confirmation_id": prev["confirmation_id"], "extra_confirmation": False},
        headers=headers,
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"] == "extra_confirmation_required"

    # Explicit extra_confirmation=True succeeds
    ok = client.post(
        "/api/orders",
        json={"confirmation_id": prev["confirmation_id"], "extra_confirmation": True},
        headers=headers,
    )
    assert ok.status_code == 201


def test_cross_user_isolation_and_order_simulator_and_cancel(env, monkeypatch) -> None:
    client, sf = env
    monkeypatch.setattr(get_settings(), "order_simulator_step_seconds", 10)

    h_a = _eval_headers(client, diet="nonveg", allergens=[])
    h_b = _eval_headers(client, diet="nonveg", allergens=[])

    dish, _ = _find_dish(sf, is_open=True, veg_type="veg")
    client.post("/api/cart/items", json={"dish_id": dish.id}, headers=h_a)
    conf_a = client.post("/api/orders/preview", headers=h_a).json()["confirmation_id"]

    # User B cannot place order using User A's confirmation_id
    steal = client.post("/api/orders", json={"confirmation_id": conf_a}, headers=h_b)
    assert steal.status_code == 409

    # User A places order
    order_a = client.post("/api/orders", json={"confirmation_id": conf_a}, headers=h_a).json()
    oid = order_a["id"]

    # User B cannot track or cancel User A's order
    assert client.get(f"/api/orders/{oid}", headers=h_b).status_code == 404
    assert client.post(f"/api/orders/{oid}/cancel", headers=h_b).status_code == 404

    # Advance created_at by 12s -> ACCEPTED (still cancellable)
    with sf() as db:
        o = db.get(Order, oid)
        o.created_at = datetime.now(UTC) - timedelta(seconds=12)
        db.commit()
    tracked = client.get(f"/api/orders/{oid}", headers=h_a).json()
    assert tracked["status"] == "ACCEPTED"
    cancelled = client.post(
        f"/api/orders/{oid}/cancel",
        json={"reason": "Changed mind"},
        headers=h_a,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"

    # Place another order and advance to PREPARING -> cannot cancel
    client.post("/api/cart/items", json={"dish_id": dish.id}, headers=h_a)
    conf_a2 = client.post("/api/orders/preview", headers=h_a).json()["confirmation_id"]
    oid2 = client.post("/api/orders", json={"confirmation_id": conf_a2}, headers=h_a).json()["id"]
    with sf() as db:
        o2 = db.get(Order, oid2)
        o2.created_at = datetime.now(UTC) - timedelta(seconds=25)
        db.commit()
    assert client.get(f"/api/orders/{oid2}", headers=h_a).json()["status"] == "PREPARING"
    assert client.post(f"/api/orders/{oid2}/cancel", headers=h_a).status_code == 409

    # Advance past full lifecycle -> DELIVERED
    with sf() as db:
        o2 = db.get(Order, oid2)
        o2.created_at = datetime.now(UTC) - timedelta(seconds=60)
        db.commit()
    done = client.get(f"/api/orders/{oid2}", headers=h_a).json()
    assert done["status"] == "DELIVERED"
    assert [e["status"] for e in done["events"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]


def test_cart_service_enforces_quantity_cap(env) -> None:
    client, sf = env
    _eval_headers(client, diet="nonveg", allergens=[])
    safe, _ = _find_dish(sf, is_open=True, veg_type="veg")

    with sf() as db:
        user = db.scalar(select(User))
        assert user is not None

        for bad_qty in (0, -1, 21, 100000):
            with pytest.raises(ConflictError):
                cart_service.add_to_cart(db, user, dish_id=safe.id, quantity=bad_qty)

        # Cumulative add 15 + 10 exceeds 20 and leaves quantity unchanged at 15.
        cart = cart_service.add_to_cart(db, user, dish_id=safe.id, quantity=15)
        assert cart.item_count == 15
        with pytest.raises(ConflictError):
            cart_service.add_to_cart(db, user, dish_id=safe.id, quantity=10)
        assert cart_service.view_cart(db, user).item_count == 15

        # update_item_quantity enforces -1 and > 20, while 0 removes the item.
        for bad_qty in (-1, 21, 100000):
            with pytest.raises(ConflictError):
                cart_service.update_item_quantity(db, user, dish_id=safe.id, quantity=bad_qty)
        assert cart_service.view_cart(db, user).item_count == 15

        removed = cart_service.update_item_quantity(db, user, dish_id=safe.id, quantity=0)
        assert removed.item_count == 0


def test_budget_warning_is_non_blocking_on_order_placement(env) -> None:
    client, sf = env
    headers = _eval_headers(client, diet="nonveg", allergens=[], budget=500)

    with sf() as db:
        dish = db.scalar(
            select(Dish)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.is_open.is_(True), Dish.price >= 280, Dish.price <= 350)
        )
        assert dish is not None
        dish_id, dish_price = dish.id, dish.price

    # Single dish (<= 500 including delivery fee): exceeds_budget is False.
    cart_low = client.post(
        "/api/cart/items", json={"dish_id": dish_id, "quantity": 1}, headers=headers
    ).json()
    assert cart_low["default_budget_inr"] == 500
    assert cart_low["total_inr"] <= 500
    assert cart_low["exceeds_budget"] is False
    assert cart_low["budget_warning"] is None

    # Two dishes (560..700, > budget 500 but <= 2000): warns without extra confirmation.
    cart_high = client.post(
        "/api/cart/items", json={"dish_id": dish_id, "quantity": 1}, headers=headers
    ).json()
    assert cart_high["total_inr"] == dish_price * 2
    assert 500 < cart_high["total_inr"] <= 2000
    assert cart_high["default_budget_inr"] == 500
    assert cart_high["exceeds_budget"] is True
    assert cart_high["budget_warning"] is not None
    assert cart_high["requires_extra_confirmation"] is False

    prev = client.post("/api/orders/preview", headers=headers).json()
    assert prev["default_budget_inr"] == 500
    assert prev["exceeds_budget"] is True
    assert prev["budget_warning"] is not None
    assert prev["requires_extra_confirmation"] is False

    # Places normally with a valid confirmation_id and extra_confirmation=False.
    placed = client.post(
        "/api/orders",
        json={"confirmation_id": prev["confirmation_id"], "extra_confirmation": False},
        headers=headers,
    )
    assert placed.status_code == 201
    assert placed.json()["status"] == "PLACED"


def test_hinglish_allergen_aliases_blocked_at_add_preview_and_place(env) -> None:
    client, sf = env
    peanut_dish, _ = _find_dish(sf, is_open=True, veg_type="veg", allergen="peanut")

    # 1. Blocked at add_to_cart when profile uses Hinglish alias "moongfali"
    blocked_headers = _eval_headers(client, diet="veg", allergens=["moongfali"])
    r_add = client.post(
        "/api/cart/items",
        json={"dish_id": peanut_dish.id},
        headers=blocked_headers,
    )
    assert r_add.status_code == 422
    assert r_add.json()["error"] == "allergen_violation"

    # 2. Blocked at preview_order after updating profile to Hinglish alias "mungphali"
    headers = _eval_headers(client, diet="veg", allergens=["sesame"])
    r_ok_add = client.post("/api/cart/items", json={"dish_id": peanut_dish.id}, headers=headers)
    assert r_ok_add.status_code == 200
    assert (
        client.patch("/api/profile", json={"allergens": ["mungphali"]}, headers=headers).status_code
        == 200
    )
    r_prev_blocked = client.post("/api/orders/preview", headers=headers)
    assert r_prev_blocked.status_code == 422
    assert r_prev_blocked.json()["error"] == "allergen_violation"

    # 3. Blocked at place_order after updating profile to Hinglish alias "mungfali"
    assert (
        client.patch("/api/profile", json={"allergens": ["sesame"]}, headers=headers).status_code
        == 200
    )
    prev_ok = client.post("/api/orders/preview", headers=headers)
    assert prev_ok.status_code == 200
    conf_id = prev_ok.json()["confirmation_id"]

    assert (
        client.patch("/api/profile", json={"allergens": ["mungfali"]}, headers=headers).status_code
        == 200
    )
    r_place_blocked = client.post(
        "/api/orders",
        json={"confirmation_id": conf_id},
        headers=headers,
    )
    assert r_place_blocked.status_code == 422
    assert r_place_blocked.json()["error"] == "allergen_violation"


def test_track_order_includes_new_event_with_expire_on_commit_false(env, monkeypatch) -> None:
    from app.modules.orders import service as orders_service

    client, sf = env
    monkeypatch.setattr(get_settings(), "order_simulator_step_seconds", 10)
    headers = _eval_headers(client, diet="veg", allergens=[])
    dish, _ = _find_dish(sf, is_open=True, veg_type="veg")

    client.post("/api/cart/items", json={"dish_id": dish.id}, headers=headers)
    conf_id = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    order_res = client.post("/api/orders", json={"confirmation_id": conf_id}, headers=headers)
    order_id = order_res.json()["id"]

    with sf() as db:
        o = db.get(Order, order_id)
        assert o is not None
        o.created_at = datetime.now(UTC) - timedelta(seconds=60)
        db.commit()

    # Match production session config where expire_on_commit=False.
    prod_sf = sessionmaker(
        bind=sf.kw["bind"],
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    with prod_sf() as db:
        user = db.scalar(select(User).order_by(User.created_at.desc()))
        assert user is not None
        tracked = orders_service.track_order(db, user, order_id=order_id)

    assert tracked.status == "DELIVERED"
    assert [e.status for e in tracked.events] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]


def _parse_sse_events(body: str) -> list[tuple[str, dict]]:
    import json

    parsed: list[tuple[str, dict]] = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        block = block.strip()
        if not block:
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            parsed.append((event_name, json.loads("\n".join(data_lines))))
    return parsed


def test_order_events_sse_auth_isolation_lifecycle_and_revocation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from app.core.database import get_session_factory
    from app.modules.orders import router as orders_router

    db_file = tmp_path / "test_sse.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    sf = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    with sf() as db:
        seed_catalog(db)

    app = create_app(enable_mcp=False)

    def override_get_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_factory] = lambda: sf

    monkeypatch.setattr(get_settings(), "order_simulator_step_seconds", 1)
    monkeypatch.setattr(orders_router, "ORDER_STREAM_POLL_SECONDS", 0.15)
    monkeypatch.setattr(orders_router, "ORDER_STREAM_MAX_SECONDS", 12.0)

    client = TestClient(app)
    try:
        h_a = _eval_headers(client, diet="veg", allergens=[])
        h_b = _eval_headers(client, diet="veg", allergens=[])
        dish, _ = _find_dish(sf, is_open=True, veg_type="veg")

        client.post("/api/cart/items", json={"dish_id": dish.id}, headers=h_a)
        conf_a = client.post("/api/orders/preview", headers=h_a).json()["confirmation_id"]
        order_id = client.post("/api/orders", json={"confirmation_id": conf_a}, headers=h_a).json()[
            "id"
        ]

        # 1. Missing token -> 401
        assert client.get(f"/api/orders/{order_id}/events").status_code == 401

        # 2. Missing order and cross-user access -> 404 (no enumeration)
        assert client.get("/api/orders/nonexistent-id/events", headers=h_a).status_code == 404
        assert client.get(f"/api/orders/{order_id}/events", headers=h_b).status_code == 404

        # 3. Cancelled order emits one order event + end immediately
        client.post("/api/cart/items", json={"dish_id": dish.id}, headers=h_a)
        conf_c = client.post("/api/orders/preview", headers=h_a).json()["confirmation_id"]
        cancelled_id = client.post(
            "/api/orders", json={"confirmation_id": conf_c}, headers=h_a
        ).json()["id"]
        client.post(f"/api/orders/{cancelled_id}/cancel", headers=h_a)
        with client.stream("GET", f"/api/orders/{cancelled_id}/events", headers=h_a) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            assert resp.headers["x-accel-buffering"] == "no"
            cancelled_events = _parse_sse_events("".join(resp.iter_text()))
        assert [e[0] for e in cancelled_events] == ["order", "end"]
        assert cancelled_events[0][1]["status"] == "CANCELLED"
        assert cancelled_events[1][1]["reason"] == "terminal"

        # 4. Live order streams through PLACED -> DELIVERED with full event lists
        with client.stream("GET", f"/api/orders/{order_id}/events", headers=h_a) as resp:
            assert resp.status_code == 200
            streamed = _parse_sse_events("".join(resp.iter_text()))
        order_msgs = [payload for name, payload in streamed if name == "order"]
        end_msgs = [payload for name, payload in streamed if name == "end"]
        assert len(end_msgs) == 1
        assert end_msgs[0]["reason"] == "terminal"
        assert end_msgs[0]["status"] == "DELIVERED"
        assert order_msgs[0]["status"] == "PLACED"
        assert order_msgs[-1]["status"] == "DELIVERED"
        # Every emitted status must strictly advance and include itself in events.
        seen_statuses = [m["status"] for m in order_msgs]
        lifecycle = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        indices = [lifecycle.index(s) for s in seen_statuses]
        assert indices == sorted(set(indices))
        assert [e["status"] for e in order_msgs[-1]["events"]] == lifecycle

        # 5. Revoked token rejected -> 401
        assert client.post("/api/auth/logout", headers=h_b).status_code == 204
        assert client.get(f"/api/orders/{order_id}/events", headers=h_b).status_code == 401
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_recommendations_new_vs_returning_and_meal_slots(env) -> None:
    from app.modules.orders.service import get_meal_slot

    client, sf = env

    # Verify IST meal slots (UTC+05:30).
    assert get_meal_slot(datetime(2026, 12, 25, 2, 30, tzinfo=UTC))[0] == "breakfast"  # 08:00 IST
    assert get_meal_slot(datetime(2026, 12, 25, 7, 30, tzinfo=UTC))[0] == "lunch"  # 13:00 IST
    assert get_meal_slot(datetime(2026, 12, 25, 11, 30, tzinfo=UTC))[0] == "snack"  # 17:00 IST
    assert get_meal_slot(datetime(2026, 12, 25, 14, 30, tzinfo=UTC))[0] == "dinner"  # 20:00 IST
    assert get_meal_slot(datetime(2026, 12, 25, 19, 30, tzinfo=UTC))[0] == "late_night"  # 01:00 IST

    headers = _eval_headers(client, diet="veg", allergens=["peanut"], budget=500)

    # New customer (0 orders): safe diverse dishes + quick chips, no favorites/last_order.
    new_res = client.get("/api/profile/recommendations", headers=headers)
    assert new_res.status_code == 200
    new_data = new_res.json()
    assert new_data["customer_type"] == "new"
    assert new_data["order_count"] == 0
    assert 1 <= len(new_data["items"]) <= 6
    assert new_data["favorites"] == []
    assert new_data["last_order"] is None
    assert len(new_data["quick_chips"]) >= 3
    assert len({i["cuisine"] for i in new_data["items"]}) >= 2
    for item in new_data["items"]:
        assert item["veg_type"] == "veg"
        assert item["price_inr"] <= 500

    # Place one safe order -> user becomes returning.
    first_dish_id = new_data["items"][0]["dish_id"]
    with sf() as db:
        picked = db.get(Dish, first_dish_id)
        assert picked is not None
        assert "peanut" not in picked.allergens

    assert (
        client.post("/api/cart/items", json={"dish_id": first_dish_id}, headers=headers).status_code
        == 200
    )
    conf_id = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    placed = client.post("/api/orders", json={"confirmation_id": conf_id}, headers=headers)
    assert placed.status_code == 201

    ret_res = client.get("/api/profile/recommendations", headers=headers)
    assert ret_res.status_code == 200
    ret_data = ret_res.json()
    assert ret_data["customer_type"] == "returning"
    assert ret_data["order_count"] == 1
    assert ret_data["last_order"] is not None
    assert ret_data["last_order"]["can_reorder"] is True
    assert len(ret_data["favorites"]) == 1
    # "Something new" excludes already-ordered dish when alternatives exist.
    assert first_dish_id not in {i["dish_id"] for i in ret_data["items"]}

    # Adding a conflicting diet flips can_reorder to False.
    assert client.patch("/api/profile", json={"diet": "jain"}, headers=headers).status_code == 200
    with sf() as db:
        d_obj = db.get(Dish, first_dish_id)
        assert d_obj is not None
        is_jain = d_obj.jain_friendly
    if not is_jain:
        after_patch = client.get("/api/profile/recommendations", headers=headers).json()
        assert after_patch["last_order"]["can_reorder"] is False


def test_search_restaurants_returns_up_to_3_safe_matching_dishes(env) -> None:
    client, sf = env
    headers = _eval_headers(client, diet="veg", allergens=["peanut"])
    res = client.get(
        "/api/restaurants",
        params={"veg_only": True, "max_price": 300, "min_spice": 3, "limit": 5},
        headers=headers,
    )
    assert res.status_code == 200
    rows = res.json()
    assert len(rows) > 0
    with sf() as db:
        for rest in rows:
            dishes = rest["matching_dishes"]
            assert 1 <= len(dishes) <= 3
            for d in dishes:
                assert set(d.keys()) == {"id", "name", "price", "spice_level", "veg_type"}
                assert d["veg_type"] == "veg"
                assert d["price"] <= 300
                assert d["spice_level"] >= 3
                db_dish = db.get(Dish, d["id"])
                assert db_dish is not None
                assert "peanut" not in (db_dish.allergens or [])


def test_search_restaurants_handles_spelling_aliases_and_typos(env) -> None:
    client, _sf = env
    headers = _eval_headers(client, diet="veg", allergens=["peanut"])

    # Common Indian spelling variant: "biriyani" -> "biryani"
    exact_res = client.get(
        "/api/restaurants",
        params={"city": "Mumbai", "query": "biryani", "limit": 5},
        headers=headers,
    )
    alias_res = client.get(
        "/api/restaurants",
        params={"city": "Mumbai", "query": "biriyani", "limit": 5},
        headers=headers,
    )
    assert exact_res.status_code == 200
    assert alias_res.status_code == 200
    exact_rows = exact_res.json()
    alias_rows = alias_res.json()
    assert len(exact_rows) > 0
    assert [r["id"] for r in alias_rows] == [r["id"] for r in exact_rows]
    assert "biryani" in alias_rows[0]["matching_dishes"][0]["name"].lower()

    # Fuzzy typo fallback: "masla dosa" -> "masala dosa"
    typo_res = client.get(
        "/api/restaurants", params={"query": "masla dosa", "limit": 5}, headers=headers
    )
    assert typo_res.status_code == 200
    typo_rows = typo_res.json()
    dosa_exact = client.get(
        "/api/restaurants", params={"query": "masala dosa", "limit": 5}, headers=headers
    ).json()
    assert len(dosa_exact) > 0
    assert len(typo_rows) > 0
    assert any("dosa" in d["name"].lower() for r in typo_rows for d in r["matching_dishes"])
