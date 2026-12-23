from unittest.mock import patch

import pytest

from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection, McpGrant
from service.mcp import grants

OWNED = McpConnection("eng", "api_key", "bot-a", "org-1", "Eng")


@pytest.fixture
def connections():
    with patch("service.mcp.grants.mcp_connections", autospec=True) as mock:
        mock.get.return_value = OWNED
        yield mock


@pytest.fixture
def db():
    with patch("service.mcp.grants.mcp_grants", autospec=True) as mock:
        yield mock


def test_the_owner_bot_grants_another_bot_by_app_id(connections, db):
    db.bot_id_for_app.return_value = "bot-b"

    made = grants.grant("bot-a", "U1", "eng", "admins", (), app_id="A2")

    assert made == McpGrant("eng", "bot-b", "admins")
    db.upsert.assert_called_once_with(made, "U1")


@pytest.mark.parametrize(
    "bot, audience, channels",
    [("bot-b", "admins", ()), ("bot-a", "everyone", ()), ("bot-a", "channels", ()), ("bot-a", "admins", ("general",))],
)
def test_grant_is_refused(connections, db, bot, audience, channels):
    with pytest.raises(McpError):
        grants.grant(bot, "U1", "eng", audience, channels)

    db.upsert.assert_not_called()


def test_a_granted_bot_can_revoke_its_own_access(connections, db):
    db.revoke.return_value = True

    grants.revoke("bot-b", "eng")

    db.revoke.assert_called_once_with("eng", "bot-b")


def test_only_the_owner_revokes_another_bot(connections, db):
    db.bot_id_for_app.return_value = "bot-c"

    with pytest.raises(McpError, match="owns"):
        grants.revoke("bot-b", "eng", app_id="A3")

    db.revoke.assert_not_called()


def test_overview_shows_a_granted_bot_only_its_own_grant(connections, db):
    mine = McpGrant("eng", "bot-b", "admins")
    db.for_bot.return_value = [mine]
    connections.list_all.return_value = [OWNED, McpConnection("other", "api_key", "bot-a", "org-1", "Eng")]

    assert grants.overview("bot-b") == [grants.ConnectionOverview(OWNED, False, [mine])]
    db.for_connection.assert_not_called()
