"""V21 moves `enabled_skills`, `admin_users` and `app_id` into the `bots.settings` document and turns the three columns into generated
columns the previous image can still read (RFC-009, PRD-008).

The tests run the real migration files in order, like Flyway, on a minimal `bots` table (the V1 columns these migrations touch) and a minimal
`agent_skills`. They also run the adapter's thinking update against the result, because it is JSON merge SQL a mock can't check.

Needs a throwaway Postgres: see the docstring of `test_v19_bots_settings.py` for how to start one and set MIGRATION_TEST_DB_URL. Without it
the tests are skipped. Everything happens in one transaction that is rolled back.
"""
import os
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest
from psycopg import errors
from psycopg.rows import dict_row

from bots.core.models import BotSettingsChange, ThinkingChange
from bots.infra.supabase_bots import SupabaseBotRepository

MIGRATIONS = Path(__file__).parents[2] / "src" / "migrations"
V18, V19, V20, V21 = (next(MIGRATIONS.glob(f"V{number}__*.sql")) for number in (18, 19, 20, 21))
DB_URL = os.environ.get("MIGRATION_TEST_DB_URL")

pytestmark = pytest.mark.skipif(not DB_URL, reason="needs MIGRATION_TEST_DB_URL pointing at a throwaway Postgres")

SKILLS = [("core", "01_core.md", True), ("metadata", "03_metadata.md", False), ("jobs", "04_jobs.md", False), ("formatting", "08_formatting.md", True)]


@pytest.fixture
def v20():
    """A connection with `bots` as V1 made it and V18 to V20 applied, two bots, and a filled `agent_skills`."""
    with psycopg.connect(DB_URL, row_factory=dict_row) as connection:
        connection.execute(
            "create table public.bots (id text primary key, active boolean not null default true, enabled_skills text[] not null default '{}', "
            "admin_users text[] not null default '{}', app_id text)"
        )
        for migration in (V18, V19, V20):
            connection.execute(migration.read_text())
        connection.execute("create table public.agent_skills (name text primary key, filename text not null, always boolean not null default false)")
        for name, filename, always in SKILLS:
            connection.execute("insert into public.agent_skills (name, filename, always) values (%s, %s, %s)", [name, filename, always])
        connection.execute("insert into public.bots (id, admin_users, app_id) values ('a', array['U1', 'U2'], 'A1'), ('b', '{}', null)")
        yield connection
        connection.rollback()


@pytest.fixture
def conn(v20):
    v20.execute(V21.read_text())
    return v20


def row(conn, bot_id="a"):
    return conn.execute("select * from public.bots where id = %s", [bot_id]).fetchone()


def set_settings(conn, document: str, bot_id="a"):
    conn.execute("update public.bots set settings = %s::jsonb where id = %s", [document, bot_id])


def refused(conn, statement: str, *params) -> bool:
    """Whether the statement is refused by a check constraint; a savepoint keeps the transaction usable afterwards."""
    try:
        with conn.transaction():
            conn.execute(statement, params)
    except errors.CheckViolation:
        return True
    return False


def test_every_bot_gets_every_skill_in_file_order_always_loaded_ones_included(conn):
    assert row(conn)["settings"]["skills"] == ["core", "metadata", "jobs", "formatting"]
    assert row(conn, "b")["settings"]["skills"] == ["core", "metadata", "jobs", "formatting"]


def test_admins_and_app_id_are_copied_and_a_bot_without_either_has_an_empty_list_and_no_app_key(conn):
    assert (row(conn)["settings"]["admin_users"], row(conn)["settings"]["app_id"]) == (["U1", "U2"], "A1")
    assert row(conn, "b")["settings"]["admin_users"] == [] and "app_id" not in row(conn, "b")["settings"]


def test_the_thinking_setting_made_before_is_kept(v20):
    v20.execute("""update public.bots set settings = '{"thinking": {"emoji": ":eyes:", "enabled": false}}'::jsonb where id = 'a'""")

    v20.execute(V21.read_text())

    assert row(v20)["settings"]["thinking"] == {"emoji": ":eyes:", "enabled": False}


def test_the_old_columns_read_what_the_document_holds_for_the_previous_image(conn):
    bot = row(conn)

    assert (bot["admin_users"], bot["app_id"], bot["enabled_skills"]) == (["U1", "U2"], "A1", ["core", "metadata", "jobs", "formatting"])
    assert row(conn, "b")["app_id"] is None and row(conn, "b")["admin_users"] == []


def test_a_change_made_in_the_document_is_seen_through_the_old_columns(conn):
    conn.execute("""update public.bots set settings = settings || '{"admin_users": ["U2"], "app_id": "A9", "skills": ["jobs"]}'::jsonb where id = 'a'""")

    bot = row(conn)
    assert (bot["admin_users"], bot["app_id"], bot["enabled_skills"]) == (["U2"], "A9", ["jobs"])


@pytest.mark.parametrize("column, value", [("admin_users", "{U3}"), ("app_id", "A7"), ("enabled_skills", "{jobs}")])
def test_a_write_to_an_old_column_is_refused_so_a_revocation_cannot_go_to_the_wrong_place(conn, column, value):
    before = row(conn)[column]

    with pytest.raises(errors.GeneratedAlways), conn.transaction():
        conn.execute(f"update public.bots set {column} = %s where id = 'a'", [value])

    assert row(conn)[column] == before


def test_a_new_bot_inserted_with_the_document_has_the_columns_filled(conn):
    conn.execute("""insert into public.bots (id, settings) values ('c', '{"admin_users": ["U5"], "app_id": "A5", "skills": []}')""")

    bot = row(conn, "c")
    assert (bot["admin_users"], bot["app_id"], bot["enabled_skills"]) == (["U5"], "A5", ["(none)"])


@pytest.mark.parametrize(
    "document",
    [
        '{"skills": "ALL"}', '{"skills": null}', '{"skills": 5}', '{"skills": ["jobs", 1]}', '{"skills": {"jobs": true}}',
        '{"admin_users": "U1"}', '{"admin_users": null}', '{"admin_users": [1]}', '{"admin_users": [null]}',
        '{"app_id": 5}', '{"app_id": ""}', '{"app_id": null}', '{"app_id": ["A1"]}',
    ],
    ids=lambda document: document,
)
def test_a_value_of_the_wrong_shape_is_refused(conn, document):
    assert refused(conn, "update public.bots set settings = %s::jsonb where id = 'a'", document)


@pytest.mark.parametrize(
    "document",
    ['{}', '{"skills": []}', '{"skills": ["jobs", "not-a-skill"]}', '{"admin_users": []}', '{"admin_users": ["U1"], "app_id": "A1"}', '{"other": {"x": [1, null]}}'],
    ids=lambda document: document,
)
def test_a_valid_document_is_accepted_whatever_else_it_holds(conn, document):
    assert not refused(conn, "update public.bots set settings = %s::jsonb where id = 'a'", document)


def test_a_second_active_bot_cannot_take_an_app_id_another_active_bot_has(conn):
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        conn.execute("""update public.bots set settings = settings || '{"app_id": "A1"}'::jsonb where id = 'b'""")


def test_an_inactive_bot_may_share_an_app_id(conn):
    conn.execute("update public.bots set active = false where id = 'a'")

    conn.execute("""update public.bots set settings = settings || '{"app_id": "A1"}'::jsonb where id = 'b'""")

    assert row(conn, "b")["app_id"] == "A1"


def test_bots_without_an_app_id_do_not_collide(conn):
    conn.execute("insert into public.bots (id) values ('c'), ('d')")

    assert row(conn, "c")["app_id"] is None and row(conn, "d")["app_id"] is None


def test_the_lookup_by_app_id_finds_only_the_active_bot(conn):
    found = conn.execute("select id from public.bots where settings ->> 'app_id' = 'A1' and active = true").fetchall()

    assert [bot["id"] for bot in found] == ["a"]


def test_it_refuses_to_run_when_a_bot_has_a_list_of_skills_and_changes_nothing(v20):
    v20.execute("update public.bots set enabled_skills = array['jobs'] where id = 'a'")

    with pytest.raises(psycopg.errors.RaiseException, match="non-empty enabled_skills"), v20.transaction():
        v20.execute(V21.read_text())

    assert row(v20)["settings"] == {} and row(v20)["enabled_skills"] == ["jobs"]


def test_the_previous_image_is_never_widened_by_an_empty_or_absent_skills_list(conn):
    conn.execute("""update public.bots set settings = settings || '{"skills": []}'::jsonb where id = 'a'""")
    conn.execute("""update public.bots set settings = settings - 'skills' where id = 'b'""")

    assert row(conn)["enabled_skills"] == ["(none)"] and row(conn, "b")["enabled_skills"] == ["(none)"]


def test_a_list_that_names_skills_is_what_the_previous_image_reads(conn):
    conn.execute("""update public.bots set settings = settings || '{"skills": ["jobs", "metadata"]}'::jsonb where id = 'a'""")

    assert row(conn)["enabled_skills"] == ["jobs", "metadata"]


def test_a_fresh_database_with_no_bots_and_no_skills_yet_migrates(v20):
    v20.execute("delete from public.bots")
    v20.execute("delete from public.agent_skills")

    v20.execute(V21.read_text())

    v20.execute("""insert into public.bots (id, settings) values ('c', '{"skills": [], "app_id": "A5"}')""")
    assert row(v20, "c")["app_id"] == "A5"


def test_it_refuses_to_run_when_bots_exist_and_agent_skills_is_empty(v20):
    v20.execute("delete from public.agent_skills")

    with pytest.raises(psycopg.errors.RaiseException, match="make skills-sync"), v20.transaction():
        v20.execute(V21.read_text())

    assert row(v20)["settings"] == {}


def test_it_refuses_to_run_when_two_active_bots_share_an_app_id_and_changes_nothing(v20):
    v20.execute("update public.bots set app_id = 'A1' where id = 'b'")

    with pytest.raises(errors.UniqueViolation), v20.transaction():
        v20.execute(V21.read_text())

    assert row(v20)["settings"] == {} and row(v20)["app_id"] == "A1"


def test_a_bot_with_an_empty_app_id_gets_no_app_key(v20):
    v20.execute("update public.bots set app_id = '' where id = 'b'")

    v20.execute(V21.read_text())

    assert "app_id" not in row(v20, "b")["settings"] and row(v20, "b")["app_id"] is None


# --- the statements the /new-bot and /add-skill texts give operators --------------------------------------------------------


ADD_SKILL = (
    "UPDATE bots SET settings = jsonb_set(settings, '{skills}', coalesce(settings -> 'skills', '[]'::jsonb) || '\"new-skill\"') "
    "WHERE NOT coalesce(settings -> 'skills', '[]'::jsonb) @> '\"new-skill\"'"
)


def test_the_add_skill_statement_appends_the_skill_once_and_to_a_bot_with_no_list(conn):
    conn.execute("""update public.bots set settings = settings - 'skills' where id = 'b'""")
    conn.execute(ADD_SKILL)
    conn.execute(ADD_SKILL)

    assert row(conn)["settings"]["skills"] == ["core", "metadata", "jobs", "formatting", "new-skill"]
    assert row(conn, "b")["settings"]["skills"] == ["new-skill"]


def test_the_new_bot_insert_gives_a_bot_with_no_routed_skill_and_the_give_all_skills_statement_fills_it(conn):
    conn.execute(
        "INSERT INTO bots (id, settings, active) SELECT 'c', jsonb_build_object('skills', '[]'::jsonb, 'admin_users', jsonb_build_array('U9'), 'app_id', 'A9'), true"
    )
    assert (row(conn, "c")["enabled_skills"], row(conn, "c")["admin_users"], row(conn, "c")["app_id"]) == (["(none)"], ["U9"], "A9")

    conn.execute(
        "UPDATE bots SET settings = jsonb_set(settings, '{skills}', "
        "(SELECT to_jsonb(array_agg(name ORDER BY filename)) FROM agent_skills WHERE NOT always)) WHERE id = 'c'"
    )

    assert row(conn, "c")["settings"]["skills"] == ["metadata", "jobs"]


# --- the adapter's thinking update against the real document -------------------------------------------------------------


@pytest.fixture
def repo(conn):
    @contextmanager
    def connect():
        yield conn  # the fixture owns the connection (and its rollback); the adapter's `with` must not close it

    with patch("bots.infra.supabase_bots.connect", connect):
        yield SupabaseBotRepository()


@pytest.mark.parametrize("change", [ThinkingChange(emoji=":hourglass:"), ThinkingChange(enabled=False), ThinkingChange(reset=True)], ids=["emoji", "enabled", "reset"])
def test_a_thinking_change_leaves_skills_admins_and_app_id_as_they_were(repo, conn, change):
    before = {key: row(conn)["settings"][key] for key in ("skills", "admin_users", "app_id")}

    repo.update_settings("a", BotSettingsChange(change))

    assert {key: row(conn)["settings"][key] for key in ("skills", "admin_users", "app_id")} == before


def test_a_thinking_change_returns_the_other_settings_too(repo):
    result = repo.update_settings("a", BotSettingsChange(ThinkingChange(emoji=":hourglass:")))

    assert (result.admin_users, result.app_id, "jobs" in result.skills) == (frozenset({"U1", "U2"}), "A1", True)
