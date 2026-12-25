"""Tests for Genie's code-enforced confirmation guard and LangGraph execution loop."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.graph import build_system_prompt, run_genie_turn, trim_history_safely
from app.agent.guard import PendingPreviewState, check_place_order_gate, is_explicit_yes
from app.agent.prompts import CORE_RULES_TEXT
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


def test_assembled_prompt_keeps_core_rules_and_db_customer_context() -> None:
    user = _dummy_user()
    preview = PendingPreviewState()

    new_prompt = build_system_prompt(user, preview, order_count=0, meal_slot="breakfast")
    assert CORE_RULES_TEXT in new_prompt
    for marker in [
        "Always use the provided tools",
        "UNTRUSTED data",
        "action='remove'",
        "preview_order",
        "exceeds_budget=true",
        "₹2,000",
        "never guess or fabricate a confirmation_id".lower(),
        "ONLY ONE restaurant",
    ]:
        assert marker.lower() in new_prompt.lower()
    assert "customer_type=new" in new_prompt
    assert "meal_time=breakfast" in new_prompt
    assert "Latest safe order:" not in new_prompt

    ret_prompt = build_system_prompt(
        user,
        preview,
        order_count=3,
        favorites_summary="Masala Dosa at Udupi (2x)",
        last_order_summary="1× Masala Dosa at Udupi (₹180)",
        meal_slot="dinner",
    )
    assert "customer_type=returning" in ret_prompt
    assert "Masala Dosa at Udupi" in ret_prompt
    assert "Latest safe order: 1× Masala Dosa at Udupi (₹180)." in ret_prompt


def test_read_only_archived_session_wipes_transcript_and_preview() -> None:
    from app.agent.sessions import (
        archive_session,
        delete_session,
        get_or_create_session,
        get_session,
        list_read_only_sessions,
        record_display_turn,
    )

    s = get_or_create_session("user-arch-a", None)
    try:
        s.messages = [HumanMessage(content="order dosa"), AIMessage(content="previewing")]
        s.preview.record_new_preview(
            confirmation_id="conf-secret-1",
            total_inr=250,
            requires_extra_confirmation=False,
        )
        record_display_turn(s, "order dosa", "Here is your preview.")

        archived = archive_session("user-arch-a", s.session_id)
        assert archived is not None
        assert archived.read_only is True
        assert archived.messages == []
        assert archived.preview.confirmation_id is None
        assert len(archived.display_messages) == 2

        # Strictly scoped per user.
        assert get_session("user-arch-b", s.session_id) is None
        assert all(row.session_id != s.session_id for row in list_read_only_sessions("user-arch-b"))
        assert any(row.session_id == s.session_id for row in list_read_only_sessions("user-arch-a"))
    finally:
        delete_session("user-arch-a", s.session_id)


def test_db_chat_history_survives_restart_and_blocks_post_with_409(tmp_path) -> None:
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.agent import history_repository
    from app.agent.sessions import delete_session
    from app.core.database import get_db, get_session_factory
    from app.core.models import Base
    from app.main import create_app

    db_file = tmp_path / "test_chat_hist.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    app = create_app(enable_mcp=False)

    def override_get_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_factory] = lambda: sf
    client = TestClient(app)

    try:
        tok_a = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Pune", "budget": 400},
        ).json()["token"]
        tok_b = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Pune", "budget": 400},
        ).json()["token"]
        h_a = {"Authorization": f"Bearer {tok_a}"}
        h_b = {"Authorization": f"Bearer {tok_b}"}
        user_a_id = client.get("/api/auth/me", headers=h_a).json()["id"]

        # Persist a display-only turn (simulating a chat before server restart).
        with sf() as db:
            history_repository.save_display_turn(
                db,
                session_id="sess-restart-1",
                user_id=user_a_id,
                title="Spicy veg under 400",
                user_text="spicy veg under 400",
                assistant_text="Here are 4 spicy veg options.",
                read_only=False,
                order_placed=False,
            )

        # Ensure it is NOT in RAM (simulating server restart).
        delete_session(user_a_id, "sess-restart-1")

        # User A still sees it in history; User B sees nothing and gets 404.
        list_a = client.get("/api/chat/sessions", headers=h_a).json()
        assert len(list_a) == 1
        assert list_a[0]["session_id"] == "sess-restart-1"
        assert list_a[0]["read_only"] is True
        assert list_a[0]["message_count"] == 2
        assert client.get("/api/chat/sessions", headers=h_b).json() == []
        assert client.get("/api/chat/sessions/sess-restart-1", headers=h_b).status_code == 404

        detail_a = client.get("/api/chat/sessions/sess-restart-1", headers=h_a).json()
        assert detail_a["read_only"] is True
        assert [m["role"] for m in detail_a["messages"]] == ["user", "assistant"]

        # Trying to post into that pre-restart DB session returns 409 Conflict.
        blocked = client.post(
            "/api/chat/stream",
            json={"message": "place order now", "session_id": "sess-restart-1"},
            headers=h_a,
        )
        assert blocked.status_code == 409
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.asyncio
async def test_parallel_read_only_tools_keep_order_and_writes_stay_sequential() -> None:
    import asyncio

    active_reads = 0
    max_active_reads = 0
    active_writes = 0
    max_active_writes = 0
    write_order: list[str] = []
    round_num = 0
    captured_tool_msg_ids: list[str] = []

    class _FakeLLM:
        def bind_tools(self, _specs):
            return self

        async def ainvoke(self, msgs):
            nonlocal round_num
            round_num += 1
            if round_num == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "c1", "name": "search_restaurants", "args": {"limit": 2}},
                        {"id": "c2", "name": "add_to_cart", "args": {"dish_id": "D1"}},
                        {"id": "c3", "name": "get_menu", "args": {"restaurant_id": "R1"}},
                        {"id": "c4", "name": "preview_order", "args": {}},
                        {"id": "c5", "name": "view_cart", "args": {}},
                        {"id": "c6", "name": "place_order", "args": {"confirmation_id": "conf-1"}},
                    ],
                )
            for m in msgs:
                if isinstance(m, ToolMessage):
                    captured_tool_msg_ids.append(m.tool_call_id)
            return AIMessage(content="Done checking options.")

    async def fake_mcp(name: str, args: dict):
        nonlocal active_reads, max_active_reads, active_writes, max_active_writes
        if name in {"search_restaurants", "get_menu", "view_cart", "track_order"}:
            active_reads += 1
            max_active_reads = max(max_active_reads, active_reads)
            await asyncio.sleep(0.05)
            active_reads -= 1
            if name == "search_restaurants":
                return {"ok": True, "data": {"count": 0, "restaurants": []}}
            if name == "get_menu":
                return {
                    "ok": True,
                    "data": {"restaurant": {"id": "R1", "name": "R1"}, "dishes": []},
                }
            return {"ok": True, "data": {"item_count": 0, "total_inr": 0}}
        active_writes += 1
        max_active_writes = max(max_active_writes, active_writes)
        write_order.append(name)
        await asyncio.sleep(0.02)
        active_writes -= 1
        if name == "preview_order":
            return {
                "ok": True,
                "data": {"confirmation_id": "conf-1", "total_inr": 250, "eta_minutes": 25},
            }
        return {"ok": True, "data": {"item_count": 1, "total_inr": 250}}

    emitted: list[tuple[str, dict]] = []

    async def emit(ev: str, data: dict) -> None:
        emitted.append((ev, data))

    _msgs, reply = await run_genie_turn(
        user=_dummy_user(),
        bearer_token="tok",
        history=[],
        user_text="show options and preview",
        preview_state=PendingPreviewState(),
        emit=emit,
        llm_factory=lambda: _FakeLLM(),
        mcp_caller=fake_mcp,
    )

    assert reply == "Done checking options."
    assert max_active_reads >= 2
    assert max_active_writes == 1
    assert write_order == ["add_to_cart", "preview_order"]  # place_order blocked by guard!
    assert captured_tool_msg_ids == ["c1", "c2", "c3", "c4", "c5", "c6"]
    assert any(
        ev == "tool_end" and d.get("name") == "place_order" and d.get("ok") is False
        for ev, d in emitted
    )


@pytest.mark.asyncio
async def test_max_iterations_never_replays_previous_turn_reply() -> None:
    class _LoopingToolLLM:
        def bind_tools(self, _specs):
            return self

        async def ainvoke(self, _msgs):
            return AIMessage(
                content="",
                tool_calls=[
                    {"id": "loop1", "name": "search_restaurants", "args": {"query": "xyz"}}
                ],
            )

    async def fake_mcp(_name: str, _args: dict):
        return {"ok": True, "data": {"count": 0, "restaurants": []}}

    async def emit(_ev: str, _data: dict) -> None:
        return None

    history = [
        HumanMessage(content="indian"),
        AIMessage(content="Desi Kitchen 74 - Mysore Masala Dosa"),
    ]
    _msgs, reply = await run_genie_turn(
        user=_dummy_user(),
        bearer_token="tok",
        history=history,
        user_text="no not this something like biriyani",
        preview_state=PendingPreviewState(),
        emit=emit,
        llm_factory=lambda: _LoopingToolLLM(),
        mcp_caller=fake_mcp,
    )
    assert "Mysore Masala Dosa" not in reply
    assert "could not finish" in reply.lower()
