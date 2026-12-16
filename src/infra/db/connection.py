"""Shared Postgres/Supabase connection helper."""
import psycopg
from psycopg.rows import dict_row

from shared.configs import Configs


def connect(connect_timeout: int | None = None) -> psycopg.Connection:
    """Open a psycopg3 connection to Supabase that returns rows as dicts.

    Args:
        connect_timeout: Seconds the connection may take to open; None waits as long as the driver does. It does not limit a query.
    """
    if connect_timeout is None:
        return psycopg.connect(Configs.SUPABASE_DB_URL, row_factory=dict_row)
    return psycopg.connect(Configs.SUPABASE_DB_URL, row_factory=dict_row, connect_timeout=connect_timeout)
