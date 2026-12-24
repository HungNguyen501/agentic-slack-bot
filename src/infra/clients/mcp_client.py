"""A short MCP session over Streamable HTTP for each operation: list the tools, or call one."""
import asyncio
from collections.abc import Awaitable, Callable

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpAuthError, McpError
from domain.mcp.models import McpTool


def _run(url: str, token: str, operation: Callable[[ClientSession], Awaitable]):
    # The SDK reports a refused request as a generic server error without the HTTP status, so the statuses are noted on the way in.
    statuses: list[int] = []

    async def note_status(response: httpx2.Response) -> None:
        statuses.append(response.status_code)

    async def session_run():
        headers = {"Authorization": f"Bearer {token}"}
        async with (
            httpx2.AsyncClient(headers=headers, timeout=McpConfigs.CALL_TIMEOUT_SECONDS, event_hooks={"response": [note_status]}) as http,
            streamable_http_client(url, http_client=http) as streams,
            # Without this the SDK lists the tools again after a call, and a failure there would look like the call's own.
            ClientSession(streams[0], streams[1], validate_tool_results=False) as session,
        ):
            await session.initialize()
            return await operation(session)

    try:
        return asyncio.run(asyncio.wait_for(session_run(), McpConfigs.CALL_TIMEOUT_SECONDS))
    except Exception as exc:
        # The SDK raises its own errors, transport errors and groups of both; only the kind of failure is passed on.
        if 401 in statuses:
            raise McpAuthError("Linear did not accept the token.") from None
        raise McpError(f"Could not reach Linear ({type(exc).__name__}).") from None


def list_tools(url: str, token: str) -> list[McpTool]:
    async def operation(session: ClientSession) -> list[McpTool]:
        tools, cursor = [], None
        while True:
            page = await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
            tools += [McpTool(t.name, t.description or "", t.input_schema) for t in page.tools]
            cursor = page.next_cursor
            if not cursor:
                return tools

    return _run(url, token, operation)


def call_tool(url: str, token: str, name: str, arguments: dict) -> tuple[str, bool]:
    """Return the text of the tool's answer and whether the tool reported an error.

    A raised McpError says in `request_sent` whether the call had gone out.
    """
    sent = False

    async def operation(session: ClientSession) -> tuple[str, bool]:
        nonlocal sent
        sent = True
        result = await session.call_tool(name, arguments)
        return "\n".join(c.text for c in result.content if c.type == "text"), bool(result.is_error)

    try:
        return _run(url, token, operation)
    except McpError as exc:
        exc.request_sent = sent
        raise
