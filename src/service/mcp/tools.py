"""The Linear tools a request may use, and running one. The grant is checked when the tools are offered and again on every call."""
import functools
import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from domain.mcp.configs import McpConfigs
from domain.mcp.linear.configs import LinearConfigs
from domain.mcp.errors import McpAuthError, McpError
from domain.mcp.models import McpConnection, McpGrant, McpTool
from domain.mcp.linear.policy import is_write_tool, issue_of, may_write, redact_credentials, write_refusal
from domain.mcp.policy import admits
from infra.cache import redis_mcp
from infra.clients import linear, mcp_client
from infra.db import mcp_connections, mcp_grants

log = logging.getLogger("mcp.tools")


def _admitted(bot_id: str, admin_users: frozenset[str], user_id: str, channel: str) -> dict[str, McpGrant]:
    """The grants this requester may use here, by connection name. Everything after this goes by the connection's id, so a name reused
    meanwhile is not followed."""
    return {g.connection_name: g for g in mcp_grants.for_bot(bot_id) if admits(g, user_id, channel, admin_users)}


def _access_token(connection: McpConnection, refresh: bool = False) -> str:
    """The token to call Linear with: the API key itself, or the app's access token, cached in Vault until it nears expiry."""
    if connection.auth_type == McpConfigs.CLIENT_CREDENTIALS and not refresh:
        cached = mcp_connections.read_token(connection.id)
        if cached and cached[1] - datetime.now(UTC) > timedelta(seconds=McpConfigs.TOKEN_MARGIN_SECONDS):
            return cached[0]
    # Twice: the operator may replace the secret while a token is being asked for with the old one.
    for _ in range(2):
        credential = mcp_connections.read_secret(connection.id)
        if not credential:
            raise McpError(f"The connection {connection.name!r} has no stored secret.")
        if connection.auth_type == McpConfigs.API_KEY:
            return credential.secret
        token, lifetime = linear.request_token(connection.client_id, credential.secret, connection.scopes)
        if mcp_connections.store_token(connection.id, credential.version, token, datetime.now(UTC) + timedelta(seconds=lifetime)):
            return token
    raise McpError(f"The connection {connection.name!r} changed while it was being used. Try again.")


def _with_token(connection: McpConnection, operation, repeatable: bool = True):
    """Run `operation(token)`, once more with a new token if an app's was refused. A create or edit that already went out is not
    repeatable: it may have been carried out."""
    try:
        return operation(_access_token(connection))
    except McpAuthError as exc:
        if connection.auth_type != McpConfigs.CLIENT_CREDENTIALS or (exc.request_sent and not repeatable):
            raise
        return operation(_access_token(connection, refresh=True))


def _connection(connection_id: str) -> McpConnection:
    connection = mcp_connections.get_by_id(connection_id)
    if not connection:
        raise McpError("That Linear connection was removed.")
    return connection


def _tools_of(connection_id: str) -> list[McpTool]:
    cached = redis_mcp.get_tools(connection_id)
    if cached is not None:
        return cached
    connection = _connection(connection_id)
    tools = _with_token(connection, lambda token: mcp_client.list_tools(LinearConfigs.MCP_URL, token))
    if may_write(connection):
        reads = {tool.name for tool in tools}
        try:
            every = _with_token(connection, lambda token: mcp_client.list_tools(LinearConfigs.MCP_WRITE_URL, token))
        except McpError:
            # Not cached, so the next request asks again; meanwhile the connection can still be read.
            log.warning("Could not list the write tools of MCP connection %s", connection.name, exc_info=True)
            return tools
        tools = [*tools, *(tool for tool in every if tool.name not in reads and is_write_tool(tool.name))]
    redis_mcp.set_tools(connection_id, tools)
    return tools


class OfferedTools(NamedTuple):
    """What one request was offered: the tool schemas, and the id each connection name in them stood for, which `call` holds the request to."""

    schemas: list[dict]
    connection_ids: dict[str, str]


def offered_tools(bot_id: str, admin_users: frozenset[str], user_id: str, channel: str) -> OfferedTools:
    """The tools for this requester here. A connection that can't be listed is left out: the rest of the request still runs."""
    try:
        admitted = _admitted(bot_id, admin_users, user_id, channel)
    except McpError:
        log.warning("Could not read the MCP grants of bot %s", bot_id, exc_info=True)
        return OfferedTools([], {})
    found: dict[str, tuple[McpTool, list[str]]] = {}
    connection_ids: dict[str, str] = {}
    for name, grant in admitted.items():
        try:
            tools = _tools_of(grant.connection_id)
        except McpError:
            log.warning("Could not list the tools of MCP connection %s", name, exc_info=True)
            continue
        connection_ids[name] = grant.connection_id
        for tool in tools:
            if grant.can_write or not is_write_tool(tool.name):
                found.setdefault(tool.name, (tool, []))[1].append(name)
    schemas = [_schema(tool, names) for tool, names in found.values() if McpConfigs.TOOL_NAME_RE.fullmatch(LinearConfigs.TOOL_PREFIX + tool.name)]
    return OfferedTools(schemas, connection_ids)


def _schema(tool: McpTool, connections: list[str]) -> dict:
    parameters = dict(tool.input_schema)
    argument = {"type": "string", "enum": connections, "description": "The Linear connection to use."}
    properties = parameters.get("properties", {})
    if is_write_tool(tool.name):
        properties = {name: value for name, value in properties.items() if name not in LinearConfigs.REFUSED_ARGUMENTS}
    parameters["properties"] = {**properties, McpConfigs.CONNECTION_ARGUMENT: argument}
    parameters["required"] = [*parameters.get("required", []), McpConfigs.CONNECTION_ARGUMENT]
    return {"type": "function", "name": LinearConfigs.TOOL_PREFIX + tool.name, "description": tool.description, "parameters": parameters, "strict": False}


def _target(arguments: dict, result: str = "") -> str:
    """What a change is about, such as ENG-123 or else the id it was asked for by, or empty. Only a well-formed one: it is shown to the
    model as fact later."""
    found = LinearConfigs.RESULT_ID_RE.search(result)
    if found:
        return found[1]
    named = (arguments.get(key) for key in LinearConfigs.TARGET_ARGUMENTS)
    ids = (str(value.get("id", "")) for value in named if isinstance(value, dict))
    return next((value for value in ids if LinearConfigs.UUID_RE.fullmatch(value)), "")


def _finish(record_id: int, outcome: str, target: str) -> None:
    # The change has already happened by now; a row left as `attempted` reads as "outcome unknown".
    try:
        mcp_grants.set_outcome(record_id, outcome, target)
    except McpError:
        log.warning("Could not record the outcome %s of MCP audit row %s", outcome, record_id, exc_info=True)


def _call_linear(grant: McpGrant, tool: str, arguments: dict, writes: bool) -> tuple[str, bool]:
    connection = _connection(grant.connection_id)
    # Checked here as well as when the tools were listed: that list is cached, and a grant or scope may say otherwise now.
    if writes and not (grant.can_write and may_write(connection)):
        raise McpError("This bot may only read through that Linear connection.")
    if tool not in {t.name for t in _tools_of(connection.id)}:
        raise McpError(f"Linear has no tool {tool!r}.")
    url = LinearConfigs.MCP_WRITE_URL if writes else LinearConfigs.MCP_URL
    return _with_token(connection, lambda token: mcp_client.call_tool(url, token, tool, arguments), repeatable=not writes)


def _cut(text: str) -> str:
    if len(text) <= McpConfigs.RESULT_CHAR_LIMIT:
        return text
    return f"{text[: McpConfigs.RESULT_CHAR_LIMIT]}\n[Cut at {McpConfigs.RESULT_CHAR_LIMIT} characters.]"


def call(
    bot_id: str, admin_users: frozenset[str], user_id: str, channel: str, thread_ts: str, tool_name: str, args: dict, connection_ids: Mapping[str, str]
) -> str:
    """Run one `linear__*` tool call and return the text for the model. `connection_ids` is what the request was offered."""
    tool = tool_name.removeprefix(LinearConfigs.TOOL_PREFIX)
    name = str(args.get(McpConfigs.CONNECTION_ARGUMENT))
    arguments = {k: v for k, v in args.items() if k != McpConfigs.CONNECTION_ARGUMENT}
    try:
        grant = _admitted(bot_id, admin_users, user_id, channel).get(name)
    except McpError as exc:
        return str(exc)
    if not grant or name not in connection_ids:
        return "This bot has no access to that Linear connection for this person in this channel."
    # A name can be deleted and added again for another workspace while a request runs; what was read before must not reach it.
    if grant.connection_id != connection_ids[name]:
        return "That Linear connection was replaced while this request ran, so nothing was done. Ask again in a new message."
    refusal = write_refusal(tool, arguments)
    if refusal:
        return refusal
    audit = functools.partial(mcp_grants.record, bot_id, name, user_id, channel, thread_ts, tool)
    run = _audited_write if is_write_tool(tool) else _audited_read
    return run(audit, grant, tool, arguments)


def _audited_read(audit: Callable[..., int], grant: McpGrant, tool: str, arguments: dict) -> str:
    try:
        text, is_error = _call_linear(grant, tool, arguments, writes=False)
    except McpError as exc:
        _record_read(audit, "failed")
        return str(exc)
    _record_read(audit, "error" if is_error else McpConfigs.DONE)
    return _cut(text)


def _record_read(audit: Callable[..., int], outcome: str) -> None:
    # Nothing was changed, so a failed record is logged and the answer is still given.
    try:
        audit(outcome)
    except McpError:
        log.warning("Could not record a Linear read", exc_info=True)


def _audited_write(audit: Callable[..., int], grant: McpGrant, tool: str, arguments: dict) -> str:
    """Record the change as attempted, make it, then record how it ended."""
    try:
        # Before the change, so there is none without a record: if this fails, nothing is sent.
        record_id = audit(McpConfigs.ATTEMPTED, _target(arguments))
        try:
            text, is_error = _call_linear(grant, tool, arguments, writes=True)
        except McpError as exc:
            _finish(record_id, McpConfigs.UNKNOWN if exc.request_sent else "failed", _target(arguments))
            if exc.request_sent:
                return f"{exc} The change may or may not have been made: check in Linear before trying again."
            raise
    except McpError as exc:
        return str(exc)
    _finish(record_id, "error" if is_error else McpConfigs.DONE, _target(arguments, text))
    return _cut(text)


class IssueRead(NamedTuple):
    """One issue read by code for a requester. `granted` is False when the bot has no Linear grant at all, `admitted` when none of its grants
    admits this requester here; `issue` is None in both cases and when no admitted connection finds the issue."""

    granted: bool
    admitted: bool
    issue: dict | None


def read_issue(bot_id: str, admin_users: frozenset[str], user_id: str, channel: str, thread_ts: str, identifier: str) -> IssueRead:
    """Read one issue under the same grants as the `linear__*` tools, and record the read. Keys and tokens written in it are replaced.

    Raises:
        McpError: The grants could not be read, or an admitted connection failed and none of them returned the issue.
    """
    grants = mcp_grants.for_bot(bot_id)
    admitted = [grant for grant in grants if admits(grant, user_id, channel, admin_users)]
    arguments = {
        "entities": [{"type": "Issue", "id": identifier}],
        "selectByType": {"Issue": {name: True for name in LinearConfigs.ISSUE_FIELDS}},
    }
    failure: McpError | None = None
    for grant in admitted:
        audit = functools.partial(mcp_grants.record, bot_id, grant.connection_name, user_id, channel, thread_ts, LinearConfigs.ISSUE_TOOL, target=identifier)
        try:
            issue = _issue_through(grant, arguments, audit)
        except McpError as exc:
            failure = exc
            continue
        if issue:
            return IssueRead(True, True, issue)
    if failure:
        raise failure
    return IssueRead(bool(grants), bool(admitted), None)


def _issue_through(grant: McpGrant, arguments: dict, audit: Callable[..., int]) -> dict | None:
    """Ask one connection for the issue and record how it went."""
    try:
        text, is_error = _call_linear(grant, LinearConfigs.ISSUE_TOOL, arguments, writes=False)
        if is_error:
            raise McpError("Linear did not return the issue.")
        issue = issue_of(redact_credentials(text))
    except McpError:
        _record_read(audit, "failed")
        raise
    _record_read(audit, McpConfigs.DONE if issue else "error")
    return issue


def changes_note(bot_id: str, admin_users: frozenset[str], user_id: str, channel: str, thread_ts: str) -> str:
    """The creates and edits already made from this thread, from the audit log, or empty. Built from checked names only, so it can be
    given to the model as fact; it is what keeps a retried or follow-up request from doing a change twice.

    Only changes through connections this requester may use here: a thread is shared by people whose grants differ.
    """
    try:
        connection_ids = [grant.connection_id for grant in _admitted(bot_id, admin_users, user_id, channel).values()]
        if not connection_ids:
            return ""
        made = mcp_grants.changes(
            bot_id,
            channel,
            thread_ts,
            connection_ids,
            LinearConfigs.WRITE_TOOL_RE.pattern,
            (McpConfigs.DONE, McpConfigs.UNKNOWN, McpConfigs.ATTEMPTED),
            McpConfigs.CHANGES_LIMIT,
        )
    except McpError:
        log.warning("Could not read the Linear changes of thread %s", thread_ts, exc_info=True)
        return ""
    if not made:
        return ""
    lines = [
        f"- {c.tool} {c.target or '(issue not known)'} via {c.connection_name}: {'done' if c.outcome == McpConfigs.DONE else 'may have been made'}" for c in made
    ]
    return "Linear changes already made from this thread (do not repeat one unless asked to):\n" + "\n".join(lines)
