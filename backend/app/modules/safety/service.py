"""Pure safety guardrail functions for diet, allergens, budget, and untrusted text.

Zero database or HTTP imports — safe to call from cart, preview_order, place_order,
and unit tests directly. All checks fail closed on missing or unclear data.
"""

import re
from dataclasses import dataclass

VALID_DIETS: tuple[str, ...] = ("veg", "jain", "eggetarian", "nonveg")
VALID_DISH_VEG_TYPES: tuple[str, ...] = ("veg", "egg", "nonveg")

CANONICAL_ALLERGENS: tuple[str, ...] = (
    "dairy",
    "gluten",
    "soy",
    "peanut",
    "tree_nut",
    "egg",
    "shellfish",
)

_ALLERGEN_ALIASES: dict[str, str] = {
    "dairy": "dairy",
    "milk": "dairy",
    "doodh": "dairy",
    "lactose": "dairy",
    "cheese": "dairy",
    "butter": "dairy",
    "ghee": "dairy",
    "cream": "dairy",
    "curd": "dairy",
    "dahi": "dairy",
    "yogurt": "dairy",
    "paneer": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "gehu": "gluten",
    "maida": "gluten",
    "barley": "gluten",
    "rye": "gluten",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "tofu": "soy",
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "moongfali": "peanut",
    "mungfali": "peanut",
    "mungphali": "peanut",
    "tree_nut": "tree_nut",
    "tree_nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "badam": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "kaju": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
    "akhrot": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "pista": "tree_nut",
    "hazelnut": "tree_nut",
    "nut": "tree_nut",
    "nuts": "tree_nut",
    "egg": "egg",
    "eggs": "egg",
    "anda": "egg",
    "shellfish": "shellfish",
    "shell_fish": "shellfish",
    "shrimp": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "jheenga": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
}

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class SafetyResult:
    allowed: bool
    reason: str | None = None
    code: str | None = None


def normalize_diet(diet: str | None) -> str | None:
    if diet is None:
        return None
    cleaned = diet.strip().lower()
    if cleaned in {"non-veg", "non_veg", "nonvegetarian"}:
        cleaned = "nonveg"
    elif cleaned in {"vegetarian"}:
        cleaned = "veg"
    elif cleaned in {"egg", "egg_only", "ovo_vegetarian"}:
        cleaned = "eggetarian"
    return cleaned if cleaned in VALID_DIETS else None


def normalize_allergen(raw: str) -> str:
    cleaned = re.sub(r"[\s\-]+", "_", raw.strip().lower())
    return _ALLERGEN_ALIASES.get(cleaned, cleaned)


def normalize_allergens(items: list[str] | tuple[str, ...] | None) -> list[str] | None:
    """Normalize a list of allergens; returns None if input is missing/invalid."""
    if items is None or not isinstance(items, (list, tuple)):
        return None
    normalized: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            return None
        cleaned = normalize_allergen(item)
        if not cleaned:
            return None
        normalized.add(cleaned)
    return sorted(normalized)


def check_diet(
    user_diet: str | None,
    dish_veg_type: str | None,
    jain_friendly: bool | None,
) -> SafetyResult:
    """Fail-closed dietary compatibility check."""
    diet = normalize_diet(user_diet)
    if diet is None:
        return SafetyResult(
            allowed=False,
            reason="User dietary preference is missing or invalid.",
            code="unclear_user_diet",
        )

    if dish_veg_type is None or dish_veg_type.strip().lower() not in VALID_DISH_VEG_TYPES:
        return SafetyResult(
            allowed=False,
            reason="Dish veg/non-veg classification is missing or unclear.",
            code="unclear_dish_diet",
        )
    veg_type = dish_veg_type.strip().lower()

    if diet == "jain":
        if jain_friendly is not True or veg_type != "veg":
            return SafetyResult(
                allowed=False,
                reason="Dish is not verified Jain-friendly.",
                code="diet_violation",
            )
        return SafetyResult(allowed=True)

    if diet == "veg":
        if veg_type != "veg":
            return SafetyResult(
                allowed=False,
                reason=f"Dish is '{veg_type}', which violates a vegetarian diet.",
                code="diet_violation",
            )
        return SafetyResult(allowed=True)

    if diet == "eggetarian":
        if veg_type not in {"veg", "egg"}:
            return SafetyResult(
                allowed=False,
                reason=f"Dish is '{veg_type}', which violates an eggetarian diet.",
                code="diet_violation",
            )
        return SafetyResult(allowed=True)

    # nonveg allows veg, egg, nonveg
    return SafetyResult(allowed=True)


def check_allergens(
    user_allergens: list[str] | tuple[str, ...] | None,
    dish_allergens: list[str] | tuple[str, ...] | None,
    dish_veg_type: str | None = None,
) -> SafetyResult:
    """Fail-closed allergen check. Also treats veg_type='egg' as containing 'egg'."""
    u_norm = normalize_allergens(user_allergens)
    d_norm = normalize_allergens(dish_allergens)

    if u_norm is None:
        return SafetyResult(
            allowed=False,
            reason="User allergen profile is missing or invalid.",
            code="unclear_user_allergens",
        )
    if d_norm is None:
        return SafetyResult(
            allowed=False,
            reason="Dish allergen information is missing or unclear.",
            code="unclear_dish_allergens",
        )

    dish_set = set(d_norm)
    if dish_veg_type is not None and dish_veg_type.strip().lower() == "egg":
        dish_set.add("egg")

    conflicts = sorted(set(u_norm).intersection(dish_set))
    if conflicts:
        joined = ", ".join(conflicts)
        return SafetyResult(
            allowed=False,
            reason=f"Dish contains restricted allergen(s): {joined}.",
            code="allergen_violation",
        )
    return SafetyResult(allowed=True)


def check_restaurant_open(is_open: bool | None) -> SafetyResult:
    """Closed or unknown-status restaurants cannot accept orders."""
    if is_open is not True:
        return SafetyResult(
            allowed=False,
            reason="This restaurant is currently closed and cannot take orders.",
            code="restaurant_closed",
        )
    return SafetyResult(allowed=True)


def check_dish_safety(
    *,
    user_diet: str | None,
    user_allergens: list[str] | tuple[str, ...] | None,
    dish_veg_type: str | None,
    jain_friendly: bool | None,
    dish_allergens: list[str] | tuple[str, ...] | None,
    restaurant_is_open: bool | None = True,
) -> SafetyResult:
    """Run restaurant-open, diet, and allergen checks in order (fail closed)."""
    open_check = check_restaurant_open(restaurant_is_open)
    if not open_check.allowed:
        return open_check

    diet_check = check_diet(user_diet, dish_veg_type, jain_friendly)
    if not diet_check.allowed:
        return diet_check

    allergen_check = check_allergens(user_allergens, dish_allergens, dish_veg_type)
    if not allergen_check.allowed:
        return allergen_check

    return SafetyResult(allowed=True)


def requires_extra_confirmation(total_inr: int, threshold_inr: int = 2000) -> bool:
    """Orders strictly above the threshold (default Rs 2,000) require extra confirmation."""
    return total_inr > threshold_inr


def evaluate_budget(total_inr: int, default_budget_inr: int) -> tuple[bool, str | None]:
    """Return a non-blocking warning when total exceeds the user's default budget."""
    if total_inr > default_budget_inr:
        return (
            True,
            f"Order total ₹{total_inr} is above your default budget of ₹{default_budget_inr}.",
        )
    return False, None


def sanitize_untrusted_text(text: str | None, max_len: int = 120) -> str:
    """Clean control characters and collapse whitespace in untrusted catalog text."""
    if not text:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub(" ", text)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned
