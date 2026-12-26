"""Tests for multi-model LLM routing, retry/cooldown rules, and guard integration."""

import json
import logging
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent import graph as agent_graph
from app.agent import llm_router
from app.agent.guard import PendingPreviewState
from app.agent.llm_router import (
    FRIENDLY_BUSY_MESSAGE,
    LLMUnavailableError,
    ModelSpec,
    TurnLLMTracker,
    _messages_to_openai,
    build_model_chain,
    invoke_with_fallback,
    is_in_cooldown,
    reset_cooldowns,
    strip_reasoning_text,
)
from app.core.config import Settings
from app.modules.auth.models import User

THREE_MODEL_CHAIN = [
    ModelSpec(provider="groq", model="openai/gpt-oss-120b"),
    ModelSpec(provider="groq", model="openai/gpt-oss-20b"),
    ModelSpec(provider="cloudflare", model="@cf/zai-org/glm-4.7-flash"),
]


class _FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def _http_status_error(status: int, retry_after: str | None = None) -> httpx.HTTPStatusError:
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    req = httpx.Request("POST", "https://example.invalid/chat/completions")
    resp = httpx.Response(status, headers=headers, request=req)
    return httpx.HTTPStatusError(f"Error code: {status}", request=req, response=resp)


@pytest.fixture(autouse=True)
def _clear_model_cooldowns() -> None:
    reset_cooldowns()


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "app_env": "test",
        "database_url": "sqlite:///:memory:",
        "groq_api_key": "fake-groq",
        "llm_model": "openai/gpt-oss-120b",
        "llm_fallback_model": "openai/gpt-oss-20b",
        "gemini_api_key": "fake-gemini",
        "gemini_model": "gemini-3.1-flash-lite",
        "cloudflare_account_id": "acct123",
        "cloudflare_api_token": "fake-cf",
        "cf_model": "@cf/zai-org/glm-4.7-flash",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_build_model_chain_skips_cloudflare_when_any_var_missing() -> None:
    full = build_model_chain(_make_settings())
    assert [(s.provider, s.model) for s in full] == [
        ("groq", "openai/gpt-oss-120b"),
        ("gemini", "gemini-3.1-flash-lite"),
        ("cloudflare", "@cf/zai-org/glm-4.7-flash"),
        ("groq", "openai/gpt-oss-20b"),
    ]

    no_gem = build_model_chain(_make_settings(gemini_api_key=""))
    assert [(s.provider, s.model) for s in no_gem] == [
        ("groq", "openai/gpt-oss-120b"),
        ("cloudflare", "@cf/zai-org/glm-4.7-flash"),
        ("groq", "openai/gpt-oss-20b"),
    ]

    no_gem_model = build_model_chain(_make_settings(gemini_model=""))
    assert all(s.provider != "gemini" for s in no_gem_model)

    no_acct = build_model_chain(_make_settings(cloudflare_account_id=""))
    assert all(s.provider != "cloudflare" for s in no_acct)

    no_tok = build_model_chain(_make_settings(cloudflare_api_token=""))
    assert all(s.provider != "cloudflare" for s in no_tok)

    no_model = build_model_chain(_make_settings(cf_model=""))
    assert all(s.provider != "cloudflare" for s in no_model)


@pytest.mark.asyncio
async def test_gemini_preserves_thought_signature_and_cloudflare_omits_it() -> None:
    seen_bodies: list[tuple[str, dict[str, Any]]] = []
    sig = {"google": {"thought_signature": "sig-abc-123"}}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_bodies.append((str(request.url), json.loads(request.content.decode("utf-8"))))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_gem_1",
                                    "type": "function",
                                    "extra_content": sig,
                                    "function": {
                                        "name": "search_restaurants",
                                        "arguments": json.dumps({"query": "biryani"}),
                                    },
                                }
                            ],
                        }
                    }
                ]
            },
        )

    cfg = _make_settings(groq_api_key="")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        msg1 = await invoke_with_fallback(
            messages=[HumanMessage(content="veg biryani")],
            tool_specs=agent_graph.build_tool_specs(),
            settings=cfg,
            cf_http_client=client,
        )

    assert msg1.additional_kwargs["tool_call_extras"]["call_gem_1"] == sig

    gem_msgs = _messages_to_openai(
        [HumanMessage(content="veg biryani"), msg1], include_tool_extras=True
    )
    assert gem_msgs[1]["tool_calls"][0]["extra_content"] == sig

    cf_msgs = _messages_to_openai(
        [HumanMessage(content="veg biryani"), msg1], include_tool_extras=False
    )
    assert "extra_content" not in cf_msgs[1]["tool_calls"][0]


@pytest.mark.asyncio
async def test_gemini_is_skipped_when_history_has_unsigned_tool_calls() -> None:
    called: list[str] = []

    async def fake_invoker(spec: ModelSpec, *_args: Any) -> AIMessage:
        called.append(spec.key)
        return AIMessage(content="Answered by Cloudflare")

    unsigned_ai = AIMessage(
        content="",
        tool_calls=[{"id": "call_groq_1", "name": "search_restaurants", "args": {"query": "dosa"}}],
    )
    chain = [
        ModelSpec(provider="gemini", model="gemini-3.1-flash-lite"),
        ModelSpec(provider="cloudflare", model="@cf/zai-org/glm-4.7-flash"),
    ]
    msg = await invoke_with_fallback(
        messages=[
            HumanMessage(content="dosa"),
            unsigned_ai,
            ToolMessage(
                content='{"ok": true}',
                tool_call_id="call_groq_1",
                name="search_restaurants",
            ),
        ],
        tool_specs=agent_graph.build_tool_specs(),
        chain=chain,
        invoker=fake_invoker,
    )
    assert msg.content == "Answered by Cloudflare"
    assert called == ["cloudflare:@cf/zai-org/glm-4.7-flash"]


@pytest.mark.asyncio
async def test_429_on_groq_main_switches_to_fallback_with_no_sleep() -> None:
    clock = _FakeClock()
    sleeps: list[float] = []
    called: list[str] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)
        clock.advance(s)

    async def fake_invoker(spec: ModelSpec, *_args: Any) -> AIMessage:
        called.append(spec.key)
        if spec.model == "openai/gpt-oss-120b":
            raise _http_status_error(429, retry_after="12")
        return AIMessage(content="Hello from fallback")

    tracker = TurnLLMTracker()
    msg = await invoke_with_fallback(
        messages=[HumanMessage(content="hi")],
        tool_specs=agent_graph.build_tool_specs(),
        tracker=tracker,
        chain=THREE_MODEL_CHAIN,
        invoker=fake_invoker,
        sleep_fn=fake_sleep,
        clock_fn=clock,
    )
    assert msg.content == "Hello from fallback"
    assert called == [
        "groq:openai/gpt-oss-120b",
        "groq:openai/gpt-oss-20b",
    ]
    assert sleeps == []
    assert is_in_cooldown("groq:openai/gpt-oss-120b", now=clock()) is True
    assert tracker.last_model == "groq:openai/gpt-oss-20b"


@pytest.mark.asyncio
async def test_429_on_both_groq_models_falls_through_to_cloudflare() -> None:
    clock = _FakeClock()
    sleeps: list[float] = []
    called: list[str] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)
        clock.advance(s)

    async def fake_invoker(spec: ModelSpec, *_args: Any) -> AIMessage:
        called.append(spec.key)
        if spec.provider == "groq":
            raise _http_status_error(429, retry_after="30")
        return AIMessage(content="Hello from Cloudflare")

    msg = await invoke_with_fallback(
        messages=[HumanMessage(content="hi")],
        tool_specs=agent_graph.build_tool_specs(),
        chain=THREE_MODEL_CHAIN,
        invoker=fake_invoker,
        sleep_fn=fake_sleep,
        clock_fn=clock,
    )
    assert msg.content == "Hello from Cloudflare"
    assert called == [s.key for s in THREE_MODEL_CHAIN]
    assert sleeps == []


@pytest.mark.asyncio
async def test_5xx_retries_once_then_moves_to_next_model() -> None:
    clock = _FakeClock()
    sleeps: list[float] = []
    called: list[str] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)
        clock.advance(s)

    async def fake_invoker(spec: ModelSpec, *_args: Any) -> AIMessage:
        called.append(spec.key)
        if spec.model == "openai/gpt-oss-120b":
            raise _http_status_error(503)
        return AIMessage(content="Recovered on fallback")

    msg = await invoke_with_fallback(
        messages=[HumanMessage(content="hi")],
        tool_specs=agent_graph.build_tool_specs(),
        chain=THREE_MODEL_CHAIN,
        invoker=fake_invoker,
        sleep_fn=fake_sleep,
        clock_fn=clock,
    )
    assert msg.content == "Recovered on fallback"
    assert called == [
        "groq:openai/gpt-oss-120b",
        "groq:openai/gpt-oss-120b",
        "groq:openai/gpt-oss-20b",
    ]
    assert sleeps == [0.5]


@pytest.mark.asyncio
async def test_malformed_or_empty_reply_retries_once_then_next_model() -> None:
    called: list[str] = []

    async def fake_invoker(spec: ModelSpec, *_args: Any) -> AIMessage:
        called.append(spec.key)
        if spec.model == "openai/gpt-oss-120b":
            return AIMessage(content="   ")
        return AIMessage(content="Valid answer")

    msg = await invoke_with_fallback(
        messages=[HumanMessage(content="hi")],
        tool_specs=agent_graph.build_tool_specs(),
        chain=THREE_MODEL_CHAIN,
        invoker=fake_invoker,
    )
    assert msg.content == "Valid answer"
    assert called == [
        "groq:openai/gpt-oss-120b",
        "groq:openai/gpt-oss-120b",
        "groq:openai/gpt-oss-20b",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [400, 401, 403])
async def test_client_errors_do_not_retry_and_log_error_without_secrets(
    status_code: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    called: list[str] = []
    secret_marker = "SUPER_SECRET_SHOULD_NOT_LOG"

    async def fake_invoker(spec: ModelSpec, *_args: Any) -> AIMessage:
        called.append(spec.key)
        if spec.model == "openai/gpt-oss-120b":
            err = _http_status_error(status_code)
            err.args = (f"Error code: {status_code} {secret_marker}",)
            raise err
        return AIMessage(content="Fallback ok")

    llm_logger = logging.getLogger("app.agent.llm_router")
    prev_disabled = llm_logger.disabled
    llm_logger.disabled = False
    try:
        with caplog.at_level(logging.ERROR, logger="app.agent.llm_router"):
            msg = await invoke_with_fallback(
                messages=[HumanMessage(content="hi")],
                tool_specs=agent_graph.build_tool_specs(),
                chain=THREE_MODEL_CHAIN,
                invoker=fake_invoker,
            )
    finally:
        llm_logger.disabled = prev_disabled

    assert msg.content == "Fallback ok"
    assert called == [
        "groq:openai/gpt-oss-120b",
        "groq:openai/gpt-oss-20b",
    ]
    error_logs = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any(
        "groq:openai/gpt-oss-120b" in line and str(status_code) in line
        for line in error_logs
    )
    assert all(secret_marker not in line for line in error_logs)


@pytest.mark.asyncio
async def test_all_429_waits_once_capped_retries_once_then_raises_busy() -> None:
    clock = _FakeClock()
    sleeps: list[float] = []
    called: list[str] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)
        clock.advance(s)

    async def fake_invoker(spec: ModelSpec, *_args: Any) -> AIMessage:
        called.append(spec.key)
        raise _http_status_error(429, retry_after="45")

    tracker = TurnLLMTracker()
    with pytest.raises(LLMUnavailableError) as exc_info:
        await invoke_with_fallback(
            messages=[HumanMessage(content="hi")],
            tool_specs=agent_graph.build_tool_specs(),
            tracker=tracker,
            chain=THREE_MODEL_CHAIN,
            invoker=fake_invoker,
            sleep_fn=fake_sleep,
            clock_fn=clock,
        )

    assert str(exc_info.value) == FRIENDLY_BUSY_MESSAGE
    assert sleeps == [4.0]
    assert tracker.total_wait_seconds <= 10.0
    assert called == [s.key for s in THREE_MODEL_CHAIN] * 2


@pytest.mark.asyncio
async def test_model_in_cooldown_is_skipped_on_later_calls() -> None:
    clock = _FakeClock()
    first_calls: list[str] = []
    second_calls: list[str] = []

    async def fake_sleep(s: float) -> None:
        clock.advance(s)

    async def invoker_first(spec: ModelSpec, *_args: Any) -> AIMessage:
        first_calls.append(spec.key)
        if spec.model == "openai/gpt-oss-120b":
            raise _http_status_error(429, retry_after="20")
        return AIMessage(content="ok1")

    await invoke_with_fallback(
        messages=[HumanMessage(content="1")],
        tool_specs=agent_graph.build_tool_specs(),
        chain=THREE_MODEL_CHAIN,
        invoker=invoker_first,
        sleep_fn=fake_sleep,
        clock_fn=clock,
    )
    assert first_calls == ["groq:openai/gpt-oss-120b", "groq:openai/gpt-oss-20b"]

    clock.advance(5.0)

    async def invoker_second(spec: ModelSpec, *_args: Any) -> AIMessage:
        second_calls.append(spec.key)
        return AIMessage(content="ok2")

    await invoke_with_fallback(
        messages=[HumanMessage(content="2")],
        tool_specs=agent_graph.build_tool_specs(),
        chain=THREE_MODEL_CHAIN,
        invoker=invoker_second,
        sleep_fn=fake_sleep,
        clock_fn=clock,
    )
    assert second_calls == ["groq:openai/gpt-oss-20b"]

    # After cooldown expires (20s total), primary model is eligible again.
    clock.advance(20.0)
    third_calls: list[str] = []

    async def invoker_third(spec: ModelSpec, *_args: Any) -> AIMessage:
        third_calls.append(spec.key)
        return AIMessage(content="ok3")

    await invoke_with_fallback(
        messages=[HumanMessage(content="3")],
        tool_specs=agent_graph.build_tool_specs(),
        chain=THREE_MODEL_CHAIN,
        invoker=invoker_third,
        sleep_fn=fake_sleep,
        clock_fn=clock,
    )
    assert third_calls == ["groq:openai/gpt-oss-120b"]


@pytest.mark.asyncio
async def test_cloudflare_http_strips_reasoning_and_parses_tool_calls() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "reasoning_content": "Secret internal chain of thought",
                            "content": "<think>hidden thought</think>Let me check.",
                            "tool_calls": [
                                {
                                    "id": "call_cf_1",
                                    "type": "function",
                                    "function": {
                                        "name": "search_restaurants",
                                        "arguments": json.dumps(
                                            {"veg_only": True, "max_price": 300}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            },
        )

    cfg = _make_settings(groq_api_key="", gemini_api_key="")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        msg = await invoke_with_fallback(
            messages=[
                HumanMessage(content="spicy veg"),
                AIMessage(
                    content="<think>drop me</think>",
                    tool_calls=[{"id": "tc1", "name": "view_cart", "args": {}}],
                ),
                ToolMessage(content='{"ok": true}', tool_call_id="tc1", name="view_cart"),
            ],
            tool_specs=agent_graph.build_tool_specs(),
            settings=cfg,
            cf_http_client=client,
        )

    assert captured["url"].endswith("/accounts/acct123/ai/v1/chat/completions")
    assert msg.content == "Let me check."
    assert "Secret internal" not in msg.content
    assert "hidden thought" not in msg.content
    assert len(msg.tool_calls) == 1
    assert msg.tool_calls[0]["id"] == "call_cf_1"
    assert msg.tool_calls[0]["name"] == "search_restaurants"
    assert msg.tool_calls[0]["args"] == {"veg_only": True, "max_price": 300}
    assert strip_reasoning_text("<think>a</think>hello") == "hello"

    oa_msgs = _messages_to_openai(
        [
            AIMessage(
                content="<think>x</think>",
                tool_calls=[{"id": "t1", "name": "view_cart", "args": {}}],
            )
        ]
    )
    assert oa_msgs[0]["content"] is None
    assert oa_msgs[0]["tool_calls"][0]["function"]["name"] == "view_cart"


@pytest.mark.asyncio
async def test_place_order_from_cloudflare_model_still_blocked_by_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = User(
        id="u-test-cf",
        email="cf@twiggy.test",
        full_name="CF User",
        password_hash="x",
        diet="veg",
        allergens=["peanut"],
        city="Pune",
        default_budget=500,
    )
    preview = PendingPreviewState()
    preview.record_new_preview(
        confirmation_id="conf-123",
        total_inr=300,
        requires_extra_confirmation=False,
    )
    mcp_calls: list[tuple[str, dict[str, Any]]] = []
    emitted: list[tuple[str, dict[str, Any]]] = []
    rounds = 0

    async def fake_mcp(name: str, args: dict[str, Any]) -> dict[str, Any]:
        mcp_calls.append((name, args))
        return {"ok": True, "data": {}}

    async def fake_emit(event: str, data: dict[str, Any]) -> None:
        emitted.append((event, data))

    def cf_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal rounds
        rounds += 1
        if rounds == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_order_1",
                                        "type": "function",
                                        "function": {
                                            "name": "place_order",
                                            "arguments": json.dumps(
                                                {"confirmation_id": "conf-123"}
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Please say yes to confirm your order.",
                        }
                    }
                ]
            },
        )

    orig_invoke = llm_router.invoke_with_fallback

    async def patched_invoke(**kwargs: Any) -> AIMessage:
        async with httpx.AsyncClient(transport=httpx.MockTransport(cf_handler)) as client:
            kwargs["settings"] = _make_settings(groq_api_key="", gemini_api_key="")
            kwargs["cf_http_client"] = client
            return await orig_invoke(**kwargs)

    monkeypatch.setattr(agent_graph, "invoke_with_fallback", patched_invoke)

    _msgs, final_text = await agent_graph.run_genie_turn(
        user=user,
        bearer_token="tok",
        history=[],
        user_text="maybe add a dessert instead",
        preview_state=preview,
        emit=fake_emit,
        mcp_caller=fake_mcp,
    )

    assert mcp_calls == []
    assert any(
        ev == "tool_end" and data.get("name") == "place_order" and data.get("ok") is False
        for ev, data in emitted
    )
    assert "confirm" in final_text.lower()
