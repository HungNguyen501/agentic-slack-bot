"""V22 drops the three compatibility columns V21 left for the previous image, and the helper function they used (RFC-009, contract step).

Runs the real migration files in order, like Flyway, on a minimal `bots` table (the V1 columns these migrations touch) and a minimal
`agent_skills`. Needs a throwaway Postgres: see the docstring of `test_v19_bots_settings.py` for how to start one and set
MIGRATION_TEST_DB_URL. Without it the tests are skipped. Everything happens in one transaction that is rolled back.
"""
import os
from pathlib import Path

import psycopg
import pytest
from psycopg import errors
from psycopg.rows import dict_row

MIGRATIONS = Path(__file__).parents[2] / "src" / "infra" / "db" / "migrations"
V18, V19, V20, V21, V22 = (next(MIGRATIONS.glob(f"V{number}__*.sql")) for number in (18, 19, 20, 21, 22))
DB_URL = os.environ.get("MIGRATION_TEST_DB_URL")

pytestmark = pytest.mark.skipif(not DB_URL, reason="needs MIGRATION_TEST_DB_URL pointing at a throwaway Postgres")


@pytest.fixture
def v21():
    """A connection with `bots` as V1 made it, V18 to V21 applied, and two bots."""
    with psycopg.connect(DB_URL, row_factory=dict_row) as connection:
        connection.execute(
            "create table public.bots (id text primary key, active boolean not null default true, enabled_skills text[] not null default '{}', "
            "admin_users text[] not null default '{}', app_id text)"
        )
        for migration in (V18, V19, V20):
            connection.execute(migration.read_text())
        connection.execute("create table public.agent_skills (name text primary key, filename text not null, always boolean not null default false)")
        connection.execute("insert into public.agent_skills (name, filename, always) values ('core', '01_core.md', true), ('jobs', '04_jobs.md', false)")
        connection.execute("insert into public.bots (id, admin_users, app_id) values ('a', array['U1'], 'A1'), ('b', '{}', null)")
        connection.execute(V21.read_text())
        yield connection
        connection.rollback()


@pytest.fixture
def conn(v21):
    v21.execute(V22.read_text())
    return v21


def bots_columns(conn) -> set[str]:
    rows = conn.execute("select column_name from information_schema.columns where table_schema = 'public' and table_name = 'bots'").fetchall()
    return {row["column_name"] for row in rows}


def test_v22_drops_the_three_compatibility_columns_and_keeps_the_rest(conn):
    assert bots_columns(conn) == {"id", "active", "settings"}


def test_v22_keeps_what_the_document_holds(conn):
    settings = conn.execute("select settings from public.bots where id = 'a'").fetchone()["settings"]

    assert (settings["admin_users"], settings["app_id"], settings["skills"]) == (["U1"], "A1", ["core", "jobs"])


def test_v22_removes_the_helper_function(conn):
    functions = conn.execute("select 1 from pg_proc where proname = '_bots_settings_text_array'").fetchall()

    assert functions == []


def test_the_active_app_id_stays_unique_and_the_lookup_still_works(conn):
    found = conn.execute("select id from public.bots where settings ->> 'app_id' = 'A1' and active = true").fetchall()
    assert [bot["id"] for bot in found] == ["a"]

    with pytest.raises(errors.UniqueViolation), conn.transaction():
        conn.execute("""update public.bots set settings = settings || '{"app_id": "A1"}'::jsonb where id = 'b'""")


def test_the_checks_on_the_document_stay(conn):
    with pytest.raises(errors.CheckViolation), conn.transaction():
        conn.execute("""update public.bots set settings = '{"admin_users": "U1"}'::jsonb where id = 'a'""")


def test_a_bot_can_still_be_registered_with_the_document(conn):
    conn.execute("""insert into public.bots (id, settings) values ('c', '{"skills": [], "admin_users": ["U9"], "app_id": "A9"}')""")

    assert conn.execute("select settings ->> 'app_id' as app_id from public.bots where id = 'c'").fetchone()["app_id"] == "A9"


@pytest.mark.parametrize("column", ["enabled_skills", "admin_users", "app_id"])
def test_a_write_to_a_dropped_column_fails_loudly(conn, column):
    with pytest.raises(errors.UndefinedColumn), conn.transaction():
        conn.execute(f"update public.bots set {column} = null where id = 'a'")


def test_v22_is_safe_to_run_again(conn):
    conn.execute(V22.read_text())

    assert bots_columns(conn) == {"id", "active", "settings"}
