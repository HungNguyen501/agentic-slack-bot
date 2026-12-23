from unittest.mock import patch

import pytest

from api import mcp
from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection, McpGrant
from service.mcp.grants import GrantedConnection


@pytest.fixture
def grants():
    with patch("api.mcp.grants", autospec=True) as mock:
        yield mock


def test_lists_the_bots_connections_but_no_client_id(grants):
    connection = McpConnection("linear-app", "client_credentials", "org-1", "Eng", client_id="abc123", scopes=("read", "write"))
    grants.for_bot.return_value = [GrantedConnection(connection, McpGrant("linear-app", "bot-a", "channels", ("C123",)))]

    reply = mcp.dispatch_mcp_tool("list_mcp_connections", "bot-a")

    assert "linear-app: Linear, workspace 'Eng', client_credentials, active, scopes read, write, for anyone in <#C123>" in reply
    assert "abc123" not in reply
    grants.for_bot.assert_called_once_with("bot-a")


def test_no_connection(grants):
    grants.for_bot.return_value = []

    assert "no MCP connection" in mcp.dispatch_mcp_tool("list_mcp_connections", "bot-a")


def test_a_failure_is_the_reply(grants):
    grants.for_bot.side_effect = McpError("The database request failed (OperationalError).")

    assert "database request failed" in mcp.dispatch_mcp_tool("list_mcp_connections", "bot-a")


def test_chat_has_no_tool_that_changes_access(grants):
    for name in ("grant_mcp_access", "revoke_mcp_access"):
        assert "Unknown MCP tool" in mcp.dispatch_mcp_tool(name, "bot-a")
