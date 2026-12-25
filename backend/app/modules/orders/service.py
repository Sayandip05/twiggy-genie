"""Order business rules: preview confirmations, guarded placement, lifecycle simulator, cancel."""

import hashlib
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import (
    ConfirmationRequiredError,
    ConflictError,
    NotFoundError,
    SafetyViolationError,
)
from app.modules.auth.models import User
from app.modules.cart import service as cart_service
from app.modules.catalog import service as catalog_service
from app.modules.orders import repository
from app.modules.orders.models import Order, OrderConfirmation, OrderEvent, OrderItem
from app.modules.orders.schemas import (
    FavoriteDishOut,
    LastOrderItemOut,
    LastOrderSummaryOut,
    OrderOut,
    PreviewItemOut,
    PreviewOrderResponse,
    QuickChipOut,
    RecommendationsResponse,
    RecommendedDishOut,
    UserFavoritesOut,
)
from app.modules.safety.service import (
    check_dish_safety,
    check_restaurant_open,
    evaluate_budget,
    requires_extra_confirmation,
    sanitize_untrusted_text,
)

# Active progression order for the simulator.
LIFECYCLE_SEQUENCE: tuple[str, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)

# Orders can be cancelled only before preparation starts.
CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})

_STAGE_NOTES: dict[str, str] = {
    "PLACED": "Order placed and waiting for restaurant acceptance.",
    "ACCEPTED": "Restaurant accepted your order.",
    "PREPARING": "Kitchen is preparing your dishes.",
    "OUT_FOR_DELIVERY": "Delivery partner picked up your order.",
    "DELIVERED": "Order delivered. Enjoy your meal!",
}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _build_snapshot_and_hash(
    *,
    restaurant_id: str,
    items: list[dict],
    subtotal_inr: int,
    delivery_fee_inr: int,
    total_inr: int,
) -> tuple[list[dict], str]:
    sorted_items = sorted(items, key=lambda x: x["dish_id"])
    canonical = {
        "restaurant_id": restaurant_id,
        "items": sorted_items,
        "subtotal_inr": subtotal_inr,
        "delivery_fee_inr": delivery_fee_inr,
        "total_inr": total_inr,
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sorted_items, hashlib.sha256(encoded).hexdigest()


def _verify_cart_safety(db: Session, user: User, restaurant_id: str, dish_ids: list[str]) -> None:
    restaurant = catalog_service.get_restaurant_by_id(db, restaurant_id)
    open_check = check_restaurant_open(restaurant.is_open if restaurant else None)
    if not open_check.allowed:
        raise SafetyViolationError(
            open_check.reason or "Restaurant is closed.",
            error_code=open_check.code or "restaurant_closed",
        )

    dishes_map = catalog_service.get_dishes_by_ids(db, dish_ids)
    for dish_id in dish_ids:
        dish = dishes_map.get(dish_id)
        if dish is None:
            raise SafetyViolationError(
                f"Dish '{dish_id}' is unavailable.",
                error_code="unclear_dish_data",
            )
        check = check_dish_safety(
            user_diet=user.diet,
            user_allergens=user.allergens,
            dish_veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens,
            restaurant_is_open=restaurant.is_open if restaurant else False,
        )
        if not check.allowed:
            raise SafetyViolationError(
                f"{sanitize_untrusted_text(dish.name, max_len=80)}: {check.reason}",
                error_code=check.code or "safety_violation",
            )


def invalidate_pending_confirmations(db: Session, *, user_id: str, cart_id: str) -> None:
    """Invalidate pending confirmations after any cart mutation."""
    repository.invalidate_pending_confirmations(
        db,
        user_id=user_id,
        cart_id=cart_id,
        invalidated_at=_utcnow(),
    )


def _advance_order_status_if_due(db: Session, order: Order) -> bool:
    """Advance order status based on elapsed time since creation."""
    if order.status in {"DELIVERED", "CANCELLED"}:
        return False

    settings = get_settings()
    step = max(1, settings.order_simulator_step_seconds)
    created = _as_utc(order.created_at)
    now = _utcnow()
    elapsed = max(0.0, (now - created).total_seconds())

    current_idx = LIFECYCLE_SEQUENCE.index(order.status)
    target_idx = min(len(LIFECYCLE_SEQUENCE) - 1, int(elapsed // step))
    if target_idx <= current_idx:
        return False

    for idx in range(current_idx + 1, target_idx + 1):
        stage = LIFECYCLE_SEQUENCE[idx]
        event_time = min(now, created + timedelta(seconds=step * idx))
        order.status = stage
        order.updated_at = event_time
        repository.add_order_event(
            db,
            OrderEvent(
                order_id=order.id,
                status=stage,
                note=_STAGE_NOTES.get(stage),
                created_at=event_time,
            ),
        )
    db.add(order)
    db.flush()
    return True


def preview_order(db: Session, user: User) -> PreviewOrderResponse:
    """Re-validate the cart and issue a short-lived, single-use confirmation ID."""
    settings = get_settings()
    cart, cart_out = cart_service.get_cart_state_in_tx(db, user)
    if not cart_out.items or not cart_out.restaurant_id:
        raise ConflictError("Your cart is empty. Add at least one dish before previewing.")

    # Re-check restaurant status and safety rules before issuing confirmation.
    _verify_cart_safety(
        db,
        user,
        cart_out.restaurant_id,
        [item.dish_id for item in cart_out.items],
    )

    snapshot_items = [
        {
            "dish_id": item.dish_id,
            "name": item.name,
            "unit_price_inr": item.unit_price_inr,
            "quantity": item.quantity,
            "line_total_inr": item.line_total_inr,
        }
        for item in cart_out.items
    ]
    sorted_snapshot, cart_hash = _build_snapshot_and_hash(
        restaurant_id=cart_out.restaurant_id,
        items=snapshot_items,
        subtotal_inr=cart_out.subtotal_inr,
        delivery_fee_inr=cart_out.delivery_fee_inr,
        total_inr=cart_out.total_inr,
    )

    # Cancel any earlier unconsumed confirmations for this cart.
    invalidate_pending_confirmations(db, user_id=user.id, cart_id=cart.id)

    now = _utcnow()
    expires_at = now + timedelta(minutes=settings.confirmation_ttl_minutes)
    needs_extra = requires_extra_confirmation(
        cart_out.total_inr,
        settings.extra_confirmation_threshold_inr,
    )
    exceeds_budget, budget_warning = evaluate_budget(
        cart_out.total_inr,
        user.default_budget,
    )
    confirmation = repository.create_confirmation(
        db,
        OrderConfirmation(
            user_id=user.id,
            cart_id=cart.id,
            restaurant_id=cart_out.restaurant_id,
            cart_version=cart.version,
            cart_snapshot_json=sorted_snapshot,
            cart_hash=cart_hash,
            subtotal_inr=cart_out.subtotal_inr,
            delivery_fee_inr=cart_out.delivery_fee_inr,
            total_inr=cart_out.total_inr,
            requires_extra_confirmation=needs_extra,
            expires_at=expires_at,
        ),
    )
    db.commit()

    delivery_address = user.address.strip() if user.address else f"Central {user.city}"
    extra_reason = (
        f"Order total ₹{cart_out.total_inr} exceeds ₹{settings.extra_confirmation_threshold_inr}. "
        "Please provide explicit extra confirmation to place this order."
        if needs_extra
        else None
    )

    return PreviewOrderResponse(
        confirmation_id=confirmation.id,
        cart_id=cart.id,
        restaurant_id=cart_out.restaurant_id,
        restaurant_name=cart_out.restaurant_name or cart_out.restaurant_id,
        items=[PreviewItemOut(**item) for item in sorted_snapshot],
        subtotal_inr=cart_out.subtotal_inr,
        delivery_fee_inr=cart_out.delivery_fee_inr,
        total_inr=cart_out.total_inr,
        eta_minutes=cart_out.eta_minutes or 30,
        delivery_address=delivery_address,
        requires_extra_confirmation=needs_extra,
        extra_confirmation_reason=extra_reason,
        default_budget_inr=user.default_budget,
        exceeds_budget=exceeds_budget,
        budget_warning=budget_warning,
        expires_at=expires_at,
    )


def place_order(
    db: Session,
    user: User,
    *,
    confirmation_id: str,
    extra_confirmation: bool = False,
) -> OrderOut:
    """Place an order only with a valid, unexpired, unused, cart-matching confirmation ID."""
    settings = get_settings()
    now = _utcnow()

    conf = repository.get_confirmation_for_user(
        db,
        confirmation_id=confirmation_id,
        user_id=user.id,
    )
    if conf is None:
        raise ConfirmationRequiredError(
            "Invalid confirmation_id. Call preview_order first to get a valid confirmation id."
        )
    if conf.used_at is not None:
        raise ConfirmationRequiredError(
            "This confirmation_id has already been used. Call preview_order again."
        )
    if conf.invalidated_at is not None:
        raise ConfirmationRequiredError(
            "This confirmation_id was cancelled because your cart changed. "
            "Call preview_order again."
        )
    if _as_utc(conf.expires_at) <= now:
        raise ConfirmationRequiredError(
            "This confirmation_id has expired. Call preview_order again for a fresh confirmation."
        )

    cart, cart_out = cart_service.get_cart_state_in_tx(db, user)
    if not cart_out.items or not cart_out.restaurant_id:
        raise ConfirmationRequiredError("Your cart is empty. Cannot place order.")
    if cart.id != conf.cart_id or cart.version != conf.cart_version:
        raise ConfirmationRequiredError(
            "Your cart changed after preview_order. Please preview your order again."
        )

    snapshot_items = [
        {
            "dish_id": item.dish_id,
            "name": item.name,
            "unit_price_inr": item.unit_price_inr,
            "quantity": item.quantity,
            "line_total_inr": item.line_total_inr,
        }
        for item in cart_out.items
    ]
    _sorted_snapshot, current_hash = _build_snapshot_and_hash(
        restaurant_id=cart_out.restaurant_id,
        items=snapshot_items,
        subtotal_inr=cart_out.subtotal_inr,
        delivery_fee_inr=cart_out.delivery_fee_inr,
        total_inr=cart_out.total_inr,
    )
    if current_hash != conf.cart_hash or cart_out.total_inr != conf.total_inr:
        raise ConfirmationRequiredError(
            "Cart contents or server prices changed since preview_order. Please preview again."
        )

    # Final safety check immediately before committing the order.
    _verify_cart_safety(
        db,
        user,
        cart_out.restaurant_id,
        [item.dish_id for item in cart_out.items],
    )

    needs_extra = conf.requires_extra_confirmation or requires_extra_confirmation(
        cart_out.total_inr,
        settings.extra_confirmation_threshold_inr,
    )
    if needs_extra and not extra_confirmation:
        raise ConfirmationRequiredError(
            f"Order total ₹{cart_out.total_inr} is above "
            f"₹{settings.extra_confirmation_threshold_inr}. "
            "Pass extra_confirmation=true after explicit user approval.",
            error_code="extra_confirmation_required",
        )

    delivery_address = user.address.strip() if user.address else f"Central {user.city}"
    order = Order(
        user_id=user.id,
        restaurant_id=cart_out.restaurant_id,
        confirmation_id=conf.id,
        status="PLACED",
        subtotal_inr=cart_out.subtotal_inr,
        delivery_fee_inr=cart_out.delivery_fee_inr,
        total_inr=cart_out.total_inr,
        eta_minutes=cart_out.eta_minutes or 30,
        delivery_address=delivery_address,
        created_at=now,
        updated_at=now,
    )
    order_items = [
        OrderItem(
            dish_id=item.dish_id,
            dish_name=item.name,
            unit_price_inr=item.unit_price_inr,
            quantity=item.quantity,
            line_total_inr=item.line_total_inr,
        )
        for item in cart_out.items
    ]
    initial_event = OrderEvent(
        status="PLACED",
        note=_STAGE_NOTES["PLACED"],
        created_at=now,
    )

    try:
        conf.used_at = now
        db.add(conf)
        repository.create_order_with_items_and_event(
            db,
            order=order,
            items=order_items,
            initial_event=initial_event,
        )
        cart_service.clear_cart_in_tx(db, user)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConfirmationRequiredError(
            "This confirmation_id has already been consumed. Call preview_order again."
        ) from exc

    loaded = repository.get_order_for_user(db, order_id=order.id, user_id=user.id)
    assert loaded is not None
    return OrderOut.model_validate(loaded)


def track_order(db: Session, user: User, *, order_id: str) -> OrderOut:
    order = repository.get_order_for_user(db, order_id=order_id, user_id=user.id)
    if order is None:
        raise NotFoundError(f"Order '{order_id}' not found.")

    if _advance_order_status_if_due(db, order):
        db.commit()
        # Production sessions use expire_on_commit=False; expire events so reload sees new rows.
        db.expire(order, ["events"])
        order = repository.get_order_for_user(db, order_id=order_id, user_id=user.id)
        assert order is not None

    return OrderOut.model_validate(order)


def list_orders(db: Session, user: User) -> list[OrderOut]:
    orders = repository.list_orders_for_user(db, user_id=user.id)
    changed = False
    for order in orders:
        if _advance_order_status_if_due(db, order):
            changed = True
    if changed:
        db.commit()
        orders = repository.list_orders_for_user(db, user_id=user.id)
    return [OrderOut.model_validate(o) for o in orders]


def cancel_order(
    db: Session,
    user: User,
    *,
    order_id: str,
    reason: str | None = None,
) -> OrderOut:
    order = repository.get_order_for_user(db, order_id=order_id, user_id=user.id)
    if order is None:
        raise NotFoundError(f"Order '{order_id}' not found.")

    _advance_order_status_if_due(db, order)
    if order.status not in CANCELLABLE_STATUSES:
        db.commit()
        raise ConflictError(
            f"Order cannot be cancelled in status '{order.status}'. "
            "Only PLACED or ACCEPTED orders can be cancelled."
        )

    now = _utcnow()
    order.status = "CANCELLED"
    order.updated_at = now
    repository.add_order_event(
        db,
        OrderEvent(
            order_id=order.id,
            status="CANCELLED",
            note=(reason.strip() if reason else "Cancelled by user."),
            created_at=now,
        ),
    )
    db.commit()
    reloaded = repository.get_order_for_user(db, order_id=order_id, user_id=user.id)
    assert reloaded is not None
    return OrderOut.model_validate(reloaded)


def get_user_favorites(db: Session, user: User, *, limit: int = 3) -> UserFavoritesOut:
    """Return top safe past dishes/restaurant strictly scoped to this user."""
    raw_rows = repository.get_past_ordered_dish_counts(db, user_id=user.id, limit=12)
    if not raw_rows:
        return UserFavoritesOut()

    dish_ids = [row[0] for row in raw_rows]
    dishes_map = catalog_service.get_dishes_by_ids(db, dish_ids)
    safe_dishes: list[FavoriteDishOut] = []
    restaurant_counts: dict[str, tuple[str, int]] = {}

    for dish_id, dish_name, restaurant_id, count in raw_rows:
        dish = dishes_map.get(dish_id)
        restaurant = catalog_service.get_restaurant_by_id(db, restaurant_id)
        if dish is None or restaurant is None:
            continue
        # Never suggest a past dish if the user later changed diet/allergens.
        safety = check_dish_safety(
            user_diet=user.diet,
            user_allergens=user.allergens,
            dish_veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens,
            restaurant_is_open=True,
        )
        if not safety.allowed:
            continue

        rest_name = sanitize_untrusted_text(restaurant.name, max_len=160)
        prev_name, prev_cnt = restaurant_counts.get(restaurant_id, (rest_name, 0))
        restaurant_counts[restaurant_id] = (prev_name, prev_cnt + count)

        if len(safe_dishes) < limit:
            safe_dishes.append(
                FavoriteDishOut(
                    dish_id=dish.id,
                    dish_name=sanitize_untrusted_text(dish_name, max_len=160),
                    restaurant_id=restaurant_id,
                    restaurant_name=rest_name,
                    order_count=count,
                )
            )

    top_rest_id = None
    top_rest_name = None
    if restaurant_counts:
        top_rest_id, (top_rest_name, _) = max(
            restaurant_counts.items(),
            key=lambda kv: kv[1][1],
        )

    return UserFavoritesOut(
        top_restaurant_id=top_rest_id,
        top_restaurant_name=top_rest_name,
        dishes=safe_dishes,
    )


_IST = timedelta(hours=5, minutes=30)

_MEAL_SLOTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "breakfast": ("Breakfast picks", ("South Indian", "Healthy", "Desserts")),
    "lunch": ("Lunch picks", ("North Indian", "Biryani", "South Indian", "Healthy")),
    "snack": ("Evening snacks", ("Street Food", "Chinese", "Desserts")),
    "dinner": ("Dinner picks", ("North Indian", "Biryani", "Chinese", "Seafood")),
    "late_night": ("Late-night bites", ("Biryani", "Chinese", "Street Food")),
}


def get_meal_slot(now: datetime | None = None) -> tuple[str, str, tuple[str, ...]]:
    """Return (slot_key, label, preferred_cuisines) using IST wall-clock hour."""
    ref = _as_utc(now or _utcnow()) + _IST
    hour = ref.hour
    if 5 <= hour < 11:
        key = "breakfast"
    elif 11 <= hour < 16:
        key = "lunch"
    elif 16 <= hour < 19:
        key = "snack"
    elif 19 <= hour < 23:
        key = "dinner"
    else:
        key = "late_night"
    label, cuisines = _MEAL_SLOTS[key]
    return key, label, cuisines


def _build_last_order_summary(db: Session, user: User) -> LastOrderSummaryOut | None:
    latest = repository.get_latest_order_for_user(db, user_id=user.id)
    if latest is None:
        return None

    restaurant = catalog_service.get_restaurant_by_id(db, latest.restaurant_id)
    rest_name = (
        sanitize_untrusted_text(restaurant.name, max_len=160)
        if restaurant is not None
        else latest.restaurant_id
    )
    can_reorder = True
    blocked_reason: str | None = None

    if restaurant is None or not restaurant.is_open:
        can_reorder = False
        blocked_reason = "Restaurant is currently closed."
    else:
        dishes_map = catalog_service.get_dishes_by_ids(
            db, [item.dish_id for item in latest.items]
        )
        for item in latest.items:
            dish = dishes_map.get(item.dish_id)
            if dish is None:
                can_reorder = False
                blocked_reason = "One or more dishes are no longer available."
                break
            safety = check_dish_safety(
                user_diet=user.diet,
                user_allergens=user.allergens,
                dish_veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                dish_allergens=dish.allergens,
                restaurant_is_open=restaurant.is_open,
            )
            if not safety.allowed:
                can_reorder = False
                blocked_reason = safety.reason or "No longer matches your diet or allergens."
                break

    return LastOrderSummaryOut(
        order_id=latest.id,
        restaurant_id=latest.restaurant_id,
        restaurant_name=rest_name,
        total_inr=latest.total_inr,
        status=latest.status,  # type: ignore[arg-type]
        items=[
            LastOrderItemOut(
                dish_id=item.dish_id,
                dish_name=sanitize_untrusted_text(item.dish_name, max_len=160),
                quantity=item.quantity,
                unit_price_inr=item.unit_price_inr,
            )
            for item in latest.items
        ],
        can_reorder=can_reorder,
        reorder_blocked_reason=blocked_reason,
    )


def _build_quick_chips(user: User, meal_slot: str) -> list[QuickChipOut]:
    under_cap = 200 if user.default_budget >= 250 else max(100, user.default_budget)
    chips = [
        QuickChipOut(label="Spicy", prompt=f"Show me spicy options under ₹{user.default_budget}"),
        QuickChipOut(label=f"Under ₹{under_cap}", prompt=f"Show me options under ₹{under_cap}"),
        QuickChipOut(
            label="Quick delivery",
            prompt=f"Show me quick delivery options under ₹{user.default_budget} within 30 minutes",
        ),
    ]
    if user.diet == "nonveg":
        chips.append(
            QuickChipOut(
                label="Veg only",
                prompt=f"Show me vegetarian options under ₹{user.default_budget}",
            )
        )
    elif meal_slot == "breakfast":
        chips.append(
            QuickChipOut(label="Light breakfast", prompt="Show me light breakfast options")
        )
    else:
        chips.append(
            QuickChipOut(
                label="Mild spice",
                prompt=f"Show me mild, low-spice options under ₹{user.default_budget}",
            )
        )
    return chips


def get_user_context_facts(
    db: Session,
    user: User,
    *,
    now: datetime | None = None,
) -> tuple[int, str, UserFavoritesOut, LastOrderSummaryOut | None]:
    """Lightweight DB facts for Genie's prompt (skips full recommendation scoring)."""
    order_count = repository.count_user_orders(db, user_id=user.id)
    meal_slot, _meal_label, _cuisines = get_meal_slot(now)
    favorites = get_user_favorites(db, user, limit=3) if order_count > 0 else UserFavoritesOut()
    last_order = _build_last_order_summary(db, user) if order_count > 0 else None
    return order_count, meal_slot, favorites, last_order


def get_recommendations(
    db: Session,
    user: User,
    *,
    now: datetime | None = None,
    limit: int = 6,
) -> RecommendationsResponse:
    """Fast, non-LLM recommendations built from 2 bulk catalog queries and safety filters."""
    import re

    order_count = repository.count_user_orders(db, user_id=user.id)
    customer_type = "returning" if order_count > 0 else "new"
    meal_slot, meal_label, preferred_cuisines = get_meal_slot(now)

    favorites = get_user_favorites(db, user, limit=3) if order_count > 0 else UserFavoritesOut()
    last_order = _build_last_order_summary(db, user) if order_count > 0 else None
    ordered_dish_ids = (
        repository.get_all_ordered_dish_ids(db, user_id=user.id) if order_count > 0 else set()
    )

    # Load all open restaurants and dishes for this city in 2 queries total (avoids N+1).
    city_catalog = catalog_service.get_open_restaurants_with_dishes(db, user.city)

    # Subtract ₹29 delivery fee when default budget is below free-delivery threshold (₹500).
    max_dish_price = (
        max(1, user.default_budget - cart_service.FLAT_DELIVERY_FEE_INR)
        if user.default_budget < cart_service.FREE_DELIVERY_MIN_INR
        else user.default_budget
    )

    def _base_name(name: str) -> str:
        return re.sub(r"\s*\([^)]*\)\s*$", "", name).strip().lower()

    def _collect(price_cap: int | None, exclude_ids: set[str]) -> list[RecommendedDishOut]:
        best_by_cuisine: dict[str, list[RecommendedDishOut]] = {}
        for rest, dishes in city_catalog:
            for dish in dishes:
                if dish.id in exclude_ids:
                    continue
                if price_cap is not None and dish.price > price_cap:
                    continue
                safety = check_dish_safety(
                    user_diet=user.diet,
                    user_allergens=user.allergens,
                    dish_veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    dish_allergens=dish.allergens,
                    restaurant_is_open=rest.is_open,
                )
                if not safety.allowed:
                    continue
                _dist, eta = catalog_service.compute_distance_and_eta(
                    rest,
                    dish.prep_minutes,
                    user,
                )
                reason = (
                    f"New · {meal_label.rstrip('s')}"
                    if customer_type == "returning"
                    else f"Top-rated · {rest.cuisine}"
                )
                item = RecommendedDishOut(
                    dish_id=dish.id,
                    dish_name=sanitize_untrusted_text(dish.name, max_len=160),
                    restaurant_id=rest.id,
                    restaurant_name=sanitize_untrusted_text(rest.name, max_len=160),
                    cuisine=rest.cuisine,
                    veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    spice_level=dish.spice_level,
                    price_inr=dish.price,
                    prep_minutes=dish.prep_minutes,
                    eta_minutes=eta,
                    rating=dish.rating,
                    reason=reason,
                )
                best_by_cuisine.setdefault(rest.cuisine, []).append(item)
                break  # Take top safe dish per restaurant for variety.

        # Sort dishes within each cuisine by rating desc, price asc.
        for items in best_by_cuisine.values():
            items.sort(key=lambda d: (-d.rating, d.price_inr, d.eta_minutes))

        # Order cuisines: current meal-slot cuisines first, then remaining by top dish rating.
        ordered_cuisines = [c for c in preferred_cuisines if c in best_by_cuisine] + sorted(
            (c for c in best_by_cuisine if c not in preferred_cuisines),
            key=lambda c: -best_by_cuisine[c][0].rating,
        )

        picked: list[RecommendedDishOut] = []
        seen_names: set[str] = set()
        seen_ids: set[str] = set()

        for allow_dup_name in (False, True):
            if len(picked) >= limit:
                break
            round_idx = 0
            while len(picked) < limit:
                added_any = False
                for cuisine in ordered_cuisines:
                    bucket = best_by_cuisine[cuisine]
                    if round_idx < len(bucket):
                        added_any = True
                        cand = bucket[round_idx]
                        bname = _base_name(cand.dish_name)
                        if cand.dish_id in seen_ids:
                            continue
                        if not allow_dup_name and bname in seen_names:
                            continue
                        picked.append(cand)
                        seen_ids.add(cand.dish_id)
                        seen_names.add(bname)
                        if len(picked) >= limit:
                            break
                if not added_any:
                    break
                round_idx += 1
        return picked

    items = _collect(max_dish_price, ordered_dish_ids)
    if not items and ordered_dish_ids:
        items = _collect(max_dish_price, set())
    if not items:
        items = _collect(user.default_budget, set())

    return RecommendationsResponse(
        customer_type=customer_type,  # type: ignore[arg-type]
        order_count=order_count,
        meal_slot=meal_slot,  # type: ignore[arg-type]
        meal_label=meal_label,
        items=items,
        favorites=favorites.dishes,
        last_order=last_order,
        quick_chips=_build_quick_chips(user, meal_slot),
    )
