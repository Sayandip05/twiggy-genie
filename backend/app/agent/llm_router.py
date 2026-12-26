"""Explicit multi-model LLM router with cooldowns, retries, and reasoning stripping.

Chain per LLM call:
    Groq main -> Gemini -> Cloudflare Workers AI -> Groq fallback.

Every client uses max_retries=0 so all retry, backoff, and cooldown decisions live
strictly in this module. Never logs secrets, tokens, or Authorization headers.
"""

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import StructuredTool
from langchain_groq import ChatGroq

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

FRIENDLY_BUSY_MESSAGE = "Genie is busy, please try again in a moment."
MAX_COOLDOWN_SECONDS = 60.0
DEFAULT_COOLDOWN_SECONDS = 60.0
TRANSIENT_RETRY_DELAY_SECONDS = 0.5
ALL_429_MAX_WAIT_SECONDS = 4.0
MAX_TURN_WAIT_SECONDS = 10.0
CF_REQUEST_TIMEOUT_SECONDS = 30.0
GEMINI_REQUEST_TIMEOUT_SECONDS = 20.0
GROQ_REQUEST_TIMEOUT_SECONDS = 25.0

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*$", re.IGNORECASE | re.DOTALL)

# Shared per-model cooldown map: model_key -> monotonic timestamp until usable again.
_cooldowns: dict[str, float] = {}


def reset_cooldowns() -> None:
    """Clear all recorded model cooldowns (used by tests)."""
    _cooldowns.clear()


def is_in_cooldown(model_key: str, *, now: float | None = None) -> bool:
    cur = time.monotonic() if now is None else now
    until = _cooldowns.get(model_key)
    if until is None:
        return False
    if cur >= until:
        _cooldowns.pop(model_key, None)
        return False
    return True


def mark_cooldown(
    model_key: str,
    retry_after_seconds: float | None,
    *,
    now: float | None = None,
) -> float:
    cur = time.monotonic() if now is None else now
    raw = DEFAULT_COOLDOWN_SECONDS if retry_after_seconds is None else max(1.0, retry_after_seconds)
    duration = min(raw, MAX_COOLDOWN_SECONDS)
    _cooldowns[model_key] = cur + duration
    return duration


class LLMUnavailableError(RuntimeError):
    """Raised when every model in the chain failed and retries are exhausted."""

    def __init__(self, message: str = FRIENDLY_BUSY_MESSAGE) -> None:
        super().__init__(message)


class _MalformedResponseError(ValueError):
    """Internal error raised for empty replies or invalid tool-call payloads."""


@dataclass(frozen=True)
class ModelSpec:
    provider: str  # "groq" | "cloudflare"
    model: str

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass
class TurnLLMTracker:
    """Tracks retry-wait budget and per-turn model usage across multiple LLM rounds."""

    total_wait_seconds: float = 0.0
    total_calls: int = 0
    last_model: str | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)

    @property
    def remaining_wait_seconds(self) -> float:
        return max(0.0, MAX_TURN_WAIT_SECONDS - self.total_wait_seconds)

    def log_turn_summary(self) -> None:
        logger.info(
            "llm_turn_summary final_model=%s total_calls=%d wait_ms=%d",
            self.last_model or "none",
            self.total_calls,
            round(self.total_wait_seconds * 1000),
        )


def build_model_chain(settings: Settings | None = None) -> list[ModelSpec]:
    """Return ordered chain: Groq main -> Gemini -> Cloudflare -> Groq fallback."""
    cfg = settings or get_settings()
    chain: list[ModelSpec] = []
    if cfg.groq_api_key.strip() and cfg.llm_model.strip():
        chain.append(ModelSpec(provider="groq", model=cfg.llm_model.strip()))
    if cfg.gemini_configured:
        chain.append(ModelSpec(provider="gemini", model=cfg.gemini_model.strip()))
    if cfg.cloudflare_configured:
        chain.append(ModelSpec(provider="cloudflare", model=cfg.cf_model.strip()))
    if (
        cfg.groq_api_key.strip()
        and cfg.llm_fallback_model.strip()
        and cfg.llm_fallback_model.strip() != cfg.llm_model.strip()
    ):
        chain.append(ModelSpec(provider="groq", model=cfg.llm_fallback_model.strip()))
    return chain


def strip_reasoning_text(text: str | None) -> str:
    """Remove <think>...</think> reasoning tags so internal thoughts never reach users."""
    if not text:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _UNCLOSED_THINK_RE.sub("", cleaned)
    return cleaned.strip()


def _extract_status_code(exc: Exception) -> int | None:
    for attr in ("status_code", "http_status"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    resp = getattr(exc, "response", None)
    if resp is not None:
        sc = getattr(resp, "status_code", None)
        if isinstance(sc, int):
            return sc
    msg = str(exc)
    for code in (429, 400, 401, 403, 500, 502, 503, 504):
        if f"status code: {code}" in msg.lower() or f"error code: {code}" in msg.lower():
            return code
    return None


def _extract_retry_after(exc: Exception) -> float | None:
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else None
    if headers is not None:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is not None:
            try:
                return float(str(raw).strip())
            except ValueError:
                pass
    match = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s|m)", str(exc), re.IGNORECASE)
    if match:
        val = float(match.group(1))
        unit = match.group(2).lower()
        if unit == "ms":
            return val / 1000.0
        if unit == "m":
            return val * 60.0
        return val
    return None


def _classify_error(exc: Exception) -> tuple[str, int | None, float | None]:
    """Return (kind, status_code, retry_after_s)."""
    status = _extract_status_code(exc)
    retry_after = _extract_retry_after(exc)
    msg = str(exc).lower()

    if status == 429 or any(
        tok in msg for tok in ("rate limit", "rate_limit", "quota", "too many requests")
    ):
        return "rate_limit", status or 429, retry_after

    if status in {400, 401, 403}:
        return "client_error", status, None

    if isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
            TimeoutError,
            ConnectionError,
        ),
    ) or (status is not None and 500 <= status <= 599):
        return "transient", status, retry_after

    if isinstance(exc, _MalformedResponseError):
        return "malformed", status, None

    if any(tok in msg for tok in ("timeout", "timed out", "connection", "502", "503", "504")):
        return "transient", status, retry_after

    return "other", status, None


def _has_unsigned_tool_calls(messages: list[BaseMessage]) -> bool:
    """True when any prior AIMessage has tool_calls lacking Gemini extra_content signatures."""
    for msg in messages:
        if not isinstance(msg, AIMessage):
            continue
        raw_tcs = getattr(msg, "tool_calls", None) or []
        if not raw_tcs:
            continue
        extras_map = (getattr(msg, "additional_kwargs", None) or {}).get("tool_call_extras")
        if not isinstance(extras_map, dict):
            return True
        for tc in raw_tcs:
            if not isinstance(tc, dict) or not tc.get("name"):
                continue
            call_id = str(tc.get("id") or "")
            if call_id not in extras_map:
                return True
    return False


def _messages_to_openai(
    messages: list[BaseMessage],
    *,
    include_tool_extras: bool = False,
) -> list[dict[str, Any]]:
    """Convert LangChain message list to OpenAI Chat Completions JSON format."""
    out: list[dict[str, Any]] = []
    for msg in messages:
        if isinstance(msg, SystemMessage):
            out.append({"role": "system", "content": str(msg.content)})
        elif isinstance(msg, HumanMessage):
            out.append({"role": "user", "content": str(msg.content)})
        elif isinstance(msg, AIMessage):
            entry: dict[str, Any] = {"role": "assistant"}
            cleaned = strip_reasoning_text(str(msg.content)) if msg.content else ""
            raw_tcs = getattr(msg, "tool_calls", None) or []
            extras_map = (getattr(msg, "additional_kwargs", None) or {}).get("tool_call_extras")
            if raw_tcs:
                entry["content"] = cleaned or None
                serialized_tcs: list[dict[str, Any]] = []
                for tc in raw_tcs:
                    if not isinstance(tc, dict) or not tc.get("name"):
                        continue
                    call_id = str(tc.get("id") or f"call_{uuid.uuid4().hex[:12]}")
                    tc_entry: dict[str, Any] = {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": str(tc["name"]),
                            "arguments": json.dumps(tc.get("args") or {}),
                        },
                    }
                    # Preserve Gemini thought_signature metadata when talking back to Gemini.
                    if (
                        include_tool_extras
                        and isinstance(extras_map, dict)
                        and call_id in extras_map
                    ):
                        tc_entry["extra_content"] = extras_map[call_id]
                    serialized_tcs.append(tc_entry)
                entry["tool_calls"] = serialized_tcs
            else:
                entry["content"] = cleaned
            out.append(entry)
        elif isinstance(msg, ToolMessage):
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": str(msg.tool_call_id),
                    "name": str(msg.name or "tool"),
                    "content": str(msg.content),
                }
            )
    return out


def _compact_json_schema(obj: Any) -> Any:
    """Strip verbose Pydantic title and nullable anyOf boilerplate for LLM tool schemas."""
    if isinstance(obj, dict):
        if "anyOf" in obj and isinstance(obj["anyOf"], list):
            non_null = [x for x in obj["anyOf"] if x != {"type": "null"}]
            if len(non_null) == 1:
                merged = {k: v for k, v in obj.items() if k not in ("anyOf", "title", "default")}
                merged.update(_compact_json_schema(non_null[0]))
                return merged
        return {k: _compact_json_schema(v) for k, v in obj.items() if k != "title"}
    if isinstance(obj, list):
        return [_compact_json_schema(x) for x in obj]
    return obj


def _tools_to_openai(tool_specs: list[StructuredTool]) -> list[dict[str, Any]]:
    """Convert LangChain StructuredTools to compact OpenAI function-calling schema."""
    tools: list[dict[str, Any]] = []
    for spec in tool_specs:
        raw_schema = (
            spec.args_schema.model_json_schema()
            if spec.args_schema is not None
            else {"type": "object", "properties": {}}
        )
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": _compact_json_schema(raw_schema),
                },
            }
        )
    return tools


def _parse_and_validate_tool_calls(
    raw_tool_calls: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Validate and normalize tool calls and preserve provider extra_content by call id."""
    if not raw_tool_calls:
        return [], {}
    if not isinstance(raw_tool_calls, list):
        raise _MalformedResponseError("tool_calls is not a list")

    parsed: list[dict[str, Any]] = []
    extras: dict[str, Any] = {}
    for idx, tc in enumerate(raw_tool_calls):
        if not isinstance(tc, dict):
            raise _MalformedResponseError("tool_call entry is not an object")
        fn = tc.get("function")
        if isinstance(fn, dict):
            name = fn.get("name")
            raw_args = fn.get("arguments", "{}")
        else:
            name = tc.get("name")
            raw_args = tc.get("args", {})

        if not isinstance(name, str) or not name.strip():
            raise _MalformedResponseError("tool_call missing valid name")

        if isinstance(raw_args, str):
            raw_str = raw_args.strip() or "{}"
            try:
                args = json.loads(raw_str)
            except json.JSONDecodeError as exc:
                raise _MalformedResponseError("tool_call arguments invalid JSON") from exc
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            raise _MalformedResponseError("tool_call arguments must be object or JSON string")

        if not isinstance(args, dict):
            raise _MalformedResponseError("tool_call parsed arguments not an object")

        call_id = str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}_{idx}")
        parsed.append({"id": call_id, "name": name.strip(), "args": args})
        if tc.get("extra_content") is not None:
            extras[call_id] = tc["extra_content"]
    return parsed, extras


def _parse_openai_payload(payload: dict[str, Any], *, provider_label: str) -> AIMessage:
    """Convert an OpenAI-compatible chat completion payload (Gemini/Cloudflare) to AIMessage."""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise _MalformedResponseError(f"{provider_label} response missing choices")

    msg = choices[0].get("message")
    if not isinstance(msg, dict):
        raise _MalformedResponseError(f"{provider_label} response missing message")

    # Never pass reasoning_content / reasoning / <think> text to users.
    raw_content = msg.get("content")
    if isinstance(raw_content, list):
        raw_content = "".join(
            part.get("text", "") for part in raw_content if isinstance(part, dict)
        )
    content = strip_reasoning_text(str(raw_content) if raw_content is not None else "")

    raw_tool_calls = msg.get("tool_calls")
    # Check for invalid tool_calls cleanly; never treat reasoning as final output.
    tool_calls, extras = _parse_and_validate_tool_calls(raw_tool_calls)

    if not tool_calls and not content:
        raise _MalformedResponseError(f"{provider_label} response was empty")

    additional_kwargs: dict[str, Any] = {}
    if extras:
        additional_kwargs["tool_call_extras"] = extras
    return AIMessage(content=content, tool_calls=tool_calls, additional_kwargs=additional_kwargs)


def _parse_cloudflare_payload(payload: dict[str, Any]) -> AIMessage:
    """Convert an OpenAI-compatible Cloudflare chat completion payload to AIMessage."""
    return _parse_openai_payload(payload, provider_label="Cloudflare")


def _validate_ai_message(response: Any) -> AIMessage:
    """Normalize and validate an AIMessage from Groq or Cloudflare."""
    if not isinstance(response, AIMessage):
        text = strip_reasoning_text(str(response))
        if not text:
            raise _MalformedResponseError("LLM returned empty non-AI response")
        return AIMessage(content=text)

    # Reject LangChain invalid_tool_calls cleanly so malformed outputs trigger Rule #3.
    invalid_tcs = getattr(response, "invalid_tool_calls", None) or []
    if invalid_tcs:
        raise _MalformedResponseError("LLM returned malformed tool call(s)")

    cleaned_content = (
        strip_reasoning_text(response.content)
        if isinstance(response.content, str)
        else strip_reasoning_text(str(response.content))
    )
    raw_tcs = getattr(response, "tool_calls", None) or []
    normalized_tcs: list[dict[str, Any]] = []
    for idx, tc in enumerate(raw_tcs):
        if not isinstance(tc, dict):
            raise _MalformedResponseError("tool_call is not a dict")
        name = tc.get("name")
        args = tc.get("args")
        if not isinstance(name, str) or not name.strip():
            raise _MalformedResponseError("tool_call missing name")
        if not isinstance(args, dict):
            raise _MalformedResponseError("tool_call args must be a dict")
        normalized_tcs.append(
            {
                "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}_{idx}"),
                "name": name.strip(),
                "args": args,
            }
        )

    if not normalized_tcs and not cleaned_content:
        raise _MalformedResponseError("LLM returned empty reply")

    return AIMessage(
        content=cleaned_content,
        tool_calls=normalized_tcs,
        id=getattr(response, "id", None),
        additional_kwargs=dict(getattr(response, "additional_kwargs", None) or {}),
        response_metadata=dict(getattr(response, "response_metadata", None) or {}),
    )


async def _default_invoke_groq(
    spec: ModelSpec,
    messages: list[BaseMessage],
    tool_specs: list[StructuredTool],
    settings: Settings,
) -> AIMessage:
    llm = ChatGroq(
        model=spec.model,
        api_key=settings.groq_api_key,
        temperature=0.1,
        max_retries=0,
        timeout=GROQ_REQUEST_TIMEOUT_SECONDS,
    ).bind_tools(_tools_to_openai(tool_specs))
    resp = await llm.ainvoke(messages)
    return _validate_ai_message(resp)


async def _default_invoke_gemini(
    spec: ModelSpec,
    messages: list[BaseMessage],
    tool_specs: list[StructuredTool],
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> AIMessage:
    url = f"{settings.gemini_base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.gemini_api_key.strip()}",
        "Content-Type": "application/json",
    }
    body: dict[str, Any] = {
        "model": spec.model,
        "messages": _messages_to_openai(messages, include_tool_extras=True),
        "tools": _tools_to_openai(tool_specs),
        "tool_choice": "auto",
        "temperature": 0.1,
    }
    if http_client is not None:
        resp = await http_client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        return _parse_openai_payload(resp.json(), provider_label="Gemini")

    async with httpx.AsyncClient(timeout=GEMINI_REQUEST_TIMEOUT_SECONDS) as client:
        resp = await client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        return _parse_openai_payload(resp.json(), provider_label="Gemini")


async def _default_invoke_cloudflare(
    spec: ModelSpec,
    messages: list[BaseMessage],
    tool_specs: list[StructuredTool],
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> AIMessage:
    url = f"{settings.cloudflare_base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.cloudflare_api_token.strip()}",
        "Content-Type": "application/json",
    }
    body: dict[str, Any] = {
        "model": spec.model,
        "messages": _messages_to_openai(messages, include_tool_extras=False),
        "tools": _tools_to_openai(tool_specs),
        "tool_choice": "auto",
        "temperature": 0.1,
    }
    if http_client is not None:
        resp = await http_client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        return _parse_cloudflare_payload(resp.json())

    async with httpx.AsyncClient(timeout=CF_REQUEST_TIMEOUT_SECONDS) as client:
        resp = await client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        return _parse_cloudflare_payload(resp.json())


def _log_call(model_key: str, elapsed_ms: int, outcome: str) -> None:
    logger.info("llm_call model=%s ms=%d outcome=%s", model_key, elapsed_ms, outcome)


ModelInvoker = Callable[
    [ModelSpec, list[BaseMessage], list[StructuredTool], Settings],
    Awaitable[AIMessage],
]


async def invoke_with_fallback(
    *,
    messages: list[BaseMessage],
    tool_specs: list[StructuredTool],
    tracker: TurnLLMTracker | None = None,
    settings: Settings | None = None,
    chain: list[ModelSpec] | None = None,
    invoker: ModelInvoker | None = None,
    cf_http_client: httpx.AsyncClient | None = None,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> AIMessage:
    """Invoke the model chain with explicit cooldowns, retries, and fallback rules."""
    cfg = settings or get_settings()
    active_chain = build_model_chain(cfg) if chain is None else chain
    if not active_chain:
        logger.error("llm_chain_empty no LLM providers configured")
        raise LLMUnavailableError(FRIENDLY_BUSY_MESSAGE)

    state = tracker or TurnLLMTracker()

    async def _call_once(spec: ModelSpec) -> AIMessage:
        if invoker is not None:
            raw = await invoker(spec, messages, tool_specs, cfg)
            return _validate_ai_message(raw)
        if spec.provider == "groq":
            return await _default_invoke_groq(spec, messages, tool_specs, cfg)
        if spec.provider == "gemini":
            return await _default_invoke_gemini(
                spec, messages, tool_specs, cfg, http_client=cf_http_client
            )
        return await _default_invoke_cloudflare(
            spec, messages, tool_specs, cfg, http_client=cf_http_client
        )

    unsigned_history = _has_unsigned_tool_calls(messages)

    async def _run_pass(*, ignore_cooldown: bool) -> tuple[AIMessage | None, bool, float | None]:
        attempted = 0
        rate_limited_count = 0
        min_retry_after: float | None = None

        for spec in active_chain:
            if spec.provider == "gemini" and unsigned_history:
                _log_call(spec.key, 0, "skipped_unsigned_history")
                continue

            if not ignore_cooldown and is_in_cooldown(spec.key, now=clock_fn()):
                _log_call(spec.key, 0, "skipped_cooldown")
                rate_limited_count += 1
                continue

            attempted += 1
            retried_transient = False
            retried_malformed = False

            while True:
                t0 = clock_fn()
                try:
                    result = await _call_once(spec)
                    ms = round((clock_fn() - t0) * 1000)
                    state.total_calls += 1
                    state.last_model = spec.key
                    state.calls.append({"model": spec.key, "ms": ms, "outcome": "ok"})
                    _log_call(spec.key, ms, "ok")
                    return result, False, None
                except Exception as exc:
                    ms = round((clock_fn() - t0) * 1000)
                    state.total_calls += 1
                    kind, status, retry_after = _classify_error(exc)

                    if kind == "rate_limit":
                        cd = mark_cooldown(spec.key, retry_after, now=clock_fn())
                        rate_limited_count += 1
                        if retry_after is not None:
                            min_retry_after = (
                                retry_after
                                if min_retry_after is None
                                else min(min_retry_after, retry_after)
                            )
                        outcome = f"429_cooldown_{round(cd)}s"
                        state.calls.append({"model": spec.key, "ms": ms, "outcome": outcome})
                        _log_call(spec.key, ms, outcome)
                        break  # Immediate switch to next model, NO wait.

                    if kind == "client_error":
                        logger.error(
                            "llm_call model=%s status=%s ms=%d outcome=client_error_skip",
                            spec.key,
                            status,
                            ms,
                        )
                        state.calls.append(
                            {"model": spec.key, "ms": ms, "outcome": f"error_{status}"}
                        )
                        break  # Do not retry 400/401/403; skip to next model.

                    if kind == "transient" and not retried_transient:
                        retried_transient = True
                        delay = min(TRANSIENT_RETRY_DELAY_SECONDS, state.remaining_wait_seconds)
                        state.calls.append({"model": spec.key, "ms": ms, "outcome": "5xx_retry"})
                        _log_call(spec.key, ms, "5xx_retry")
                        if delay > 0:
                            state.total_wait_seconds += delay
                            await sleep_fn(delay)
                        continue

                    if kind == "malformed" and not retried_malformed:
                        retried_malformed = True
                        state.calls.append(
                            {"model": spec.key, "ms": ms, "outcome": "malformed_retry"}
                        )
                        _log_call(spec.key, ms, "malformed_retry")
                        continue

                    outcome = f"failed_{kind}"
                    state.calls.append({"model": spec.key, "ms": ms, "outcome": outcome})
                    _log_call(spec.key, ms, outcome)
                    break

        all_rate_limited = rate_limited_count > 0 and rate_limited_count >= len(active_chain)
        hit_all_429 = all_rate_limited or (attempted == 0 and rate_limited_count > 0)
        return None, hit_all_429, min_retry_after

    result, all_429, min_retry_after = await _run_pass(ignore_cooldown=False)
    if result is not None:
        return result

    if all_429 and state.remaining_wait_seconds > 0:
        raw_wait = ALL_429_MAX_WAIT_SECONDS if min_retry_after is None else min_retry_after
        wait_s = min(max(0.0, raw_wait), ALL_429_MAX_WAIT_SECONDS, state.remaining_wait_seconds)
        if wait_s > 0:
            logger.info("llm_all_429_wait wait_ms=%d", round(wait_s * 1000))
            state.total_wait_seconds += wait_s
            await sleep_fn(wait_s)
        result, _all_429_2, _min_2 = await _run_pass(ignore_cooldown=True)
        if result is not None:
            return result

    raise LLMUnavailableError(FRIENDLY_BUSY_MESSAGE)
