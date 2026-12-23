from unittest.mock import patch

import pytest

from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection, McpGrant
from service.mcp import grants

CONNECTION = McpConnection("eng", "api_key", "org-1", "Eng")


@pytest.fixture
def connections():
    with patch("service.mcp.grants.mcp_connections", autospec=True) as mock:
        mock.bot_exists.return_value = True
        yield mock


@pytest.fixture
def db():
    with patch("service.mcp.grants.mcp_grants", autospec=True) as mock:
        yield mock


@pytest.mark.parametrize("channels, audience", [((), "admins"), (("C123",), "channels")])
def test_a_grant_is_for_the_admins_unless_channels_are_given(connections, db, channels, audience):
    made = grants.grant("eng", "bot-b", channels)

    assert made == McpGrant("eng", "bot-b", audience, channels)
    db.upsert.assert_called_once_with(made)


def test_a_channel_name_is_refused(connections, db):
    with pytest.raises(McpError, match="Slack ID"):
        grants.grant("eng", "bot-b", ("general",))

    db.upsert.assert_not_called()


def test_an_unknown_bot_is_refused(connections, db):
    connections.bot_exists.return_value = False

    with pytest.raises(McpError, match="No bot has the id"):
        grants.grant("eng", "nobody")

    db.upsert.assert_not_called()


def test_an_unknown_connection_or_grant_is_an_error(connections, db):
    db.upsert.return_value = False
    db.revoke.return_value = False

    with pytest.raises(McpError, match="No connection"):
        grants.grant("eng", "bot-b")
    with pytest.raises(McpError, match="no grant"):
        grants.revoke("eng", "bot-b")


def test_a_bot_sees_only_its_own_grant(connections, db):
    mine = McpGrant("eng", "bot-b", "admins")
    db.for_bot.return_value = [mine]
    connections.list_for_bot.return_value = [CONNECTION]

    assert grants.for_bot("bot-b") == [grants.GrantedConnection(CONNECTION, mine)]
    connections.list_for_bot.assert_called_once_with("bot-b")
    db.list_all.assert_not_called()


@pytest.mark.parametrize("scopes, allowed", [(("read", "write"), True), (("read",), False)])
def test_writing_is_granted_only_on_a_connection_whose_scopes_allow_it(connections, db, scopes, allowed):
    connections.get.return_value = McpConnection("eng", "client_credentials", "org-1", "Eng", client_id="abc", scopes=scopes)

    if allowed:
        assert grants.grant("eng", "bot-b", can_write=True).can_write
    else:
        with pytest.raises(McpError, match="only be read"):
            grants.grant("eng", "bot-b", can_write=True)
        db.upsert.assert_not_called()
