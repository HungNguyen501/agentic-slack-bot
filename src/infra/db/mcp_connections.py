"""Supabase mcp_connections table; each connection's secret is in Supabase Vault and is never selected here."""
from dataclasses import fields
from datetime import datetime

import psycopg

from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection
from infra.db.connection import connect


def _columns() -> str:
    return ", ".join(f.name for f in fields(McpConnection))


def _row_to_connection(row: dict) -> McpConnection:
    return McpConnection(**{**row, "scopes": tuple(row["scopes"] or ())})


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


def _delete_vault_secrets(cur, *ids) -> None:
    for secret_id in ids:
        if secret_id:
            cur.execute("DELETE FROM vault.secrets WHERE id = %s", (secret_id,))


def update_secret(name: str, secret: str) -> bool:
    """Replace the connection's secret, drop the token obtained with the old one and mark it active; False when there is no such connection."""
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT secret_id, token_secret_id FROM mcp_connections WHERE name = %s FOR UPDATE", (name,))
            row = cur.fetchone()
            if row:
                cur.execute("UPDATE mcp_connections SET status = 'active', token_secret_id = NULL, token_expires_at = NULL WHERE name = %s", (name,))
                cur.execute("SELECT vault.update_secret(%s, %s)", (row["secret_id"], secret))
                _delete_vault_secrets(cur, row["token_secret_id"])
            return row is not None
    except psycopg.Error as exc:
        raise _failed(exc) from None


def delete(name: str) -> bool:
    """Delete the connection (its grants go with it) and its Vault secrets in one transaction; False when there is no such connection."""
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM mcp_connections WHERE name = %s RETURNING secret_id, token_secret_id", (name,))
            row = cur.fetchone()
            if row:
                _delete_vault_secrets(cur, row["secret_id"], row["token_secret_id"])
            return row is not None
    except psycopg.Error as exc:
        raise _failed(exc) from None


def read_secret(name: str) -> str | None:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT s.decrypted_secret FROM mcp_connections c JOIN vault.decrypted_secrets s ON s.id = c.secret_id WHERE c.name = %s", (name,)
            )
            row = cur.fetchone()
    except psycopg.Error as exc:
        raise _failed(exc) from None
    return row["decrypted_secret"] if row else None


def read_token(name: str) -> tuple[str, datetime] | None:
    """The cached access token and when it expires, or None when none is stored."""
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT s.decrypted_secret, c.token_expires_at FROM mcp_connections c "
                "JOIN vault.decrypted_secrets s ON s.id = c.token_secret_id WHERE c.name = %s",
                (name,),
            )
            row = cur.fetchone()
    except psycopg.Error as exc:
        raise _failed(exc) from None
    return (row["decrypted_secret"], row["token_expires_at"]) if row and row["token_expires_at"] else None


def store_token(name: str, token: str, expires_at: datetime) -> None:
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT id, token_secret_id FROM mcp_connections WHERE name = %s FOR UPDATE", (name,))
            row = cur.fetchone()
            if not row:
                return
            if row["token_secret_id"]:
                cur.execute("SELECT vault.update_secret(%s, %s)", (row["token_secret_id"], token))
                cur.execute("UPDATE mcp_connections SET token_expires_at = %s WHERE id = %s", (expires_at, row["id"]))
            else:
                cur.execute(
                    "UPDATE mcp_connections SET token_secret_id = vault.create_secret(%s, 'mcp-token-' || id), token_expires_at = %s WHERE id = %s",
                    (token, expires_at, row["id"]),
                )
    except psycopg.Error as exc:
        raise _failed(exc) from None
