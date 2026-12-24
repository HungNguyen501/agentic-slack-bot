from functools import partial

import pytest

from domain.mcp.models import McpGrant
from infra.db import mcp_grants
from tests.support.db import fake_connect

connected = partial(fake_connect, "infra.db.mcp_grants.connect")


def test_a_grant_records_itself_in_the_same_statement():
    with connected(rowcount=1) as cur:
        assert mcp_grants.upsert(McpGrant("eng", "bot-b", "admins")) is True

    cur.execute.assert_called_once()
    sql, params = cur.execute.call_args.args
    assert "FROM mcp_connections WHERE name = %(name)s" in sql
    assert "INSERT INTO mcp_audit_log" in sql and "'grant_mcp_access'" in sql
    assert (params["name"], params["bot_id"], params["operator"]) == ("eng", "bot-b", "operator")


@pytest.mark.parametrize("rowcount, done", [(1, True), (0, False)])
def test_a_revoke_removes_only_that_bots_grant(rowcount, done):
    with connected(rowcount=rowcount) as cur:
        assert mcp_grants.revoke("eng", "bot-b") is done

    sql = cur.execute.call_args.args[0]
    assert "c.name = %(name)s AND g.bot_id = %(bot_id)s" in sql
    assert "'revoke_mcp_access'" in sql


def test_the_changes_of_a_thread_are_limited_to_the_given_connections():
    with connected(fetchall=[]) as cur:
        assert mcp_grants.changes("bot-a", "C1", "1.0", ["c-2"], "save_.+", ("ok",), 20) == []

    sql, params = cur.execute.call_args.args
    assert "c.id = ANY(%s::uuid[])" in sql and "l.channel = %s" in sql and "l.created_at >= c.created_at" in sql
    assert params == ("bot-a", "C1", "1.0", ["c-2"], "^(save_.+)$", ["ok"], 20)
