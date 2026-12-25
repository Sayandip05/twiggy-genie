"""LangGraph Genie ordering agent powered by Groq and Twiggy's 8 MCP tools.

All safety rules remain enforced in code (both inside the MCP server/services and in
the graph's tools node via check_place_order_gate). LangSmith tracing activates
automatically when LANGSMITH_TRACING=true and LANGSMITH_API_KEY is configured.
"""

import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

from app.agent.guard import PendingPreviewState, check_place_order_gate
from app.agent.llm_router import TurnLLMTracker, invoke_with_fallback
from app.agent.mcp_client import MCPSessionPool
from app.agent.prompts import build_system_prompt
from app.core.config import get_settings
from app.modules.auth.models import User

MAX_TOOL_ITERATIONS = 8
READ_ONLY_TOOLS = frozenset({"search_restaurants", "get_menu", "view_cart", "track_order"})

# Tool input schemas matching the MCP server contract.


class SearchRestaurantsArgs(BaseModel):
    city: str | None = None
    cuisine: str | None = None
    query: str | None = None
    veg_only: bool = False
    jain_only: bool = False
    max_price: int | None = None
    min_rating: float | None = None
    max_eta_minutes: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    exclude_allergens: list[str] | None = None
    open_only: bool = True
    limit: int = 10


class GetMenuArgs(BaseModel):
    restaurant_id: str
    safe_only: bool = True
    veg_only: bool = False
    jain_only: bool = False
    max_price: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None


class AddToCartArgs(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=20)
    action: Literal["add", "set", "remove"] = "add"


class EmptyArgs(BaseModel):
    pass


class PlaceOrderArgs(BaseModel):
    confirmation_id: str
    extra_confirmation: bool = False


class TrackOrderArgs(BaseModel):
    order_id: str


class CancelOrderArgs(BaseModel):
    order_id: str
    reason: str | None = None


def build_tool_specs() -> list[StructuredTool]:
    """Return the exact 8 MCP tool schemas for binding to the LLM."""

    def _noop(**_kwargs: Any) -> str:
        return ""

    return [
        StructuredTool.from_function(
            func=_noop,
            name="search_restaurants",
            description="Search open kitchens with up to 3 safe matching dishes each.",
            args_schema=SearchRestaurantsArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="get_menu",
            description="Get safe menu dishes for a restaurant_id.",
            args_schema=GetMenuArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="add_to_cart",
            description="Edit cart: add (1-20), set (0 removes), or remove. Swap = remove + add.",
            args_schema=AddToCartArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="view_cart",
            description="View current cart, server total, and ETA.",
            args_schema=EmptyArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="preview_order",
            description="Preview cart and create single-use confirmation_id.",
            args_schema=EmptyArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="place_order",
            description="Place order only after user says 'yes' (twice if > ₹2,000).",
            args_schema=PlaceOrderArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="track_order",
            description="Track order status and events.",
            args_schema=TrackOrderArgs,
        ),
        StructuredTool.from_function(
            func=_noop,
            name="cancel_order",
            description="Cancel a PLACED or ACCEPTED order.",
            args_schema=CancelOrderArgs,
        ),
    ]


def trim_history_safely(messages: list[BaseMessage], max_messages: int = 24) -> list[BaseMessage]:
    """Trim history at a HumanMessage boundary so tool calls and results are never orphaned."""
    if not messages:
        return []

    if len(messages) <= max_messages:
        candidate = messages
    else:
        start = len(messages) - max_messages
        # Walk forward to a HumanMessage so we never cut inside a tool-call sequence.
        human_idx = next(
            (i for i in range(start, len(messages)) if isinstance(messages[i], HumanMessage)),
            None,
        )
        if human_idx is None:
            # If the latest single turn exceeded max_messages, keep it whole from its HumanMessage.
            human_idx = next(
                (i for i in range(start - 1, -1, -1) if isinstance(messages[i], HumanMessage)),
                None,
            )
        candidate = messages[human_idx:] if human_idx is not None else []

    # Drop any orphaned ToolMessage whose tool_call_id wasn't declared by the prior AIMessage.
    cleaned: list[BaseMessage] = []
    valid_tool_call_ids: set[str] = set()
    for msg in candidate:
        if isinstance(msg, ToolMessage):
            if msg.tool_call_id in valid_tool_call_ids and msg.name:
                cleaned.append(msg)
            continue
        if isinstance(msg, AIMessage):
            tool_calls = getattr(msg, "tool_calls", None) or []
            valid_tool_call_ids = {
                tc["id"] for tc in tool_calls if isinstance(tc, dict) and tc.get("id")
            }
        else:
            valid_tool_call_ids = set()
        cleaned.append(msg)
    return cleaned


def _configure_langsmith_env() -> None:
    """Propagate optional LangSmith settings cleanly without failing when unset."""
    settings = get_settings()
    if settings.langsmith_tracing and settings.langsmith_api_key:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    else:
        os.environ.setdefault("LANGSMITH_TRACING", "false")


def _compact_tool_payload_for_llm(name: str, result: dict[str, Any]) -> dict[str, Any]:
    """Strip redundant fields before feeding MCP JSON back to the LLM to cut token usage."""
    if not result.get("ok"):
        return result
    data = result.get("data") or {}
    if name == "search_restaurants":
        compact_rows = [
            {
                "id": r.get("id"),
                "name": r.get("name"),
                "cuisine": r.get("cuisine"),
                "rating": r.get("rating"),
                "eta_min": r.get("eta_minutes"),
                "open": r.get("is_open"),
                "dishes": [
                    {
                        "id": d.get("id"),
                        "name": d.get("name"),
                        "price": d.get("price"),
                        "spice": d.get("spice_level"),
                        "veg": d.get("veg_type"),
                    }
                    for d in (r.get("matching_dishes") or [])[:3]
                ],
            }
            for r in (data.get("restaurants") or [])[:6]
        ]
        return {"ok": True, "data": {"count": data.get("count", 0), "restaurants": compact_rows}}
    if name == "get_menu":
        rest = data.get("restaurant") or {}
        compact_dishes = []
        for d in (data.get("dishes") or [])[:8]:
            row: dict[str, Any] = {
                "id": d.get("id"),
                "name": d.get("name"),
                "price": d.get("price"),
                "spice": d.get("spice_level"),
                "veg": d.get("veg_type"),
            }
            if d.get("jain_friendly"):
                row["jain"] = True
            if d.get("allergens"):
                row["allergens"] = d.get("allergens")
            compact_dishes.append(row)
        return {
            "ok": True,
            "data": {
                "restaurant": {"id": rest.get("id"), "name": rest.get("name")},
                "dishes": compact_dishes,
            },
        }
    return result


def _summarize_tool_result(tool_name: str, result: dict[str, Any]) -> str:
    if not result.get("ok"):
        return str(result.get("error") or "Blocked or failed.")
    data = result.get("data") or {}
    if tool_name == "search_restaurants":
        return f"Found {data.get('count', len(data.get('restaurants', [])))} restaurants"
    if tool_name == "get_menu":
        rest = data.get("restaurant") or {}
        dishes = data.get("dishes") or []
        return f"{rest.get('name', 'Menu')} · {len(dishes)} safe dishes"
    if tool_name in {"add_to_cart", "view_cart"}:
        return f"{data.get('item_count', 0)} item(s) · ₹{data.get('total_inr', 0)}"
    if tool_name == "preview_order":
        return f"Preview ₹{data.get('total_inr', 0)} · ETA {data.get('eta_minutes', '?')}m"
    if tool_name == "place_order":
        return f"Order {data.get('status', 'PLACED')} · ₹{data.get('total_inr', 0)}"
    if tool_name in {"track_order", "cancel_order"}:
        return f"Order status: {data.get('status', '?')}"
    return "Done"


class GenieGraphState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    iterations: int


MCPToolCaller = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
EventEmitter = Callable[[str, dict[str, Any]], Awaitable[None]]


def _is_rate_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "429" in msg or "rate limit" in msg or "rate_limit" in msg


async def run_genie_turn(
    *,
    user: User,
    bearer_token: str,
    history: list[BaseMessage],
    user_text: str,
    preview_state: PendingPreviewState,
    emit: EventEmitter,
    favorites_summary: str | None = None,
    order_count: int = 0,
    last_order_summary: str | None = None,
    meal_slot: str | None = None,
    llm_factory: Callable[[], Any] | None = None,
    mcp_caller: MCPToolCaller | None = None,
) -> tuple[list[BaseMessage], str]:
    """Execute one Genie LangGraph turn and emit real-time tool/card/text events."""
    _configure_langsmith_env()
    settings = get_settings()
    tool_specs = build_tool_specs()
    test_llm = llm_factory().bind_tools(tool_specs) if llm_factory is not None else None
    llm_tracker = TurnLLMTracker()

    mcp_pool = MCPSessionPool(bearer_token=bearer_token) if mcp_caller is None else None

    async def invoke_mcp(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if mcp_caller is not None:
            return await mcp_caller(name, args)
        assert mcp_pool is not None
        return await mcp_pool.call_tool(name, args)

    # Register the new user turn against any EXISTING preview BEFORE the LLM runs.
    preview_state.register_user_turn(user_text)

    async def agent_node(state: GenieGraphState) -> dict[str, Any]:
        sys_msg = SystemMessage(
            content=build_system_prompt(
                user,
                preview_state,
                favorites_summary=favorites_summary,
                order_count=order_count,
                last_order_summary=last_order_summary,
                meal_slot=meal_slot,
            )
        )
        msgs = [sys_msg, *state["messages"]]
        if test_llm is not None:
            response = await test_llm.ainvoke(msgs)
        else:
            response = await invoke_with_fallback(
                messages=msgs,
                tool_specs=tool_specs,
                tracker=llm_tracker,
                settings=settings,
            )
        if not isinstance(response, AIMessage):
            response = AIMessage(content=str(response))
        return {"messages": [response], "iterations": state["iterations"] + 1}

    async def _finalize_tool_result(
        name: str,
        call_id: str,
        result: dict[str, Any],
    ) -> ToolMessage:
        if result.get("ok"):
            data = result.get("data") or {}
            if name == "add_to_cart":
                preview_state.clear()
                await emit("cart_updated", {"cart": data})
            elif name == "view_cart":
                await emit("cart_updated", {"cart": data})
            elif name == "preview_order":
                preview_state.record_new_preview(
                    confirmation_id=data["confirmation_id"],
                    total_inr=int(data["total_inr"]),
                    requires_extra_confirmation=bool(data.get("requires_extra_confirmation")),
                )
                await emit("preview", {"preview": data})
            elif name == "place_order":
                preview_state.clear()
                await emit("order", {"order": data})
                await emit("cart_updated", {"cart": None})
            elif name in {"track_order", "cancel_order"}:
                await emit("order", {"order": data})

        await emit(
            "tool_end",
            {
                "name": name,
                "ok": bool(result.get("ok")),
                "summary": _summarize_tool_result(name, result),
            },
        )
        return ToolMessage(
            content=json.dumps(_compact_tool_payload_for_llm(name, result)),
            tool_call_id=call_id,
            name=name,
        )

    async def _safe_invoke(name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            return await invoke_mcp(name, args)
        except Exception as exc:
            return {"ok": False, "error": f"Tool execution error: {exc}"}

    async def tools_node(state: GenieGraphState) -> dict[str, Any]:
        last = state["messages"][-1]
        tool_calls = getattr(last, "tool_calls", None) or []
        ordered_messages: list[ToolMessage | None] = [None] * len(tool_calls)

        read_only_entries: list[tuple[int, str, dict[str, Any], str]] = []
        write_entries: list[tuple[int, str, dict[str, Any], str]] = []
        for idx, tc in enumerate(tool_calls):
            name = tc["name"]
            args = dict(tc.get("args") or {})
            call_id = tc.get("id") or name
            entry = (idx, name, args, call_id)
            if name in READ_ONLY_TOOLS:
                read_only_entries.append(entry)
            else:
                write_entries.append(entry)

        # Run independent read-only calls concurrently, preserving original order.
        if read_only_entries:
            for _idx, name, args, _call_id in read_only_entries:
                await emit("tool_start", {"name": name, "args": args})
            results = await asyncio.gather(
                *(_safe_invoke(name, args) for _idx, name, args, _call_id in read_only_entries)
            )
            for (idx, name, _args, call_id), result in zip(read_only_entries, results, strict=True):
                ordered_messages[idx] = await _finalize_tool_result(name, call_id, result)

        # Execute mutating / order tools strictly one at a time in original order.
        for idx, name, args, call_id in write_entries:
            await emit("tool_start", {"name": name, "args": args})

            # Block place_order unless the user explicitly approved the latest preview.
            if name == "place_order":
                gate = check_place_order_gate(
                    preview_state,
                    requested_confirmation_id=args.get("confirmation_id"),
                )
                if not gate.allowed:
                    blocked = {"ok": False, "error": gate.reason}
                    await emit(
                        "tool_end",
                        {
                            "name": name,
                            "ok": False,
                            "summary": "Blocked: waiting for user confirmation",
                        },
                    )
                    ordered_messages[idx] = ToolMessage(
                        content=json.dumps(blocked),
                        tool_call_id=call_id,
                        name=name,
                    )
                    continue
                # Derive extra_confirmation from verified user turns, not the LLM argument.
                args["extra_confirmation"] = gate.effective_extra_confirmation

            result = await _safe_invoke(name, args)
            ordered_messages[idx] = await _finalize_tool_result(name, call_id, result)

        return {"messages": [m for m in ordered_messages if m is not None]}

    def route_after_agent(state: GenieGraphState) -> str:
        last = state["messages"][-1]
        tool_calls = getattr(last, "tool_calls", None) or []
        if tool_calls and state["iterations"] < MAX_TOOL_ITERATIONS:
            return "tools"
        return END

    graph = StateGraph(GenieGraphState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tools_node)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route_after_agent, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    compiled = graph.compile()

    initial_messages = [*history, ("human", user_text)]
    try:
        if mcp_pool is not None:
            async with mcp_pool:
                final_state = await compiled.ainvoke(
                    {"messages": initial_messages, "iterations": 0},
                    config={"run_name": "genie_chat", "tags": ["twiggy-genie"]},
                )
        else:
            final_state = await compiled.ainvoke(
                {"messages": initial_messages, "iterations": 0},
                config={"run_name": "genie_chat", "tags": ["twiggy-genie"]},
            )
    finally:
        if test_llm is None:
            llm_tracker.log_turn_summary()

    updated_messages: list[BaseMessage] = final_state["messages"]
    # Only extract replies emitted AFTER the latest HumanMessage so we never replay old turns.
    last_human_idx = next(
        (
            i
            for i in range(len(updated_messages) - 1, -1, -1)
            if isinstance(updated_messages[i], HumanMessage)
        ),
        -1,
    )
    turn_messages = (
        updated_messages[last_human_idx + 1 :] if last_human_idx >= 0 else updated_messages
    )
    final_text = ""
    for msg in reversed(turn_messages):
        if isinstance(msg, AIMessage) and msg.content:
            final_text = msg.content if isinstance(msg.content, str) else str(msg.content)
            break
    if not final_text:
        final_text = (
            "I checked several options but could not finish that search. "
            "Could you try a slightly different dish name or budget?"
        )

    # Cap history length at a clean HumanMessage boundary so Groq never sees orphan tool results.
    trimmed = trim_history_safely(updated_messages, max_messages=24)
    return trimmed, final_text
