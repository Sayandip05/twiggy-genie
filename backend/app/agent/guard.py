"""Code-enforced confirmation guard for Genie (Security Rules #7 and #12).

Even if an LLM or a prompt-injected restaurant description asks to place an order,
place_order is blocked in the graph node unless the user's OWN latest message is an
unambiguous affirmative reply to the exact latest preview (and a second explicit
confirmation when the order total exceeds Rs 2,000).
"""

import re
from dataclasses import dataclass

# Words that qualify or negate an approval (e.g. "yes, but change it").
_BLOCKING_WORDS_RE = re.compile(
    r"\b("
    r"no|nope|nah|not|don't|dont|wait|hold|stop|cancel|never|maybe|later|"
    r"but|except|change|swap|replace|remove|add|instead|actually|unless|edit|"
    r"question|what|why|how|which|who|when|where"
    r")\b",
    re.IGNORECASE,
)

# Clear standalone affirmations (English + common Hinglish confirmations).
_AFFIRMATIVE_RE = re.compile(
    r"^\s*("
    r"yes|yes\s+please|yes\s+confirm|yes\s+go\s+ahead|yes\s+place\s+(it|the\s+order)|"
    r"yeah|yep|yup|sure|confirm(?:ed)?|please\s+confirm|go\s+ahead|proceed|"
    r"place\s+(it|order|the\s+order|my\s+order)|order\s+it|book\s+it|"
    r"ok|okay|done|theek\s+hai|"
    r"ok\s+(place\s+it|go\s+ahead|confirm|proceed|order\s+it)|"
    r"okay\s+(place\s+it|go\s+ahead|confirm|proceed|order\s+it)|"
    r"haan|haan\s+ji|ha\s+ji|ji\s+haan|kar\s+do|order\s+kar\s+do|confirm\s+kar\s+do|"
    r"yes\s*,?\s*i\s+confirm(\s+above\s+2000|\s+over\s+2000|\s+the\s+order)?"
    r")\s*[.!]?\s*$",
    re.IGNORECASE,
)


def is_explicit_yes(text: str | None) -> bool:
    """Return True only when text is a clean, unambiguous approval to order."""
    if not text:
        return False
    cleaned = text.strip()
    if not cleaned or len(cleaned) > 80:
        return False
    if "?" in cleaned:
        return False
    if _BLOCKING_WORDS_RE.search(cleaned):
        return False
    return bool(_AFFIRMATIVE_RE.match(cleaned))


@dataclass
class PendingPreviewState:
    """Tracks the latest server-issued preview tied to the current conversation."""

    confirmation_id: str | None = None
    total_inr: int | None = None
    requires_extra_confirmation: bool = False
    # Number of distinct user turns after preview where the user explicitly said "yes".
    yes_turns_after_preview: int = 0
    # True only if the preview existed BEFORE the current user turn started.
    existed_before_current_turn: bool = False

    def clear(self) -> None:
        self.confirmation_id = None
        self.total_inr = None
        self.requires_extra_confirmation = False
        self.yes_turns_after_preview = 0
        self.existed_before_current_turn = False

    def record_new_preview(
        self,
        *,
        confirmation_id: str,
        total_inr: int,
        requires_extra_confirmation: bool,
    ) -> None:
        self.confirmation_id = confirmation_id
        self.total_inr = total_inr
        self.requires_extra_confirmation = requires_extra_confirmation
        # Reset approvals so the user must confirm in a new turn after seeing this preview.
        self.yes_turns_after_preview = 0
        self.existed_before_current_turn = False

    def register_user_turn(self, user_text: str) -> None:
        if self.confirmation_id:
            self.existed_before_current_turn = True
            if is_explicit_yes(user_text):
                self.yes_turns_after_preview += 1
            else:
                # Any non-yes reply resets accumulated approvals so old "yes" never carries over.
                self.yes_turns_after_preview = 0


@dataclass(frozen=True)
class PlaceOrderGateResult:
    allowed: bool
    reason: str | None = None
    effective_extra_confirmation: bool = False


def check_place_order_gate(
    preview: PendingPreviewState,
    *,
    requested_confirmation_id: str | None,
) -> PlaceOrderGateResult:
    """Code-level gate executed inside the LangGraph tools node before calling MCP place_order."""
    if not preview.confirmation_id:
        return PlaceOrderGateResult(
            allowed=False,
            reason=(
                "Blocked by guardrail: no pending order preview exists. "
                "Call preview_order first and show the summary to the user."
            ),
        )

    if not preview.existed_before_current_turn:
        return PlaceOrderGateResult(
            allowed=False,
            reason=(
                "Blocked by guardrail: the user has not seen this preview yet. "
                "Stop and ask the user to confirm with 'yes' in their next message."
            ),
        )

    if requested_confirmation_id != preview.confirmation_id:
        return PlaceOrderGateResult(
            allowed=False,
            reason=(
                "Blocked by guardrail: confirmation_id does not match the latest preview. "
                "Show the latest preview and wait for the user's explicit 'yes'."
            ),
        )

    if preview.yes_turns_after_preview < 1:
        return PlaceOrderGateResult(
            allowed=False,
            reason=(
                "Blocked by guardrail: the user's latest message is not an explicit 'yes' "
                "to the order preview. Ask the user to confirm before ordering."
            ),
        )

    if preview.requires_extra_confirmation and preview.yes_turns_after_preview < 2:
        total_txt = f"₹{preview.total_inr}" if preview.total_inr is not None else "above ₹2,000"
        return PlaceOrderGateResult(
            allowed=False,
            reason=(
                f"Blocked by guardrail: order total ({total_txt}) exceeds ₹2,000 and requires "
                "a second explicit confirmation. Ask the user to confirm once more."
            ),
        )

    return PlaceOrderGateResult(
        allowed=True,
        effective_extra_confirmation=bool(
            preview.requires_extra_confirmation and preview.yes_turns_after_preview >= 2
        ),
    )
