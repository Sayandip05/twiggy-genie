"""Cart business rules: safety enforcement, server-side pricing, confirmation invalidation."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError, SafetyViolationError
from app.modules.auth.models import User
from app.modules.cart import repository
from app.modules.cart.models import Cart
from app.modules.cart.schemas import CartItemOut, CartOut
from app.modules.catalog import service as catalog_service
from app.modules.safety.service import (
    check_dish_safety,
    evaluate_budget,
    requires_extra_confirmation,
    sanitize_untrusted_text,
)

# Flat Rs 29 delivery below Rs 500; free at Rs 500 and above.
FLAT_DELIVERY_FEE_INR = 29
FREE_DELIVERY_MIN_INR = 500
MAX_ITEM_QUANTITY = 20


def compute_delivery_fee(subtotal_inr: int) -> int:
    if subtotal_inr <= 0:
        return 0
    if subtotal_inr >= FREE_DELIVERY_MIN_INR:
        return 0
    return FLAT_DELIVERY_FEE_INR


def _bump_and_invalidate(db: Session, user_id: str, cart: Cart) -> None:
    """Increment cart version and cancel all earlier pending order confirmations."""
    from app.modules.orders import service as orders_service

    cart.version += 1
    cart.updated_at = datetime.now(UTC)
    db.add(cart)
    db.flush()
    orders_service.invalidate_pending_confirmations(db, user_id=user_id, cart_id=cart.id)


def get_or_create_cart(db: Session, user_id: str) -> Cart:
    cart = repository.get_cart_by_user(db, user_id)
    if cart is None:
        cart = repository.create_cart(db, user_id)
    return cart


def get_cart_state_in_tx(db: Session, user: User) -> tuple[Cart, CartOut]:
    """Build CartOut using live server-side dish prices from the catalog."""
    settings = get_settings()
    cart = get_or_create_cart(db, user.id)
    cart_items = repository.list_cart_items(db, cart.id)

    if not cart_items:
        return cart, CartOut(
            cart_id=cart.id,
            restaurant_id=None,
            restaurant_name=None,
            restaurant_is_open=None,
            version=cart.version,
            items=[],
            item_count=0,
            subtotal_inr=0,
            delivery_fee_inr=0,
            total_inr=0,
            eta_minutes=None,
            requires_extra_confirmation=False,
            default_budget_inr=user.default_budget,
            exceeds_budget=False,
            budget_warning=None,
        )

    dishes_map = catalog_service.get_dishes_by_ids(db, [i.dish_id for i in cart_items])
    items_out: list[CartItemOut] = []
    subtotal = 0
    max_prep = 0
    total_qty = 0

    for ci in cart_items:
        dish = dishes_map.get(ci.dish_id)
        if dish is None:
            raise NotFoundError(f"Dish '{ci.dish_id}' in cart no longer exists.")
        line_total = dish.price * ci.quantity
        subtotal += line_total
        max_prep = max(max_prep, dish.prep_minutes)
        total_qty += ci.quantity
        items_out.append(
            CartItemOut(
                dish_id=dish.id,
                name=sanitize_untrusted_text(dish.name, max_len=160),
                veg_type=dish.veg_type,  # type: ignore[arg-type]
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=list(dish.allergens),
                unit_price_inr=dish.price,
                quantity=ci.quantity,
                line_total_inr=line_total,
                prep_minutes=dish.prep_minutes,
            )
        )

    restaurant = (
        catalog_service.get_restaurant_by_id(db, cart.restaurant_id)
        if cart.restaurant_id
        else None
    )
    delivery_fee = compute_delivery_fee(subtotal)
    total = subtotal + delivery_fee
    eta_minutes = None
    if restaurant is not None:
        _dist, eta_minutes = catalog_service.compute_distance_and_eta(
            restaurant, max_prep, user
        )

    exceeds_budget, budget_warning = evaluate_budget(total, user.default_budget)
    return cart, CartOut(
        cart_id=cart.id,
        restaurant_id=cart.restaurant_id,
        restaurant_name=(
            sanitize_untrusted_text(restaurant.name, max_len=160) if restaurant else None
        ),
        restaurant_is_open=restaurant.is_open if restaurant else None,
        version=cart.version,
        items=items_out,
        item_count=total_qty,
        subtotal_inr=subtotal,
        delivery_fee_inr=delivery_fee,
        total_inr=total,
        eta_minutes=eta_minutes,
        requires_extra_confirmation=requires_extra_confirmation(
            total, settings.extra_confirmation_threshold_inr
        ),
        default_budget_inr=user.default_budget,
        exceeds_budget=exceeds_budget,
        budget_warning=budget_warning,
    )


def view_cart(db: Session, user: User) -> CartOut:
    _cart, cart_out = get_cart_state_in_tx(db, user)
    db.commit()
    return cart_out


def add_to_cart(db: Session, user: User, *, dish_id: str, quantity: int = 1) -> CartOut:
    if quantity < 1 or quantity > MAX_ITEM_QUANTITY:
        raise ConflictError(f"Quantity must be between 1 and {MAX_ITEM_QUANTITY}.")

    dish, restaurant = catalog_service.get_dish_with_restaurant(db, dish_id)

    # Check restaurant status, diet, and allergens before mutating the cart.
    safety = check_dish_safety(
        user_diet=user.diet,
        user_allergens=user.allergens,
        dish_veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        dish_allergens=dish.allergens,
        restaurant_is_open=restaurant.is_open,
    )
    if not safety.allowed:
        raise SafetyViolationError(
            safety.reason or "Dish violates your safety guardrails.",
            error_code=safety.code or "safety_violation",
        )

    cart = get_or_create_cart(db, user.id)
    if cart.restaurant_id is not None and cart.restaurant_id != restaurant.id:
        raise ConflictError(
            f"Your cart already has items from restaurant '{cart.restaurant_id}'. "
            "Clear your cart before ordering from a different restaurant."
        )

    cart.restaurant_id = restaurant.id
    existing = repository.get_cart_item(db, cart.id, dish.id)
    if existing is None:
        repository.add_cart_item(db, cart.id, dish.id, quantity)
    else:
        if existing.quantity + quantity > MAX_ITEM_QUANTITY:
            raise ConflictError(
                f"Cannot exceed {MAX_ITEM_QUANTITY} of the same dish in your cart "
                f"(currently {existing.quantity})."
            )
        existing.quantity += quantity
        db.add(existing)
        db.flush()

    _bump_and_invalidate(db, user.id, cart)
    _cart, cart_out = get_cart_state_in_tx(db, user)
    db.commit()
    return cart_out


def update_item_quantity(
    db: Session,
    user: User,
    *,
    dish_id: str,
    quantity: int,
) -> CartOut:
    if quantity < 0 or quantity > MAX_ITEM_QUANTITY:
        raise ConflictError(f"Quantity must be between 0 and {MAX_ITEM_QUANTITY}.")

    cart = get_or_create_cart(db, user.id)
    item = repository.get_cart_item(db, cart.id, dish_id)
    if item is None:
        raise NotFoundError("Dish is not in your cart. Use action='add'.")

    if quantity == 0:
        repository.delete_cart_item(db, item)
        remaining = repository.list_cart_items(db, cart.id)
        if not remaining:
            cart.restaurant_id = None
    else:
        dish, restaurant = catalog_service.get_dish_with_restaurant(db, dish_id)
        safety = check_dish_safety(
            user_diet=user.diet,
            user_allergens=user.allergens,
            dish_veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens,
            restaurant_is_open=restaurant.is_open,
        )
        if not safety.allowed:
            raise SafetyViolationError(
                safety.reason or "Dish violates your safety guardrails.",
                error_code=safety.code or "safety_violation",
            )
        item.quantity = quantity
        db.add(item)
        db.flush()

    _bump_and_invalidate(db, user.id, cart)
    _cart, cart_out = get_cart_state_in_tx(db, user)
    db.commit()
    return cart_out


def remove_item(db: Session, user: User, *, dish_id: str) -> CartOut:
    return update_item_quantity(db, user, dish_id=dish_id, quantity=0)


def clear_cart_in_tx(db: Session, user: User) -> Cart:
    """Clear items and bump version without committing (for atomic order placement)."""
    cart = get_or_create_cart(db, user.id)
    repository.clear_cart_items(db, cart.id)
    cart.restaurant_id = None
    _bump_and_invalidate(db, user.id, cart)
    return cart


def clear_cart(db: Session, user: User) -> CartOut:
    clear_cart_in_tx(db, user)
    _cart, cart_out = get_cart_state_in_tx(db, user)
    db.commit()
    return cart_out
