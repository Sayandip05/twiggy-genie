"""Pydantic schemas for restaurant search, menus, and dishes."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DishOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


class DishPreview(BaseModel):
    """Compact LLM-safe dish preview returned inside search_restaurants."""

    id: str
    name: str
    price: int
    spice_level: int
    veg_type: Literal["veg", "egg", "nonveg"]


class RestaurantSummary(BaseModel):
    """LLM-safe restaurant summary (excludes untrusted free-text description)."""

    id: str
    name: str
    city: str
    cuisine: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    distance_km: float | None = None
    eta_minutes: int | None = None
    matching_dishes: list[DishPreview] = Field(default_factory=list)


class RestaurantDetail(RestaurantSummary):
    """Full restaurant record for human REST UI (sanitized description)."""

    description: str = ""


class MenuResponse(BaseModel):
    restaurant: RestaurantSummary | RestaurantDetail
    dishes: list[DishOut]


class SearchFilters(BaseModel):
    city: str | None = None
    cuisine: str | None = None
    query: str | None = None
    veg_only: bool = False
    jain_only: bool = False
    max_price: int | None = Field(default=None, gt=0)
    min_rating: float | None = Field(default=None, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, gt=0)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    exclude_allergens: list[str] = Field(default_factory=list)
    open_only: bool = True
    limit: int = Field(default=20, ge=1, le=50)
