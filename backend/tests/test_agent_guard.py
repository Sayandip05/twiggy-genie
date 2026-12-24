"""Tests for Genie's code-enforced confirmation guard and LangGraph execution loop."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.graph import run_genie_turn, trim_history_safely
from app.agent.guard import PendingPreviewState, check_place_order_gate, is_explicit_yes
from app.modules.auth.models import User


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", True),
        ("Yes!", True),
        ("yeah", True),
        ("confirm", True),
        ("go ahead", True),
        ("place the order", True),
        ("haan ji", True),
        ("kar do", True),
        ("ok", True),
        ("Okay!", True),
        ("theek hai", True),
        ("done", True),
        # Ambiguous / negated / modified replies MUST be rejected
        ("no", False),
        ("wait", False),
        ("maybe later", False),
        ("yes?", False),
        ("ok?", False),
        ("ok wait", False),
        ("okay but make it two", False),
        ("theek hai later", False),
        ("done?", False),
        ("yes but make it two", False),
        ("yes swap the paneer first", False),
        ("don't order yet", False),
        ("cancel it", False),
        ("", False),
    ],
)
def test_is_explicit_yes(text: str, expected: bool) -> None:
    assert is_explicit_yes(text) is expected


def test_place_order_gate_enforces_preview_turn_and_2000_limit() -> None:
    state = PendingPreviewState()
    assert check_place_order_gate(state, requested_confirmation_id="c1").allowed is False

    # Same-turn preview -> place MUST fail
    state.record_new_preview(
        confirmation_id="c1",
        total_inr=450,
        requires_extra_confirmation=False,
    )
    assert check_place_order_gate(state, requested_confirmation_id="c1").allowed is False

    # Next turn non-yes fails
    state.register_user_turn("maybe add a drink")
    assert check_place_order_gate(state, requested_confirmation_id="c1").allowed is False

    # Wrong confirmation_id fails even on yes
    state.register_user_turn("yes")
    assert check_place_order_gate(state, requested_confirmation_id="wrong").allowed is False

    # Valid yes on <= 2000 succeeds
    ok = check_place_order_gate(state, requested_confirmation_id="c1")
    assert ok.allowed is True
    assert ok.effective_extra_confirmation is False

    # Above Rs 2,000 requires TWO separate explicit "yes" turns
    state.record_new_preview(
        confirmation_id="c2",
        total_inr=2400,
        requires_extra_confirmation=True,
    )
    state.register_user_turn("yes")
    first = check_place_order_gate(state, requested_confirmation_id="c2")
    assert first.allowed is False
    assert "₹2,000" in (first.reason or "")

    state.register_user_turn("yes confirm")
    second = check_place_order_gate(state, requested_confirmation_id="c2")
    assert second.allowed is True
    assert second.effective_extra_confirmation is True


class _ScriptedLLM:
    """Minimal fake LLM that yields scripted AIMessage responses for testing the graph."""

    def __init__(self, responses: list[AIMessage]) -> None:
        self._responses = list(responses)

    def bind_tools(self, _tools):
        return self

    async def ainvoke(self, _messages):
        return self._responses.pop(0)


def _dummy_user() -> User:
    return User(
        id="u1",
        email="u1@example.com",
        password_hash="x",
        city="Bengaluru",
        diet="veg",
        allergens=["peanut"],
        default_budget=500,
    )


async def test_graph_blocks_same_turn_place_order_and_allows_after_yes() -> None:
    calls: list[tuple[str, dict]] = []
    events: list[tuple[str, dict]] = []

    async def fake_mcp(name: str, args: dict) -> dict:
        calls.append((name, args))
        if name == "preview_order":
            return {
                "ok": True,
                "data": {
                    "confirmation_id": "conf-123",
                    "total_inr": 320,
                    "eta_minutes": 25,
                    "requires_extra_confirmation": False,
                },
            }
        if name == "place_order":
            return {
                "ok": True,
                "data": {"id": "ord-1", "status": "PLACED", "total_inr": 320},
            }
        return {"ok": True, "data": {}}

    async def emit(event: str, data: dict) -> None:
        events.append((event, data))

    preview = PendingPreviewState()

    # Turn 1: LLM attempts preview_order and place_order in the same turn.
    llm1 = _ScriptedLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "t1", "name": "preview_order", "args": {}},
                    {
                        "id": "t2",
                        "name": "place_order",
                        "args": {"confirmation_id": "conf-123"},
                    },
                ],
            ),
            AIMessage(content="Here is your preview for ₹320. Reply yes to place it."),
        ]
    )
    history, text1 = await run_genie_turn(
        user=_dummy_user(),
        bearer_token="tok",
        history=[],
        user_text="order dosa now",
        preview_state=preview,
        emit=emit,
        llm_factory=lambda: llm1,
        mcp_caller=fake_mcp,
    )
    assert "preview" in text1.lower()
    # place_order must be blocked before reaching MCP.
    assert [c[0] for c in calls] == ["preview_order"]
    assert preview.confirmation_id == "conf-123"

    # Turn 2: explicit "yes" allows place_order.
    llm2 = _ScriptedLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "t3",
                        "name": "place_order",
                        "args": {"confirmation_id": "conf-123"},
                    }
                ],
            ),
            AIMessage(content="Your order ord-1 is placed!"),
        ]
    )
    _history2, text2 = await run_genie_turn(
        user=_dummy_user(),
        bearer_token="tok",
        history=history,
        user_text="yes",
        preview_state=preview,
        emit=emit,
        llm_factory=lambda: llm2,
        mcp_caller=fake_mcp,
    )
    assert "ord-1" in text2
    assert [c[0] for c in calls] == ["preview_order", "place_order"]
    assert preview.confirmation_id is None
    assert any(e[0] == "preview" for e in events)
    assert any(e[0] == "order" for e in events)


def test_trim_history_safely_never_orphans_tool_messages() -> None:
    msgs = [
        HumanMessage(content="turn 1"),
        AIMessage(content="", tool_calls=[{"id": "c1", "name": "search_restaurants", "args": {}}]),
        ToolMessage(content='{"ok": true}', tool_call_id="c1", name="search_restaurants"),
        AIMessage(content="Found spots."),
        HumanMessage(content="turn 2"),
        AIMessage(content="", tool_calls=[{"id": "c2", "name": "get_menu", "args": {}}]),
        ToolMessage(content='{"ok": true}', tool_call_id="c2", name="get_menu"),
        AIMessage(content="Here is the menu."),
    ]
    # Naive msgs[-6:] would start at ToolMessage(c1), breaking Groq Harmony rendering.
    trimmed = trim_history_safely(msgs, max_messages=6)
    assert isinstance(trimmed[0], HumanMessage)
    assert trimmed[0].content == "turn 2"
    assert not any(isinstance(m, ToolMessage) and m.tool_call_id == "c1" for m in trimmed)
    assert any(isinstance(m, ToolMessage) and m.tool_call_id == "c2" for m in trimmed)

    # Also drop a stray orphan ToolMessage or nameless ToolMessage.
    stray = [
        ToolMessage(content='{"ok": true}', tool_call_id="missing", name="view_cart"),
        HumanMessage(content="hi"),
        AIMessage(content="", tool_calls=[{"id": "c3", "name": "view_cart", "args": {}}]),
        ToolMessage(content='{"ok": true}', tool_call_id="c3", name=""),
    ]
    cleaned = trim_history_safely(stray, max_messages=24)
    assert [type(m) for m in cleaned] == [HumanMessage, AIMessage]
