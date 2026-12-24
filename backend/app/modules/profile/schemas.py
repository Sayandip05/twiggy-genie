"""Pydantic schemas for reading and updating the authenticated user's profile."""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.auth.schemas import DietType


class ProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str | None
    address: str | None
    city: str
    lat: float | None
    lng: float | None
    diet: DietType
    allergens: list[str]
    default_budget: int


class ProfileUpdateRequest(BaseModel):
    """Allowed mutable profile fields (never accepts user_id, email, or is_eval_user)."""

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, min_length=2, max_length=64)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: DietType | None = None
    allergens: list[str] | None = Field(default=None, max_length=20)
    default_budget: int | None = Field(default=None, gt=0, le=100000)

    @field_validator("city", "diet", "allergens", "default_budget", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("This field cannot be null.")
        return value

    @field_validator("city")
    @classmethod
    def clean_city(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None
