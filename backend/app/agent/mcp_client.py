"""Async client wrapper that lets Genie invoke Twiggy's own remote /mcp server."""

import json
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


async def call_mcp_tool(
    *,
    bearer_token: str,
    tool_name: str,
    arguments: dict[str, Any],
    mcp_url: str | None = None,
) -> dict[str, Any]:
    """Call one of the 8 remote MCP tools using the user's verified bearer token."""
    url = mcp_url or get_settings().mcp_server_url
    headers = {"Authorization": f"Bearer {bearer_token}"}
    async with (
        create_mcp_http_client(headers=headers) as http_client,
        streamable_http_client(url, http_client=http_client) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        result = await session.call_tool(tool_name, arguments)
        return _extract_mcp_result(result)
