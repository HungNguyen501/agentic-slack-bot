"""Supabase mcp_grants and mcp_audit_log tables."""
from dataclasses import fields

import psycopg

from domain.mcp.configs import McpConfigs
from domain.mcp.errors import McpError
from domain.mcp.models import McpChange, McpGrant
from infra.db.connection import connect


def _columns() -> str:
    return ", ".join("c.name AS connection_name" if f.name == "connection_name" else f"g.{f.name}" for f in fields(McpGrant))


def _failed(exc: psycopg.Error) -> McpError:
    return McpError(f"The database request failed ({type(exc).__name__}).")


def _select(where: str, params: tuple) -> list[McpGrant]:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {_columns()} FROM mcp_grants g JOIN mcp_connections c ON c.id = g.connection_id WHERE {where} ORDER BY c.name, g.bot_id", params)
            return [McpGrant(**{**row, "connection_id": str(row["connection_id"]), "channel_ids": tuple(row["channel_ids"] or ())}) for row in cur.fetchall()]
    except psycopg.Error as exc:
        raise _failed(exc) from None


def for_bot(bot_id: str) -> list[McpGrant]:
    return _select("g.bot_id = %s", (bot_id,))


def list_all() -> list[McpGrant]:
    return _select("true", ())


def _change_and_audit(change: str, tool: str, params: dict) -> bool:
    """Run a change to the grants and record it, as one statement: there is no change without its record. `change` returns the changed grants.

    Returns False when the change matched nothing, and then nothing is recorded.
    """
    audit = (
        "INSERT INTO mcp_audit_log (bot_id, connection_name, user_id, channel, thread_ts, tool, outcome, detail) "
        f"SELECT bot_id, %(name)s, %(operator)s, '', '', '{tool}', 'ok', "
        "'audience=' || audience || ' write=' || can_write || ' channels=' || array_to_string(channel_ids, ',') FROM changed"
    )
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(f"WITH changed AS ({change}) {audit}", {**params, "operator": McpConfigs.OPERATOR})
            return cur.rowcount > 0
    except psycopg.Error as exc:
        raise _failed(exc) from None


def upsert(grant: McpGrant) -> bool:
    """Grant or change a grant on the connection of that name; False when there is no such connection."""
    change = (
        "INSERT INTO mcp_grants (connection_id, bot_id, audience, channel_ids, can_write, granted_by) "
        "SELECT id, %(bot_id)s, %(audience)s, %(channel_ids)s, %(can_write)s, %(operator)s FROM mcp_connections WHERE name = %(name)s "
        "ON CONFLICT (connection_id, bot_id) DO UPDATE SET audience = EXCLUDED.audience, channel_ids = EXCLUDED.channel_ids, "
        "can_write = EXCLUDED.can_write, "
        "granted_by = EXCLUDED.granted_by RETURNING bot_id, audience, channel_ids, can_write"
    )
    params = {"name": grant.connection_name, "bot_id": grant.bot_id, "audience": grant.audience, "channel_ids": list(grant.channel_ids), "can_write": grant.can_write}
    return _change_and_audit(change, "grant_mcp_access", params)


def revoke(connection_name: str, bot_id: str) -> bool:
    """Remove a bot's grant; False when it has none on that connection."""
    change = (
        "DELETE FROM mcp_grants g USING mcp_connections c WHERE c.id = g.connection_id AND c.name = %(name)s AND g.bot_id = %(bot_id)s "
        "RETURNING g.bot_id, g.audience, g.channel_ids, g.can_write"
    )
    return _change_and_audit(change, "revoke_mcp_access", {"name": connection_name, "bot_id": bot_id})


def record(bot_id: str, connection_name: str, user_id: str, channel: str, thread_ts: str, tool: str, outcome: str, target: str = "") -> int:
    """Add an audit row and return its id."""
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO mcp_audit_log (bot_id, connection_name, user_id, channel, thread_ts, tool, outcome, target) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (bot_id, connection_name, user_id, channel, thread_ts, tool, outcome, target),
            )
            return cur.fetchone()["id"]
    except psycopg.Error as exc:
        raise _failed(exc) from None


def set_outcome(record_id: int, outcome: str, target: str) -> None:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("UPDATE mcp_audit_log SET outcome = %s, target = %s WHERE id = %s", (outcome, target, record_id))
    except psycopg.Error as exc:
        raise _failed(exc) from None


def changes(
    bot_id: str, channel: str, thread_ts: str, connection_ids: list[str], tool_pattern: str, outcomes: tuple[str, ...], limit: int
) -> list[McpChange]:
    """The latest audited calls of a thread through the given connections whose tool matches the pattern and that ended in one of the
    outcomes, oldest first. A thread's timestamp is only unique within its channel. A row older than its connection belongs to an earlier
    one of the same name and is left out."""
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT l.connection_name, l.tool, l.target, l.outcome FROM mcp_audit_log l "
                "JOIN mcp_connections c ON c.name = l.connection_name AND l.created_at >= c.created_at "
                "WHERE l.bot_id = %s AND l.channel = %s AND l.thread_ts = %s AND c.id = ANY(%s::uuid[]) AND l.tool ~ %s AND l.outcome = ANY(%s) "
                "ORDER BY l.id DESC LIMIT %s",
                (bot_id, channel, thread_ts, connection_ids, f"^({tool_pattern})$", list(outcomes), limit),
            )
            return [McpChange(**row) for row in reversed(cur.fetchall())]
    except psycopg.Error as exc:
        raise _failed(exc) from None
