"""Supabase mcp_connections table; each connection's secret is in Supabase Vault and is never selected here."""
from dataclasses import fields

import psycopg

from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection
from infra.db.connection import connect


def _columns() -> str:
    return ", ".join(f.name for f in fields(McpConnection))


def _row_to_connection(row: dict) -> McpConnection:
    return McpConnection(**{**row, "owner_bot_id": str(row["owner_bot_id"]), "scopes": tuple(row["scopes"] or ())})


def _failed(exc: psycopg.Error) -> McpError:
    # Only the error's class: a database message can quote the values of the statement, and one of them is the secret.
    return McpError(f"The database request failed ({type(exc).__name__}).")


def bot_exists(bot_id: str) -> bool:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM bots WHERE id = %s", (bot_id,))
            return cur.fetchone() is not None
    except psycopg.Error as exc:
        raise _failed(exc) from None


def get(name: str) -> McpConnection | None:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {_columns()} FROM mcp_connections WHERE name = %s", (name,))
            row = cur.fetchone()
    except psycopg.Error as exc:
        raise _failed(exc) from None
    return _row_to_connection(row) if row else None


def list_all() -> list[McpConnection]:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {_columns()} FROM mcp_connections ORDER BY name")
            return [_row_to_connection(row) for row in cur.fetchall()]
    except psycopg.Error as exc:
        raise _failed(exc) from None


def add(connection: McpConnection, secret: str) -> None:
    """Store the secret in Vault and the connection that points at it, in one statement."""
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "WITH new AS (SELECT gen_random_uuid() AS id) "
                "INSERT INTO mcp_connections (id, name, auth_type, owner_bot_id, secret_id, client_id, scopes, external_workspace_id, external_workspace_name) "
                "SELECT new.id, %(name)s, %(auth_type)s, %(owner_bot_id)s, "
                "vault.create_secret(%(secret)s, 'mcp-' || new.id, 'Credential of MCP connection ' || %(name)s::text), "
                "%(client_id)s, %(scopes)s, %(workspace_id)s, %(workspace_name)s FROM new",
                {
                    "name": connection.name,
                    "auth_type": connection.auth_type,
                    "owner_bot_id": connection.owner_bot_id,
                    "secret": secret,
                    "client_id": connection.client_id,
                    "scopes": list(connection.scopes),
                    "workspace_id": connection.external_workspace_id,
                    "workspace_name": connection.external_workspace_name,
                },
            )
    except psycopg.errors.UniqueViolation:
        raise McpError(f"A connection named {connection.name!r} already exists; use update.") from None
    except psycopg.errors.ForeignKeyViolation:
        raise McpError(f"No bot has the id {connection.owner_bot_id}.") from None
    except psycopg.Error as exc:
        raise _failed(exc) from None


def update_secret(name: str, secret: str) -> bool:
    """Replace the connection's secret and mark it active; False when there is no such connection."""
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("UPDATE mcp_connections SET status = 'active' WHERE name = %s RETURNING secret_id", (name,))
            row = cur.fetchone()
            if row:
                cur.execute("SELECT vault.update_secret(%s, %s)", (row["secret_id"], secret))
            return row is not None
    except psycopg.Error as exc:
        raise _failed(exc) from None


def delete(name: str) -> bool:
    """Delete the connection and its Vault secret in one transaction; False when there is no such connection."""
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM mcp_connections WHERE name = %s RETURNING secret_id", (name,))
            row = cur.fetchone()
            if row:
                cur.execute("DELETE FROM vault.secrets WHERE id = %s", (row["secret_id"],))
            return row is not None
    except psycopg.Error as exc:
        raise _failed(exc) from None
