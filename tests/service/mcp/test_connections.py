from dataclasses import replace
from unittest.mock import patch

import pytest

from domain.mcp.errors import McpError
from domain.mcp.models import McpConnection, Workspace
from service.mcp import connections

BOT = "data-nerd"
STORED = McpConnection("eng", "api_key", BOT, "org-1", "Eng")


@pytest.fixture
def db():
    with patch("service.mcp.connections.mcp_connections", autospec=True) as mock:
        mock.bot_exists.return_value = True
        mock.get.return_value = None
        mock.list_all.return_value = []
        yield mock


@pytest.fixture
def linear():
    with patch("service.mcp.connections.linear", autospec=True) as mock:
        mock.workspace_for_api_key.return_value = Workspace("org-1", "Eng")
        mock.workspace_for_client_credentials.return_value = Workspace("org-1", "Eng")
        yield mock


def test_add_stores_a_verified_key(db, linear):
    connection = connections.add("eng", BOT, "api_key", "lin_api_x")

    assert connection == STORED
    db.add.assert_called_once_with(STORED, "lin_api_x")


def test_add_client_credentials_uses_default_scopes(db, linear):
    connection = connections.add("eng", BOT, "client_credentials", "s3cret", client_id="abc")

    assert connection.scopes == ("read", "write")
    linear.workspace_for_client_credentials.assert_called_once_with("abc", "s3cret", ("read", "write"))


@pytest.mark.parametrize(
    "name, bot, auth_type, secret, client_id",
    [
        ("Bad Name", BOT, "api_key", "lin_api_x", None),
        ("eng", "", "api_key", "lin_api_x", None),
        ("eng", BOT, "password", "lin_api_x", None),
        ("eng", BOT, "api_key", "", None),
        ("eng", BOT, "api_key", "not-a-linear-key", None),
        ("eng", BOT, "client_credentials", "s3cret", None),
        ("eng", BOT, "api_key", "lin_api_x", "abc"),
    ],
)
def test_add_refuses_bad_input_without_storing(db, linear, name, bot, auth_type, secret, client_id):
    with pytest.raises(McpError):
        connections.add(name, bot, auth_type, secret, client_id=client_id)

    db.add.assert_not_called()


def test_add_refuses_an_unknown_owner_before_calling_linear(db, linear):
    db.bot_exists.return_value = False

    with pytest.raises(McpError, match="No bot has the id"):
        connections.add("eng", BOT, "api_key", "lin_api_x")

    linear.workspace_for_api_key.assert_not_called()
    db.add.assert_not_called()


def test_add_refuses_an_existing_name(db, linear):
    db.get.return_value = STORED

    with pytest.raises(McpError, match="already exists"):
        connections.add("eng", BOT, "api_key", "lin_api_x")


def test_update_refuses_a_key_of_another_workspace(db, linear):
    db.get.return_value = STORED
    linear.workspace_for_api_key.return_value = Workspace("org-2", "Other")

    with pytest.raises(McpError, match="Other"):
        connections.update("eng", "lin_api_y")

    db.update_secret.assert_not_called()


def test_update_replaces_the_secret(db, linear):
    db.get.return_value = STORED

    connections.update("eng", "lin_api_y")

    db.update_secret.assert_called_once_with("eng", "lin_api_y")


def test_update_of_a_broken_connection_returns_it_as_active(db, linear):
    db.get.return_value = replace(STORED, status="broken")

    assert connections.update("eng", "lin_api_y").status == "active"


def test_delete_unknown_name(db):
    db.delete.return_value = False

    with pytest.raises(McpError, match="No connection"):
        connections.delete("eng")


def test_add_refuses_a_second_connection_for_an_app_before_calling_linear(db, linear):
    db.list_all.return_value = [McpConnection("app", "client_credentials", BOT, "org-1", "Eng", client_id="abc", scopes=("read", "write"))]

    with pytest.raises(McpError, match="already connected as 'app'"):
        connections.add("eng", BOT, "client_credentials", "s3cret", client_id="abc")

    linear.workspace_for_client_credentials.assert_not_called()
    db.add.assert_not_called()


def test_add_refuses_scopes_for_an_api_key(db, linear):
    with pytest.raises(McpError, match="no scopes"):
        connections.add("eng", BOT, "api_key", "lin_api_x", scopes=("read",))

    db.add.assert_not_called()


def test_list_owned_leaves_out_other_bots_connections(db):
    other = McpConnection("other", "api_key", "another-bot", "org-1", "Eng")
    db.list_all.return_value = [STORED, other]

    assert connections.list_owned(BOT) == [STORED]
