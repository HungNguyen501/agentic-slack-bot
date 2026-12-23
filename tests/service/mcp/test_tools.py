from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from domain.mcp.errors import McpAuthError, McpError
from domain.mcp.models import McpConnection, McpGrant, McpTool
from service.mcp import tools

APP = McpConnection("eng", "client_credentials", "bot-a", "org-1", "Eng", client_id="abc", scopes=("read", "write"))
ISSUE = McpTool("get_issue", "Get an issue", {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]})
ADMINS = frozenset({"UADMIN"})


@pytest.fixture
def world():
    names = ["mcp_connections", "mcp_grants", "linear", "mcp_client", "redis_mcp"]
    patches = {name: patch(f"service.mcp.tools.{name}", autospec=True) for name in names}
    mocks = {name: p.start() for name, p in patches.items()}
    mocks["mcp_grants"].for_bot.return_value = [McpGrant("eng", "bot-a", "admins")]
    mocks["mcp_connections"].get.return_value = APP
    mocks["mcp_connections"].read_secret.return_value = "s3cret"
    mocks["mcp_connections"].read_token.return_value = ("cached", datetime.now(UTC) + timedelta(days=20))
    mocks["redis_mcp"].get_tools.return_value = None
    mocks["mcp_client"].list_tools.return_value = [ISSUE]
    mocks["mcp_client"].call_tool.return_value = ("ENG-1: open", False)
    mocks["linear"].request_token.return_value = ("fresh", 2591999)
    yield mocks
    patch.stopall()


def call(user="UADMIN", tool="linear__get_issue", connection="eng"):
    return tools.call("bot-a", ADMINS, user, "C1", "1.0", tool, {"id": "ENG-1", "mcp_connection": connection})


def test_an_admitted_user_is_offered_the_tools_with_the_connection_argument(world):
    (schema,) = tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1")

    assert schema["name"] == "linear__get_issue"
    assert schema["parameters"]["properties"]["mcp_connection"]["enum"] == ["eng"]
    assert schema["parameters"]["required"] == ["id", "mcp_connection"]


def test_a_user_outside_the_grant_gets_no_tool_and_no_call(world):
    assert tools.offered_tools("bot-a", ADMINS, "UOTHER", "C1") == []
    assert "no access" in call(user="UOTHER")
    world["mcp_client"].call_tool.assert_not_called()


def test_a_call_uses_the_cached_token_and_is_recorded(world):
    assert call() == "ENG-1: open"

    world["linear"].request_token.assert_not_called()
    assert world["mcp_client"].call_tool.call_args.args[1:] == ("cached", "get_issue", {"id": "ENG-1"})
    world["mcp_grants"].record.assert_called_once_with("bot-a", "eng", "UADMIN", "C1", "1.0", "get_issue", "ok")


def test_a_refused_cached_token_is_replaced_once(world):
    world["mcp_client"].call_tool.side_effect = [McpAuthError("no"), ("ENG-1: open", False)]

    assert call() == "ENG-1: open"

    assert world["mcp_client"].call_tool.call_args.args[1] == "fresh"
    assert world["mcp_connections"].store_token.call_args.args[:2] == ("eng", "fresh")


def test_an_unknown_tool_is_not_run(world):
    assert "no tool" in call(tool="linear__delete_issue")
    world["mcp_client"].call_tool.assert_not_called()


def test_an_unreachable_server_offers_nothing_and_is_a_reply_on_a_call(world):
    world["mcp_client"].list_tools.side_effect = McpError("Could not reach Linear (TimeoutError).")

    assert tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1") == []
    assert "Could not reach Linear" in call()


def test_a_long_answer_is_cut(world):
    world["mcp_client"].call_tool.return_value = ("x" * 30_000, False)

    assert call().endswith("[Cut at 20000 characters.]")
