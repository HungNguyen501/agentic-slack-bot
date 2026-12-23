from unittest.mock import patch

import pytest

from api import mcp
from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection, McpGrant
from service.mcp.grants import ConnectionOverview


@pytest.fixture
def grants():
    with patch("api.mcp.grants", autospec=True) as mock:
        yield mock


def test_lists_connections_with_grants_but_no_client_id(grants):
    connection = McpConnection("linear-app", "client_credentials", "bot-a", "org-1", "Eng", client_id="abc123", scopes=("read", "write"))
    grants.overview.return_value = [ConnectionOverview(connection, True, [McpGrant("linear-app", "bot-a", "channels", ("C123",))])]

    reply = mcp.dispatch_mcp_tool("list_mcp_connections", {}, "U1", "bot-a")

    assert "linear-app: Linear, workspace 'Eng', client_credentials, active, scopes read, write, owned by this bot" in reply
    assert "granted to bot bot-a: anyone in <#C123>" in reply
    assert "abc123" not in reply


def test_no_connection(grants):
    grants.overview.return_value = []

    assert "no MCP connection" in mcp.dispatch_mcp_tool("list_mcp_connections", {}, "U1", "bot-a")


def test_grant_defaults_to_the_admins_of_this_bot(grants):
    grants.grant.return_value = McpGrant("eng", "bot-a", "admins")

    reply = mcp.dispatch_mcp_tool("grant_mcp_access", {"connection": "eng"}, "U1", "bot-a")

    grants.grant.assert_called_once_with("bot-a", "U1", "eng", "admins", (), None)
    assert reply == "Granted read access to eng for bot bot-a: the bot's admins."


def test_a_refusal_is_the_reply(grants):
    grants.revoke.side_effect = McpError("There is no grant of 'eng' to revoke.")

    assert "no grant" in mcp.dispatch_mcp_tool("revoke_mcp_access", {"connection": "eng"}, "U1", "bot-a")
