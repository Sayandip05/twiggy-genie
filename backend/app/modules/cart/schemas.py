"""Pydantic schemas for cart reads and mutations (never accepts prices or user_id)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AddToCartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=16)
    quantity: int = Field(default=1, gt=0, le=20)


class UpdateCartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=0, le=20, description="Set to 0 to remove the item.")


class CartItemOut(BaseModel):
    dish_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    unit_price_inr: int
    quantity: int
    line_total_inr: int
    prep_minutes: int


class CartOut(BaseModel):
    cart_id: str
    restaurant_id: str | None
    restaurant_name: str | None
    restaurant_is_open: bool | None
    version: int
    items: list[CartItemOut]
    item_count: int
    subtotal_inr: int
    delivery_fee_inr: int
    total_inr: int
    eta_minutes: int | None
    requires_extra_confirmation: bool
    default_budget_inr: int
    exceeds_budget: bool
    budget_warning: str | None = None
