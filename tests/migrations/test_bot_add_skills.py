"""`infra/db/bots.py::add_skills` run against a real Postgres: a mocked cursor accepts any text, so only this shows the statement merges.

It needs a throwaway Postgres in MIGRATION_TEST_DB_URL (see `test_v12_schedules_timezone.py`) and is skipped without it. It only
creates a temporary `bots` table, on the connection the function is given.
"""
import os
from contextlib import contextmanager

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from infra.db import bots

DB_URL = os.environ.get("MIGRATION_TEST_DB_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="needs MIGRATION_TEST_DB_URL pointing at a throwaway Postgres")


@pytest.fixture
def db(monkeypatch):
    with psycopg.connect(DB_URL, row_factory=dict_row, autocommit=True) as conn:
        conn.execute("create temporary table bots (id text primary key, active boolean, settings jsonb not null)")

        @contextmanager
        def connect():
            yield conn

        monkeypatch.setattr(bots, "connect", connect)
        yield conn


def _settings(db, bot_id: str) -> dict:
    return db.execute("select settings from bots where id = %s", (bot_id,)).fetchone()["settings"]


def test_only_new_names_are_appended_and_the_rest_of_the_settings_is_kept(db):
    before = {"skills": ["jobs"], "admin_users": ["U1"], "other": {"a": 1}}
    db.execute("insert into bots values ('a', true, %s), ('b', true, %s)", (Jsonb(before), Jsonb({})))

    assert bots.add_skills("a", ["linear", "jobs"]) == frozenset({"jobs", "linear"})
    assert _settings(db, "a") == {**before, "skills": ["jobs", "linear"]}
    assert _settings(db, "b") == {}

    assert bots.add_skills("b", ["linear"]) == frozenset({"linear"})
    assert bots.add_skills("b", []) == frozenset({"linear"})
    assert bots.add_skills("nope", ["linear"]) is None
