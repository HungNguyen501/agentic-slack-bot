from dataclasses import replace
from datetime import UTC, datetime
from functools import partial

import psycopg
import pytest

from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection
from infra.db import mcp_connections
from tests.support.db import fake_connect

connected = partial(fake_connect, "infra.db.mcp_connections.connect")
CONNECTION = McpConnection("eng", "api_key", "org-1", "Eng")


def test_add_puts_the_secret_in_vault():
    with connected() as cur:
        mcp_connections.add(CONNECTION, "lin_api_x")

    sql, params = cur.execute.call_args.args
    assert "vault.create_secret(%(secret)s" in sql
    assert params["secret"] == "lin_api_x"


def test_a_database_error_does_not_repeat_the_secret():
    with connected() as cur:
        cur.execute.side_effect = psycopg.DataError("bad value lin_api_x")
        with pytest.raises(McpError) as caught:
            mcp_connections.add(CONNECTION, "lin_api_x")

    assert "lin_api_x" not in str(caught.value)


def test_delete_removes_the_vault_secret():
    with connected(fetchone={"secret_id": "s-1", "token_secret_id": None}) as cur:
        assert mcp_connections.delete("eng") is True

    sql, params = cur.execute.call_args.args
    assert "DELETE FROM vault.secrets" in sql
    assert params == ("s-1",)


def test_update_secret_of_unknown_connection():
    with connected(fetchone=None) as cur:
        assert mcp_connections.update_secret("eng", "lin_api_x") is False

    assert cur.execute.call_count == 1


def test_get_maps_the_row():
    row = {
        "id": "c-1", "name": "eng", "auth_type": "api_key", "external_workspace_id": "org-1",
        "external_workspace_name": "Eng", "status": "active", "client_id": None, "scopes": [],
    }
    with connected(fetchone=row):
        assert mcp_connections.get("eng") == replace(CONNECTION, id="c-1")


@pytest.mark.parametrize("read", [lambda: mcp_connections.get("eng"), mcp_connections.list_all])
def test_a_failed_read_is_an_mcp_error(read):
    with connected() as cur:
        cur.execute.side_effect = psycopg.OperationalError("down")
        with pytest.raises(McpError, match="OperationalError"):
            read()


@pytest.mark.parametrize("row, exists", [({"?column?": 1}, True), (None, False)])
def test_bot_exists(row, exists):
    with connected(fetchone=row) as cur:
        assert mcp_connections.bot_exists("bot-1") is exists

    assert cur.execute.call_args.args[1] == ("bot-1",)


def test_a_token_of_a_replaced_secret_is_not_stored():
    with connected(fetchone=None) as cur:
        assert mcp_connections.store_token("c-1", 1, "t", datetime.now(UTC)) is False

    assert cur.execute.call_count == 1
    sql, params = cur.execute.call_args.args
    assert "secret_version = %s FOR UPDATE" in sql
    assert params == ("c-1", 1)


def test_a_bot_reads_only_what_it_was_granted():
    with connected(fetchall=[]) as cur:
        assert mcp_connections.list_for_bot("bot-1") == []

    sql, params = cur.execute.call_args.args
    assert "WHERE id IN (SELECT connection_id FROM mcp_grants WHERE bot_id = %(bot_id)s)" in sql
    assert params == {"bot_id": "bot-1"}
