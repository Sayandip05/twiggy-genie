"""Async client wrapper that lets Genie invoke Twiggy's own remote /mcp server."""

import asyncio
import json
from contextlib import AsyncExitStack
from typing import Any

from mcp.client.session import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.core.config import get_settings


def _extract_mcp_result(result: Any) -> dict[str, Any]:
    is_error = bool(getattr(result, "is_error", False))
    structured = getattr(result, "structured_content", None)
    if structured is not None and isinstance(structured, dict):
        return {"ok": not is_error, "data": structured}

    texts: list[str] = []
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            texts.append(text)
    raw = "\n".join(texts).strip()
    if is_error:
        return {"ok": False, "error": raw or "MCP tool returned an error."}
    if raw:
        try:
            parsed = json.loads(raw)
            return {"ok": True, "data": parsed if isinstance(parsed, dict) else {"value": parsed}}
        except json.JSONDecodeError:
            return {"ok": True, "data": {"text": raw}}
    return {"ok": True, "data": {}}


class MCPSessionPool:
    """Lazy per-turn MCP client session owned by a single task for safe cancel-scope exit."""

    def __init__(self, *, bearer_token: str, mcp_url: str | None = None) -> None:
        self._url = mcp_url or get_settings().mcp_server_url
        self._headers = {"Authorization": f"Bearer {bearer_token}"}
        self._session: ClientSession | None = None
        self._init_lock = asyncio.Lock()
        self._owner_task: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()
        self._close = asyncio.Event()
        self._init_error: BaseException | None = None
        self.init_count = 0

    async def __aenter__(self) -> "MCPSessionPool":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._close.set()
        if self._owner_task is not None:
            try:
                await self._owner_task
            except BaseException:
                # Init errors were already raised to the calling task(s).
                if self._init_error is None:
                    raise
            finally:
                self._owner_task = None
                self._session = None

    async def _run_owner(self) -> None:
        """Enter and exit all anyio cancel scopes inside this single dedicated task."""
        async with AsyncExitStack() as stack:
            try:
                http_client = await stack.enter_async_context(
                    create_mcp_http_client(headers=self._headers)
                )
                read, write = await stack.enter_async_context(
                    streamable_http_client(self._url, http_client=http_client)
                )
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                self._session = session
                self.init_count += 1
            except BaseException as exc:
                self._init_error = exc
                raise
            finally:
                self._ready.set()

            await self._close.wait()

    async def _ensure_session(self) -> ClientSession:
        if self._session is not None:
            return self._session
        async with self._init_lock:
            if self._session is not None:
                return self._session
            if self._owner_task is None:
                self._ready = asyncio.Event()
                self._close = asyncio.Event()
                self._init_error = None
                self._owner_task = asyncio.create_task(self._run_owner())
            await self._ready.wait()
            if self._init_error is not None:
                raise self._init_error
            if self._session is None:
                raise RuntimeError("MCP session failed to initialize.")
            return self._session

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        session = await self._ensure_session()
        result = await session.call_tool(tool_name, arguments)
        return _extract_mcp_result(result)


async def call_mcp_tool(
    *,
    bearer_token: str,
    tool_name: str,
    arguments: dict[str, Any],
    mcp_url: str | None = None,
) -> dict[str, Any]:
    """Call one of the 8 remote MCP tools using the user's verified bearer token."""
    async with MCPSessionPool(bearer_token=bearer_token, mcp_url=mcp_url) as pool:
        return await pool.call_tool(tool_name, arguments)
