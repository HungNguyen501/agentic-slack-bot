"""V20 drops the two V18 thinking columns and the V19 trigger that kept them in step with `bots.settings` (RFC-008, contract step).

Runs the real migration files in order, like Flyway, on a minimal `bots` table. Needs a throwaway Postgres: see the docstring of
`test_v19_bots_settings.py` for how to start one and set MIGRATION_TEST_DB_URL. Without it the tests are skipped. Everything happens in
one transaction that is rolled back.
"""
import os
from pathlib import Path

import psycopg
import pytest
from psycopg import errors
from psycopg.rows import dict_row

MIGRATIONS = Path(__file__).parents[2] / "src" / "infra" / "db" / "migrations"
V18 = MIGRATIONS / "V18__bots_thinking_animation.sql"
V19 = MIGRATIONS / "V19__bots_settings.sql"
V20 = MIGRATIONS / "V20__drop_bots_thinking_columns.sql"
DB_URL = os.environ.get("MIGRATION_TEST_DB_URL")

pytestmark = pytest.mark.skipif(not DB_URL, reason="needs MIGRATION_TEST_DB_URL pointing at a throwaway Postgres")


@pytest.fixture
def v19():
    """A connection with a minimal `bots` table, one customised bot, and V18 then V19 applied."""
    with psycopg.connect(DB_URL, row_factory=dict_row) as connection:
        connection.execute("create table public.bots (id text primary key, active boolean not null default true)")
        connection.execute(V18.read_text())
        connection.execute("insert into public.bots (id, thinking_emoji, thinking_enabled) values ('a', ':eyes:', false)")
        connection.execute(V19.read_text())
        yield connection
        connection.rollback()


@pytest.fixture
def conn(v19):
    v19.execute(V20.read_text())
    return v19


def bots_columns(conn) -> set[str]:
    rows = conn.execute("select column_name from information_schema.columns where table_schema = 'public' and table_name = 'bots'").fetchall()
    return {row["column_name"] for row in rows}


def test_v20_drops_the_two_thinking_columns_and_keeps_the_rest(conn):
    assert bots_columns(conn) == {"id", "active", "settings"}


def test_v20_keeps_the_value_v19_copied_into_the_document(conn):
    row = conn.execute("select settings from public.bots where id = 'a'").fetchone()

    assert row["settings"] == {"thinking": {"emoji": ":eyes:", "enabled": False}}


def test_v20_removes_the_sync_trigger_and_its_function(conn):
    triggers = conn.execute("select 1 from pg_trigger where tgname = 'bots_sync_thinking_columns'").fetchall()
    functions = conn.execute("select 1 from pg_proc where proname = '_bots_sync_thinking_columns'").fetchall()

    assert triggers == [] and functions == []


def test_a_change_to_settings_still_works_without_the_trigger(conn):
    conn.execute("""update public.bots set settings = '{"thinking": {"enabled": true}}'::jsonb where id = 'a'""")

    assert conn.execute("select settings from public.bots where id = 'a'").fetchone()["settings"] == {"thinking": {"enabled": True}}


def test_the_settings_checks_survive_v20(conn):
    with pytest.raises(errors.CheckViolation):
        conn.execute("""update public.bots set settings = '{"thinking": {"emoji": "eyes"}}'::jsonb where id = 'a'""")


def test_v20_is_safe_to_run_again(conn):
    conn.execute(V20.read_text())

    assert bots_columns(conn) == {"id", "active", "settings"}
