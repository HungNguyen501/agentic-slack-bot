"""V19 copies the two V18 thinking columns into the `bots.settings` JSON document and rejects documents the read path can't use
(RFC-008). The adapter's update statement is run here too, against the real column, because it is JSON merge SQL a mock can't check.

V18 (already applied in real databases, so never edited) adds the two columns; V19 adds the document. The tests run them in that
order, like Flyway does, on a minimal `bots` table (only the columns these migrations touch).

It also covers the trigger that keeps the two representations in step while the previous image still runs (a change through either
image is seen by the other).

Runs the real migration files, so it needs a throwaway Postgres: set MIGRATION_TEST_DB_URL to one, e.g.
`docker run --rm -e POSTGRES_PASSWORD=pw -p 54329:5432 postgres:16-alpine` and
`MIGRATION_TEST_DB_URL=postgresql://postgres:pw@127.0.0.1:54329/postgres make test`. Without it the tests are skipped.
Everything happens in one transaction that is rolled back, and the table is created (not dropped), so a database that already has a
`bots` table makes the test error out instead of losing data.
"""
import os
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest
from psycopg import errors
from psycopg.rows import dict_row

from bots.core.errors import BotNotFoundError
from bots.core.models import BotSettings, BotSettingsChange, ThinkingAnimation, ThinkingChange
from bots.infra.supabase_bots import SupabaseBotRepository

MIGRATIONS = Path(__file__).parents[2] / "src" / "migrations"
V18 = MIGRATIONS / "V18__bots_thinking_animation.sql"
V19 = MIGRATIONS / "V19__bots_settings.sql"
DB_URL = os.environ.get("MIGRATION_TEST_DB_URL")

pytestmark = pytest.mark.skipif(not DB_URL, reason="needs MIGRATION_TEST_DB_URL pointing at a throwaway Postgres")


@pytest.fixture
def v18():
    """A connection with a minimal `bots` table and V18 applied."""
    with psycopg.connect(DB_URL, row_factory=dict_row) as connection:
        connection.execute("create table public.bots (id text primary key, active boolean not null default true)")
        connection.execute(V18.read_text())
        yield connection
        connection.rollback()


@pytest.fixture
def conn(v18):
    """A connection with V18 and then V19 applied."""
    v18.execute(V19.read_text())
    return v18


def add_bot(conn, bot_id="a", **columns):
    names = ", ".join(["id", *columns])
    marks = ", ".join(["%s"] * (1 + len(columns)))
    conn.execute(f"insert into public.bots ({names}) values ({marks})", [bot_id, *columns.values()])


def settings_of(conn, bot_id="a"):
    return conn.execute("select settings from public.bots where id = %s", [bot_id]).fetchone()["settings"]


def set_settings(conn, document: str, bot_id="a"):
    conn.execute("update public.bots set settings = %s::jsonb where id = %s", [document, bot_id])


def rejected(conn, document: str) -> bool:
    """Whether writing the document is refused by a check constraint; a savepoint keeps the transaction usable afterwards."""
    try:
        with conn.transaction():
            set_settings(conn, document)
    except errors.CheckViolation:
        return True
    return False


# --- the copy of the V18 columns -----------------------------------------------------------------------


def test_v19_copies_a_customised_bot_and_leaves_a_default_bot_empty(v18):
    add_bot(v18, "custom", thinking_emoji=":eyes:", thinking_enabled=False)
    add_bot(v18, "emoji-only", thinking_emoji=":hourglass:")
    add_bot(v18, "off-only", thinking_enabled=False)
    add_bot(v18, "plain")

    v18.execute(V19.read_text())

    assert settings_of(v18, "custom") == {"thinking": {"emoji": ":eyes:", "enabled": False}}
    assert settings_of(v18, "emoji-only") == {"thinking": {"emoji": ":hourglass:", "enabled": True}}
    assert settings_of(v18, "off-only") == {"thinking": {"emoji": ":pepe-pray:", "enabled": False}}
    assert settings_of(v18, "plain") == {}


def test_v19_leaves_the_v18_columns_in_place_for_the_previous_image(conn):
    add_bot(conn, thinking_emoji=":eyes:")

    assert conn.execute("select thinking_emoji, thinking_enabled from public.bots").fetchone() == {"thinking_emoji": ":eyes:", "thinking_enabled": True}


def test_a_bot_added_after_v19_has_an_empty_document(conn):
    add_bot(conn)

    assert settings_of(conn) == {}


# --- what the constraints refuse ------------------------------------------------------------------------


@pytest.mark.parametrize("document", ["[1]", "[]", '"text"', "5", "true", "null"], ids=["array", "empty-array", "text", "number", "bool", "json-null"])
def test_a_document_that_is_not_an_object_is_rejected(conn, document):
    add_bot(conn)

    assert rejected(conn, document)


@pytest.mark.parametrize(
    "document",
    [
        '{"thinking": []}',
        '{"thinking": "eyes"}',
        '{"thinking": null}',
        '{"thinking": {"emoji": "🙏"}}',
        '{"thinking": {"emoji": "two words"}}',
        '{"thinking": {"emoji": ":Eyes:"}}',
        '{"thinking": {"emoji": ":%s:"}}' % ("a" * 41),
        '{"thinking": {"emoji": 5}}',
        '{"thinking": {"emoji": null}}',
        '{"thinking": {"enabled": "false"}}',
        '{"thinking": {"enabled": 1}}',
        '{"thinking": {"enabled": null}}',
    ],
    ids=["array", "text", "json-null", "unicode", "words", "upper-case", "41-chars", "emoji-number", "emoji-null", "enabled-text", "enabled-number", "enabled-null"],
)
def test_a_thinking_setting_of_the_wrong_shape_or_value_is_rejected(conn, document):
    add_bot(conn)

    assert rejected(conn, document)


@pytest.mark.parametrize(
    "document",
    [
        "{}",
        '{"thinking": {}}',
        '{"thinking": {"emoji": ":eyes:"}}',
        '{"thinking": {"enabled": false}}',
        '{"thinking": {"emoji": ":%s:", "enabled": true}}' % ("a" * 40),
        '{"thinking": {"emoji": ":a+b_c-d\'e:", "future": 1}}',
        '{"future": {"x": [1, 2]}, "thinking": {"enabled": true}}',
    ],
    ids=["empty", "empty-thinking", "emoji-only", "enabled-only", "40-chars", "unknown-key-inside", "unknown-section"],
)
def test_a_valid_document_is_accepted_whatever_else_it_holds(conn, document):
    add_bot(conn)

    assert not rejected(conn, document)


def test_v18_already_refuses_an_emoji_v19_would_reject_so_the_copy_cannot_fail(v18):
    """V18's own check means no row can reach V19 with an emoji that V19 would reject, so the copy never fails on existing data."""
    with pytest.raises(errors.CheckViolation), v18.transaction():
        add_bot(v18, thinking_emoji="🙏")


# --- the adapter's update statement, on the real column -----------------------------------------------


@pytest.fixture
def repo(conn):
    @contextmanager
    def connect():
        yield conn  # the fixture owns the connection (and its rollback); the adapter's `with` must not close it

    with patch("bots.infra.supabase_bots.connect", connect):
        yield SupabaseBotRepository()


def test_changing_one_key_keeps_the_other_and_an_unknown_one(repo, conn):
    add_bot(conn)
    set_settings(conn, '{"thinking": {"enabled": false, "future": 1}, "other": {"x": 2}}')

    result = repo.update_settings("a", BotSettingsChange(ThinkingChange(emoji=":hourglass:")))

    assert result == BotSettings(ThinkingAnimation(":hourglass:", False))
    assert settings_of(conn) == {"thinking": {"emoji": ":hourglass:", "enabled": False, "future": 1}, "other": {"x": 2}}


def test_two_changes_to_different_keys_both_persist(repo, conn):
    add_bot(conn)

    repo.update_settings("a", BotSettingsChange(ThinkingChange(emoji=":eyes:")))
    repo.update_settings("a", BotSettingsChange(ThinkingChange(enabled=False)))

    assert settings_of(conn) == {"thinking": {"emoji": ":eyes:", "enabled": False}}


def test_a_change_to_a_bot_with_an_empty_document_creates_the_thinking_object(repo, conn):
    add_bot(conn)

    repo.update_settings("a", BotSettingsChange(ThinkingChange(enabled=False)))

    assert settings_of(conn) == {"thinking": {"enabled": False}}


def test_a_reset_removes_only_the_thinking_object_when_nothing_else_is_in_it(repo, conn):
    add_bot(conn)
    set_settings(conn, '{"thinking": {"emoji": ":eyes:", "enabled": false}, "other": {"x": 2}}')

    result = repo.update_settings("a", BotSettingsChange(ThinkingChange(reset=True)))

    assert result == BotSettings()
    assert settings_of(conn) == {"other": {"x": 2}}


def test_a_reset_keeps_a_key_of_the_thinking_object_this_version_does_not_know(repo, conn):
    add_bot(conn)
    set_settings(conn, '{"thinking": {"emoji": ":eyes:", "future": 1}}')

    result = repo.update_settings("a", BotSettingsChange(ThinkingChange(reset=True)))

    assert result == BotSettings()
    assert settings_of(conn) == {"thinking": {"future": 1}}


def test_a_reset_of_a_bot_with_an_empty_document_leaves_it_empty(repo, conn):
    add_bot(conn)

    assert repo.update_settings("a", BotSettingsChange(ThinkingChange(reset=True))) == BotSettings()
    assert settings_of(conn) == {}


def test_a_change_is_scoped_to_its_bot_and_only_an_active_one(repo, conn):
    add_bot(conn, "a")
    add_bot(conn, "b")
    add_bot(conn, "gone", active=False)

    repo.update_settings("a", BotSettingsChange(ThinkingChange(emoji=":eyes:")))

    assert settings_of(conn, "b") == {}
    with pytest.raises(BotNotFoundError):
        repo.update_settings("gone", BotSettingsChange(ThinkingChange(emoji=":eyes:")))
    assert settings_of(conn, "gone") == {}


def test_a_value_the_adapter_sends_always_passes_the_constraints(repo, conn):
    add_bot(conn)

    repo.update_settings("a", BotSettingsChange(ThinkingChange(emoji=":" + "a" * 40 + ":", enabled=True)))

    assert settings_of(conn)["thinking"]["enabled"] is True


# --- the trigger that keeps the V18 columns and the document in step -------------------------------------


def columns_of(conn, bot_id="a"):
    row = conn.execute("select thinking_emoji, thinking_enabled from public.bots where id = %s", [bot_id]).fetchone()
    return row["thinking_emoji"], row["thinking_enabled"]


def test_a_change_through_the_previous_image_reaches_the_document(conn):
    add_bot(conn)

    conn.execute("update public.bots set thinking_emoji = ':eyes:', thinking_enabled = false where id = 'a'")

    assert settings_of(conn) == {"thinking": {"emoji": ":eyes:", "enabled": False}}


def test_a_change_through_the_previous_image_keeps_the_other_keys_of_the_document(conn):
    add_bot(conn)
    set_settings(conn, '{"thinking": {"future": 1}, "other": {"x": 2}}')

    conn.execute("update public.bots set thinking_emoji = ':eyes:' where id = 'a'")

    assert settings_of(conn) == {"thinking": {"emoji": ":eyes:", "enabled": True, "future": 1}, "other": {"x": 2}}


def test_a_change_through_the_new_image_reaches_the_columns_for_a_rollback(conn):
    add_bot(conn)

    set_settings(conn, '{"thinking": {"emoji": ":hourglass:", "enabled": false}}')

    assert columns_of(conn) == (":hourglass:", False)


def test_removing_the_settings_puts_the_defaults_back_in_the_columns(conn):
    add_bot(conn, thinking_emoji=":eyes:", thinking_enabled=False)

    set_settings(conn, "{}")

    assert columns_of(conn) == (":pepe-pray:", True)


def test_the_adapter_update_reaches_the_columns_too(repo, conn):
    add_bot(conn)

    repo.update_settings("a", BotSettingsChange(ThinkingChange(emoji=":eyes:", enabled=False)))
    assert columns_of(conn) == (":eyes:", False)

    repo.update_settings("a", BotSettingsChange(ThinkingChange(reset=True)))
    assert columns_of(conn) == (":pepe-pray:", True)


def test_a_bot_inserted_with_the_columns_has_them_in_the_document(conn):
    add_bot(conn, thinking_emoji=":eyes:", thinking_enabled=False)

    assert settings_of(conn) == {"thinking": {"emoji": ":eyes:", "enabled": False}}


def test_a_bot_inserted_with_a_document_has_it_in_the_columns(conn):
    conn.execute("""insert into public.bots (id, settings) values ('a', '{"thinking": {"enabled": false}}')""")

    assert columns_of(conn) == (":pepe-pray:", False)


def test_a_statement_that_changes_neither_leaves_both_as_they_are(conn):
    add_bot(conn)
    set_settings(conn, '{"thinking": {"emoji": ":eyes:"}}')

    conn.execute("update public.bots set active = true where id = 'a'")

    assert settings_of(conn) == {"thinking": {"emoji": ":eyes:"}} and columns_of(conn) == (":eyes:", True)


def test_when_a_statement_changes_both_the_document_wins(conn):
    add_bot(conn)

    conn.execute("""update public.bots set thinking_emoji = ':eyes:', settings = '{"thinking": {"emoji": ":hourglass:"}}' where id = 'a'""")

    assert settings_of(conn) == {"thinking": {"emoji": ":hourglass:"}} and columns_of(conn) == (":hourglass:", True)


@pytest.mark.parametrize(
    "document",
    ['{"thinking": {"enabled": "maybe"}}', '{"thinking": {"emoji": 5}}', '{"thinking": []}', "[1]"],
    ids=["enabled-text", "emoji-number", "array", "not-object"],
)
def test_a_wrong_typed_document_is_still_refused_by_the_check_not_by_the_trigger(conn, document):
    add_bot(conn)

    assert rejected(conn, document)
