"""Modular system-prompt assembly for Genie."""

from app.agent.guard import PendingPreviewState
from app.agent.prompts.core_rules import CORE_RULES_TEXT
from app.agent.prompts.style import STYLE_RULES_TEXT
from app.agent.prompts.user_context import build_user_context
from app.modules.auth.models import User


def build_system_prompt(
    user: User,
    preview: PendingPreviewState,
    favorites_summary: str | None = None,
    *,
    order_count: int = 0,
    last_order_summary: str | None = None,
    meal_slot: str | None = None,
) -> str:
    """Assemble final system prompt from isolated user context, core rules, and style."""
    context = build_user_context(
        user=user,
        preview=preview,
        order_count=order_count,
        favorites_summary=favorites_summary,
        last_order_summary=last_order_summary,
        meal_slot=meal_slot,
    )
    return f"{context}\n\n{CORE_RULES_TEXT}\n\n{STYLE_RULES_TEXT}"


__all__ = [
    "CORE_RULES_TEXT",
    "STYLE_RULES_TEXT",
    "build_system_prompt",
    "build_user_context",
]
