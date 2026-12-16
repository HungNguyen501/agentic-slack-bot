"""Supabase service_principals table — a pointer to the workspace's service principals, with no credential in it (RFC-011).

Every call turns a database failure into `PrincipalCacheError`: the table is a cache, and the callers carry on without it.
"""
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import datetime

import psycopg

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import PrincipalCacheError
from infra.db.connection import connect


@dataclass(frozen=True)
class CachedServicePrincipal:
    email: str
    display_name: str
    client_id: str
    databricks_id: str
    active: bool
    credentials_expire_time: datetime | None = None


def _columns() -> str:
    return ", ".join(f.name for f in fields(CachedServicePrincipal))


@contextmanager
def _cursor() -> Iterator[psycopg.Cursor]:
    """A cursor in one transaction whose queries and lock waits are bounded; a database failure of any kind is a `PrincipalCacheError`."""
    try:
        with connect(AccessControlConfigs.PRINCIPAL_CACHE_CONNECT_TIMEOUT_SECONDS) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT set_config('statement_timeout', %s, true), set_config('lock_timeout', %s, true)",
                (str(AccessControlConfigs.PRINCIPAL_CACHE_STATEMENT_TIMEOUT_MS), str(AccessControlConfigs.PRINCIPAL_CACHE_LOCK_TIMEOUT_MS)),
            )
            yield cur
    except psycopg.Error as exc:
        raise PrincipalCacheError(type(exc).__name__) from exc


def get(email: str) -> CachedServicePrincipal | None:
    """The pointer recorded for an email, or None."""
    with _cursor() as cur:
        cur.execute(f"SELECT {_columns()} FROM service_principals WHERE email = %s", (email,))
        row = cur.fetchone()
        return CachedServicePrincipal(**row) if row else None


def upsert(email: str, display_name: str, client_id: str, databricks_id: str, active: bool) -> None:
    """Record a principal the workspace has. The recorded credential expiry is kept while the Databricks id is the same and cleared when it
    changed (a deleted and recreated principal has no credentials stored yet)."""
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO service_principals (email, display_name, client_id, databricks_id, active) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (email) DO UPDATE SET display_name = EXCLUDED.display_name, client_id = EXCLUDED.client_id, "
            "credentials_expire_time = CASE WHEN service_principals.databricks_id = EXCLUDED.databricks_id "
            "THEN service_principals.credentials_expire_time ELSE NULL END, "
            "databricks_id = EXCLUDED.databricks_id, active = EXCLUDED.active",
            (email, display_name, client_id, databricks_id, active),
        )


def set_active(email: str, active: bool) -> None:
    with _cursor() as cur:
        cur.execute("UPDATE service_principals SET active = %s WHERE email = %s", (active, email))


def set_credentials_expire_time(email: str, databricks_id: str, expire_time: datetime | None) -> None:
    """Record when the secret just stored for this principal expires (a row of another Databricks id is left alone)."""
    with _cursor() as cur:
        cur.execute(
            "UPDATE service_principals SET credentials_expire_time = %s WHERE email = %s AND databricks_id = %s",
            (expire_time, email, databricks_id),
        )


def delete(email: str) -> None:
    with _cursor() as cur:
        cur.execute("DELETE FROM service_principals WHERE email = %s", (email,))
