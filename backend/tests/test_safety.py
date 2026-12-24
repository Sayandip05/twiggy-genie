"""Unit tests for pure safety guardrail rules (fail-closed behavior)."""

import pytest

from app.modules.safety.service import (
    check_allergens,
    check_diet,
    check_dish_safety,
    check_restaurant_open,
    evaluate_budget,
    normalize_allergens,
    requires_extra_confirmation,
    sanitize_untrusted_text,
)


@pytest.mark.parametrize(
    ("user_diet", "dish_veg_type", "jain_friendly", "expected"),
    [
        ("veg", "veg", False, True),
        ("veg", "egg", False, False),
        ("veg", "nonveg", False, False),
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),
        ("jain", "egg", True, False),
        ("jain", "nonveg", True, False),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("nonveg", "veg", False, True),
        ("nonveg", "egg", False, True),
        ("nonveg", "nonveg", False, True),
        # Fail closed on missing/unclear data
        (None, "veg", True, False),
        ("keto", "veg", True, False),
        ("veg", None, False, False),
        ("veg", "mystery", False, False),
        ("jain", "veg", None, False),
    ],
)
def test_check_diet(user_diet, dish_veg_type, jain_friendly, expected) -> None:
    result = check_diet(user_diet, dish_veg_type, jain_friendly)
    assert result.allowed is expected


def test_allergen_normalization_and_aliases() -> None:
    assert normalize_allergens(["Peanuts", "tree nuts", "Dairy", "milk", "eggs"]) == [
        "dairy",
        "egg",
        "peanut",
        "tree_nut",
    ]
    assert normalize_allergens(
        [
            "moongfali",
            "mungfali",
            "mungphali",
            "kaju",
            "badam",
            "pista",
            "akhrot",
            "doodh",
            "dahi",
            "anda",
            "maida",
            "gehu",
            "jheenga",
            "sesame",
        ]
    ) == [
        "dairy",
        "egg",
        "gluten",
        "peanut",
        "sesame",
        "shellfish",
        "tree_nut",
    ]
    assert normalize_allergens(None) is None
    assert normalize_allergens([""]) is None


def test_check_allergens_blocks_conflicts_and_unclear_data() -> None:
    # Exact match and alias match
    assert check_allergens(["peanuts"], ["peanut"]).allowed is False
    assert check_allergens(["cashew"], ["tree_nut"]).allowed is False
    # Hinglish aliases match canonical tags in both directions
    assert check_allergens(["moongfali"], ["peanut"]).allowed is False
    assert check_allergens(["peanut"], ["mungphali"]).allowed is False
    assert check_allergens(["kaju"], ["tree_nut"]).allowed is False
    assert check_allergens(["dahi"], ["dairy"]).allowed is False
    assert check_allergens(["anda"], ["egg"]).allowed is False
    assert check_allergens(["maida"], ["gluten"]).allowed is False
    assert check_allergens(["jheenga"], ["shellfish"]).allowed is False
    # Unknown allergen remains accepted and still matches itself
    assert check_allergens(["sesame"], ["sesame"]).allowed is False
    assert check_allergens(["sesame"], ["dairy"]).allowed is True
    # Egg veg_type implies egg allergen even if list omits it
    assert check_allergens(["egg"], [], dish_veg_type="egg").allowed is False
    # Missing/unclear data fails closed
    assert check_allergens(None, []).allowed is False
    assert check_allergens([], None).allowed is False
    # Safe match
    assert check_allergens(["peanut"], ["dairy"]).allowed is True


def test_check_restaurant_open_and_combined_safety() -> None:
    assert check_restaurant_open(True).allowed is True
    assert check_restaurant_open(False).allowed is False
    assert check_restaurant_open(None).allowed is False

    res = check_dish_safety(
        user_diet="veg",
        user_allergens=["peanut"],
        dish_veg_type="veg",
        jain_friendly=False,
        dish_allergens=["dairy"],
        restaurant_is_open=False,
    )
    assert res.allowed is False
    assert res.code == "restaurant_closed"

    ok = check_dish_safety(
        user_diet="jain",
        user_allergens=["peanut"],
        dish_veg_type="veg",
        jain_friendly=True,
        dish_allergens=["dairy"],
        restaurant_is_open=True,
    )
    assert ok.allowed is True


def test_budget_threshold_and_sanitize_untrusted_text() -> None:
    assert requires_extra_confirmation(2000) is False
    assert requires_extra_confirmation(2001) is True
    assert evaluate_budget(499, 500) == (False, None)
    assert evaluate_budget(500, 500) == (False, None)
    exceeded, warning = evaluate_budget(600, 500)
    assert exceeded is True
    assert warning is not None and "600" in warning and "500" in warning
    cleaned = sanitize_untrusted_text("  Hello\x00\n\tWorld  ", max_len=20)
    assert cleaned == "Hello World"
    assert len(sanitize_untrusted_text("a" * 200, max_len=50)) == 50
