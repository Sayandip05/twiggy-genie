"""Pydantic schemas for order preview, placement, tracking, and cancellation."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

OrderStatus = Literal[
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
]


class PreviewItemOut(BaseModel):
    dish_id: str
    name: str
    unit_price_inr: int
    quantity: int
    line_total_inr: int


class PreviewOrderResponse(BaseModel):
    confirmation_id: str
    cart_id: str
    restaurant_id: str
    restaurant_name: str
    items: list[PreviewItemOut]
    subtotal_inr: int
    delivery_fee_inr: int
    total_inr: int
    eta_minutes: int
    delivery_address: str
    requires_extra_confirmation: bool
    extra_confirmation_reason: str | None = None
    default_budget_inr: int
    exceeds_budget: bool
    budget_warning: str | None = None
    expires_at: datetime


class PlaceOrderRequest(BaseModel):
    """Only confirmation_id and optional extra_confirmation accepted — never prices or user_id."""

    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=1, max_length=64)
    extra_confirmation: bool = False


class CancelOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=255)


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    dish_id: str
    dish_name: str
    unit_price_inr: int
    quantity: int
    line_total_inr: int


class OrderEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: OrderStatus
    note: str | None
    created_at: datetime


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    restaurant_id: str
    confirmation_id: str
    status: OrderStatus
    subtotal_inr: int
    delivery_fee_inr: int
    total_inr: int
    eta_minutes: int
    delivery_address: str
    created_at: datetime
    updated_at: datetime
    items: list[OrderItemOut]
    events: list[OrderEventOut]


class FavoriteDishOut(BaseModel):
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    order_count: int


class UserFavoritesOut(BaseModel):
    top_restaurant_id: str | None = None
    top_restaurant_name: str | None = None
    dishes: list[FavoriteDishOut] = Field(default_factory=list)


class RecommendedDishOut(BaseModel):
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    price_inr: int
    prep_minutes: int
    eta_minutes: int
    rating: float
    reason: str


class LastOrderItemOut(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price_inr: int


class LastOrderSummaryOut(BaseModel):
    order_id: str
    restaurant_id: str
    restaurant_name: str
    total_inr: int
    status: OrderStatus
    items: list[LastOrderItemOut]
    can_reorder: bool
    reorder_blocked_reason: str | None = None


class QuickChipOut(BaseModel):
    label: str
    prompt: str


class RecommendationsResponse(BaseModel):
    customer_type: Literal["new", "returning"]
    order_count: int
    meal_slot: Literal["breakfast", "lunch", "snack", "dinner", "late_night"]
    meal_label: str
    items: list[RecommendedDishOut] = Field(default_factory=list)
    favorites: list[FavoriteDishOut] = Field(default_factory=list)
    last_order: LastOrderSummaryOut | None = None
    quick_chips: list[QuickChipOut] = Field(default_factory=list)
