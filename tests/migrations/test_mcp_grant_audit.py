"""The grant, revoke and audit statements of `infra/db/mcp_grants.py` and the secret rotation of `mcp_connections.py`, run against
a real Postgres with every migration applied.

A mocked cursor accepts any text, so only this finds a statement Postgres can't run. It needs a throwaway Postgres: set
MIGRATION_TEST_DB_URL to one, whose user may create databases (see `test_v12_schedules_timezone.py`). It creates its own database,
with a stand-in for Supabase Vault and its client roles, and drops it afterwards. Without the variable the tests are skipped.
"""
import os
import re
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from domain.mcp.errors import McpError
from domain.mcp.models import McpChange, McpGrant
from infra.db import mcp_connections, mcp_grants
from shared.configs import Configs

MIGRATIONS = Path(__file__).parents[2] / "src" / "infra" / "db" / "migrations"
DB_URL = os.environ.get("MIGRATION_TEST_DB_URL")
SUPABASE_STAND_IN = """
create schema vault;
create table vault.secrets (id uuid primary key default gen_random_uuid(), name text unique, description text, secret text);
create function vault.create_secret(new_secret text, new_name text default null, new_description text default '') returns uuid language sql
  as 'insert into vault.secrets (secret, name, description) values ($1, $2, $3) returning id';
create function vault.update_secret(secret_id uuid, new_secret text) returns void language sql as 'update vault.secrets set secret = $2 where id = $1';
create view vault.decrypted_secrets as select id, name, description, secret as decrypted_secret from vault.secrets;
do $$ begin
  if not exists (select from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
end $$;
"""

pytestmark = pytest.mark.skipif(not DB_URL, reason="needs MIGRATION_TEST_DB_URL pointing at a throwaway Postgres")


@pytest.fixture
def db(monkeypatch):
    """A migrated database with one bot and one connection named `eng`, and a function that runs a query on it."""
    name = f"mcp_test_{uuid.uuid4().hex}"
    with psycopg.connect(DB_URL, autocommit=True) as admin:
        admin.execute(f"create database {name}")
    url = make_conninfo(DB_URL, dbname=name)
    monkeypatch.setattr(Configs, "SUPABASE_DB_URL", url)

    def query(sql: str, params: tuple = ()) -> list[tuple]:
        with psycopg.connect(url) as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else []

    try:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(SUPABASE_STAND_IN)
            for migration in sorted(MIGRATIONS.glob("V*.sql"), key=lambda p: int(re.match(r"V(\d+)", p.name)[1])):
                # The stand-in above takes the place of the Vault extension, which only Supabase ships.
                conn.execute(re.sub(r"(?im)^create extension[^;]*supabase_vault[^;]*;", "", migration.read_text()))
        query("insert into bots (id, bot_token_secret_id, signing_secret_secret_id) values ('bot-a', gen_random_uuid(), gen_random_uuid())")
        query(
            "insert into mcp_connections (name, auth_type, secret_id, external_workspace_id, external_workspace_name) "
            "values ('eng', 'api_key', gen_random_uuid(), 'org-1', 'Eng')"
        )
        yield query
    finally:
        with psycopg.connect(DB_URL, autocommit=True) as admin:
            admin.execute(f"drop database {name} with (force)")


def test_grant_change_and_revoke_are_each_stored_with_their_audit_row(db):
    assert mcp_grants.upsert(McpGrant("eng", "bot-a", "admins")) is True
    assert mcp_grants.upsert(McpGrant("eng", "bot-a", "channels", ("C1",), can_write=True)) is True
    assert db("select audience, channel_ids, can_write from mcp_grants") == [("channels", ["C1"], True)]
    assert mcp_grants.revoke("eng", "bot-a") is True

    assert db("select count(*) from mcp_grants") == [(0,)]
    assert db("select tool, detail from mcp_audit_log order by id") == [
        ("grant_mcp_access", "audience=admins write=false channels="),
        ("grant_mcp_access", "audience=channels write=true channels=C1"),
        ("revoke_mcp_access", "audience=channels write=true channels=C1"),
    ]


def test_a_change_that_cannot_be_audited_is_not_made(db):
    db("alter table mcp_audit_log add constraint refuse check (false)")

    with pytest.raises(McpError):
        mcp_grants.upsert(McpGrant("eng", "bot-a", "admins"))

    assert db("select count(*) from mcp_grants") == [(0,)]


def test_the_changes_of_a_thread_come_only_from_the_given_connections(db):
    ((eng,),) = db("select id::text from mcp_connections")
    # A second real connection, so that only the filter on ids can leave its row out.
    db(
        "insert into mcp_connections (name, auth_type, secret_id, external_workspace_id, external_workspace_name) "
        "values ('admin-only', 'api_key', gen_random_uuid(), 'org-1', 'Eng')"
    )
    for name in ("eng", "admin-only"):
        mcp_grants.record("bot-a", name, "U1", "C1", "1.0", "save_issue", "ok", "ENG-1")

    assert mcp_grants.changes("bot-a", "C1", "1.0", [eng], "save_.+", ("ok",), 20) == [McpChange("eng", "save_issue", "ENG-1", "ok")]

    # The same name used again for another connection does not inherit what was done through the first.
    db("delete from mcp_connections")
    ((again,),) = db(
        "insert into mcp_connections (name, auth_type, secret_id, external_workspace_id, external_workspace_name) "
        "values ('eng', 'api_key', gen_random_uuid(), 'org-2', 'Other') returning id::text"
    )
    assert mcp_grants.changes("bot-a", "C1", "1.0", [again], "save_.+", ("ok",), 20) == []


def test_the_changes_of_a_thread_do_not_include_another_channels_thread_with_the_same_timestamp(db):
    ((eng,),) = db("select id::text from mcp_connections")
    mcp_grants.record("bot-a", "eng", "U1", "C1", "1.0", "save_issue", "ok", "ENG-1")
    mcp_grants.record("bot-a", "eng", "U1", "C2", "1.0", "save_issue", "ok", "ENG-2")

    for channel, target in (("C1", "ENG-1"), ("C2", "ENG-2")):
        assert mcp_grants.changes("bot-a", channel, "1.0", [eng], "save_.+", ("ok",), 20) == [McpChange("eng", "save_issue", target, "ok")]


def test_a_rotation_never_lands_on_a_connection_that_took_over_the_name(db):
    add = (
        "insert into mcp_connections (name, auth_type, secret_id, external_workspace_id, external_workspace_name) "
        "values ('eng', 'api_key', vault.create_secret(%s), %s, 'W') returning id::text"
    )
    db("delete from mcp_connections")
    ((checked,),) = db(add, ("old-secret", "org-1"))
    db("delete from mcp_connections")
    ((replacement,),) = db(add, ("replacement-secret", "org-2"))

    assert mcp_connections.update_secret(checked, "rotated-secret") is False
    assert mcp_connections.read_secret(replacement).secret == "replacement-secret"

    assert mcp_connections.update_secret(replacement, "rotated-secret") is True
    assert mcp_connections.read_secret(replacement).secret == "rotated-secret"
