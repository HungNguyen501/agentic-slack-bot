"""Supabase mcp_grants and mcp_audit_log tables."""
from dataclasses import fields

import psycopg

from domain.mcp.errors import McpError
from domain.mcp.models import McpGrant
from infra.db.connection import connect


def _columns() -> str:
    return ", ".join("c.name AS connection_name" if f.name == "connection_name" else f"g.{f.name}" for f in fields(McpGrant))


def _failed(exc: psycopg.Error) -> McpError:
    return McpError(f"The database request failed ({type(exc).__name__}).")


def _select(where: str, params: tuple) -> list[McpGrant]:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {_columns()} FROM mcp_grants g JOIN mcp_connections c ON c.id = g.connection_id WHERE {where} ORDER BY c.name, g.bot_id", params)
            return [McpGrant(**{**row, "channel_ids": tuple(row["channel_ids"] or ())}) for row in cur.fetchall()]
    except psycopg.Error as exc:
        raise _failed(exc) from None


def for_bot(bot_id: str) -> list[McpGrant]:
    return _select("g.bot_id = %s", (bot_id,))


def for_connection(connection_name: str) -> list[McpGrant]:
    return _select("c.name = %s", (connection_name,))


def upsert(grant: McpGrant, granted_by: str) -> None:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO mcp_grants (connection_id, bot_id, audience, channel_ids, granted_by) "
                "SELECT id, %(bot_id)s, %(audience)s, %(channel_ids)s, %(granted_by)s FROM mcp_connections WHERE name = %(name)s "
                "ON CONFLICT (connection_id, bot_id) DO UPDATE SET audience = EXCLUDED.audience, channel_ids = EXCLUDED.channel_ids, "
                "granted_by = EXCLUDED.granted_by",
                {
                    "name": grant.connection_name,
                    "bot_id": grant.bot_id,
                    "audience": grant.audience,
                    "channel_ids": list(grant.channel_ids),
                    "granted_by": granted_by,
                },
            )
    except psycopg.Error as exc:
        raise _failed(exc) from None


def revoke(connection_name: str, bot_id: str) -> bool:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "DELETE FROM mcp_grants g USING mcp_connections c WHERE c.id = g.connection_id AND c.name = %s AND g.bot_id = %s",
                (connection_name, bot_id),
            )
            return cur.rowcount > 0
    except psycopg.Error as exc:
        raise _failed(exc) from None


def bot_id_for_app(app_id: str) -> str | None:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT id FROM bots WHERE settings ->> 'app_id' = %s AND active", (app_id,))
            row = cur.fetchone()
    except psycopg.Error as exc:
        raise _failed(exc) from None
    return row["id"] if row else None


def record(bot_id: str, connection_name: str, user_id: str, channel: str, thread_ts: str, tool: str, outcome: str) -> None:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO mcp_audit_log (bot_id, connection_name, user_id, channel, thread_ts, tool, outcome) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (bot_id, connection_name, user_id, channel, thread_ts, tool, outcome),
            )
    except psycopg.Error as exc:
        raise _failed(exc) from None
