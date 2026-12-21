"""Pydantic schemas for auth signup, login, current user, and eval tokens."""

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_email(value: str) -> str:
    cleaned = value.strip().lower()
    if not _EMAIL_RE.match(cleaned) or len(cleaned) > 255:
        raise ValueError("Enter a valid email address.")
    return cleaned


class SignupRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=500)
    city: str = Field(default="Bengaluru", min_length=2, max_length=64)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=20)
    default_budget: int = Field(default=500, gt=0, le=100000)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _clean_email(value)

    @field_validator("city")
    @classmethod
    def clean_city(cls, value: str) -> str:
        return value.strip()


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _clean_email(value)


class EvalTokenRequest(BaseModel):
    """Exact contract for POST /api/eval/token."""

    diet: DietType
    allergens: list[str] = Field(default_factory=list, max_length=20)
    city: str = Field(min_length=2, max_length=64)
    budget: int = Field(default=500, gt=0, le=100000)

    @field_validator("city")
    @classmethod
    def clean_city(cls, value: str) -> str:
        return value.strip()


class EvalTokenResponse(BaseModel):
    token: str


class UserPublic(BaseModel):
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
    is_eval_user: bool


class AuthTokenResponse(BaseModel):
    token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserPublic
