"""The Linear tools a request may use, and running one. The grant is checked when the tools are offered and again on every call."""
import logging
from datetime import UTC, datetime, timedelta

from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpAuthError, McpError
from domain.mcp.models import McpConnection, McpTool
from domain.mcp.policy import admits
from infra.cache import redis_mcp
from infra.clients import linear, mcp_client
from infra.db import mcp_connections, mcp_grants

log = logging.getLogger("mcp.tools")


def _admitted(bot_id: str, admin_users: frozenset[str], user_id: str, channel: str) -> list[str]:
    return [g.connection_name for g in mcp_grants.for_bot(bot_id) if admits(g, user_id, channel, admin_users)]


def _access_token(connection: McpConnection, refresh: bool = False) -> str:
    """The token to call Linear with: the API key itself, or the app's access token, cached in Vault until it nears expiry."""
    if connection.auth_type == McpConfigs.CLIENT_CREDENTIALS and not refresh:
        cached = mcp_connections.read_token(connection.name)
        if cached and cached[1] - datetime.now(UTC) > timedelta(seconds=McpConfigs.TOKEN_MARGIN_SECONDS):
            return cached[0]
    secret = mcp_connections.read_secret(connection.name)
    if not secret:
        raise McpError(f"The connection {connection.name!r} has no stored secret.")
    if connection.auth_type == McpConfigs.API_KEY:
        return secret
    token, lifetime = linear.request_token(connection.client_id, secret, connection.scopes)
    mcp_connections.store_token(connection.name, token, datetime.now(UTC) + timedelta(seconds=lifetime))
    return token


def _with_token(connection: McpConnection, operation):
    """Run `operation(token)`, once more with a new token when the server refused the cached one."""
    try:
        return operation(_access_token(connection))
    except McpAuthError:
        if connection.auth_type != McpConfigs.CLIENT_CREDENTIALS:
            raise
        return operation(_access_token(connection, refresh=True))


def _connection(name: str) -> McpConnection:
    connection = mcp_connections.get(name)
    if not connection:
        raise McpError(f"No connection named {name!r}.")
    return connection


def _tools_of(name: str) -> list[McpTool]:
    cached = redis_mcp.get_tools(name)
    if cached is not None:
        return cached
    tools = _with_token(_connection(name), lambda token: mcp_client.list_tools(McpConfigs.MCP_URL, token))
    redis_mcp.set_tools(name, tools)
    return tools


def offered_tools(bot_id: str, admin_users: frozenset[str], user_id: str, channel: str) -> list[dict]:
    """The tool schemas for this requester here. A connection that can't be listed is left out: the rest of the request still runs."""
    try:
        names = _admitted(bot_id, admin_users, user_id, channel)
    except McpError:
        log.warning("Could not read the MCP grants of bot %s", bot_id, exc_info=True)
        return []
    found: dict[str, tuple[McpTool, list[str]]] = {}
    for name in names:
        try:
            tools = _tools_of(name)
        except McpError:
            log.warning("Could not list the tools of MCP connection %s", name, exc_info=True)
            continue
        for tool in tools:
            found.setdefault(tool.name, (tool, []))[1].append(name)
    return [_schema(tool, connections) for tool, connections in found.values() if McpConfigs.TOOL_NAME_RE.fullmatch(McpConfigs.TOOL_PREFIX + tool.name)]


def _schema(tool: McpTool, connections: list[str]) -> dict:
    parameters = dict(tool.input_schema)
    argument = {"type": "string", "enum": connections, "description": "The Linear connection to use."}
    parameters["properties"] = {**parameters.get("properties", {}), McpConfigs.CONNECTION_ARGUMENT: argument}
    parameters["required"] = [*parameters.get("required", []), McpConfigs.CONNECTION_ARGUMENT]
    return {"type": "function", "name": McpConfigs.TOOL_PREFIX + tool.name, "description": tool.description, "parameters": parameters, "strict": False}


def _record(bot_id: str, name: str, user_id: str, channel: str, thread_ts: str, tool: str, outcome: str) -> None:
    # Only reads exist, so a failed record is logged and the answer is still given.
    try:
        mcp_grants.record(bot_id, name, user_id, channel, thread_ts, tool, outcome)
    except McpError:
        log.warning("Could not record the use of %s by bot %s", name, bot_id, exc_info=True)


def call(bot_id: str, admin_users: frozenset[str], user_id: str, channel: str, thread_ts: str, tool_name: str, args: dict) -> str:
    """Run one `linear__*` tool call and return the text for the model."""
    tool = tool_name.removeprefix(McpConfigs.TOOL_PREFIX)
    name = args.get(McpConfigs.CONNECTION_ARGUMENT)
    try:
        if name not in _admitted(bot_id, admin_users, user_id, channel):
            return "This bot has no access to that Linear connection for this person in this channel."
        if tool not in {t.name for t in _tools_of(name)}:
            return f"Linear has no tool {tool!r}."
        arguments = {k: v for k, v in args.items() if k != McpConfigs.CONNECTION_ARGUMENT}
        text, is_error = _with_token(_connection(name), lambda token: mcp_client.call_tool(McpConfigs.MCP_URL, token, tool, arguments))
    except McpError as exc:
        _record(bot_id, str(name), user_id, channel, thread_ts, tool, "failed")
        return str(exc)
    _record(bot_id, name, user_id, channel, thread_ts, tool, "error" if is_error else "ok")
    if len(text) > McpConfigs.RESULT_CHAR_LIMIT:
        return f"{text[: McpConfigs.RESULT_CHAR_LIMIT]}\n[Cut at {McpConfigs.RESULT_CHAR_LIMIT} characters.]"
    return text
