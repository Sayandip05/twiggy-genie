"""Code-built user context for Genie from database facts (never old chat transcripts)."""

from app.agent.guard import PendingPreviewState
from app.modules.auth.models import User


def build_user_context(
    *,
    user: User,
    preview: PendingPreviewState,
    order_count: int = 0,
    favorites_summary: str | None = None,
    last_order_summary: str | None = None,
    meal_slot: str | None = None,
) -> str:
    """Build factual prompt context strictly from DB records and current preview state."""
    allergens_txt = ", ".join(user.allergens) if user.allergens else "none"
    customer_type = "returning" if order_count > 0 else "new"
    meal_txt = f", meal_time={meal_slot}" if meal_slot else ""
    preview_txt = (
        f"Pending preview confirmation_id={preview.confirmation_id}, "
        f"total=₹{preview.total_inr}, "
        f"requires_extra_confirmation={preview.requires_extra_confirmation}, "
        f"yes_turns_after_preview={preview.yes_turns_after_preview}."
        if preview.confirmation_id
        else "No pending order preview."
    )
    lines = [
        "You are Genie, Twiggy's helpful food-ordering assistant.",
        (
            f"Active user profile (enforced server-side): customer_type={customer_type} "
            f"(past_orders={order_count}), city={user.city}, diet={user.diet}, "
            f"blocked_allergens=[{allergens_txt}], default_budget=₹{user.default_budget}"
            f"{meal_txt}."
        ),
        f"Preview state: {preview_txt}",
    ]
    if favorites_summary:
        lines.append(f"Past safe favorites: {favorites_summary}.")
    if last_order_summary:
        lines.append(f"Latest safe order: {last_order_summary}.")
    return "\n".join(lines)
