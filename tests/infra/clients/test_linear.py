from unittest.mock import patch

import httpx
import pytest

from domain.mcp.errors import McpError
from domain.mcp.models import Workspace
from infra.clients import linear

ORGANIZATION = {"data": {"organization": {"id": "org-1", "name": "Eng"}}}


def response(status: int, body: object) -> httpx.Response:
    return httpx.Response(status, json=body, request=httpx.Request("POST", "https://api.linear.app"))


@pytest.fixture
def post():
    with patch("infra.clients.linear.httpx.post", autospec=True) as mock:
        yield mock


def test_api_key_is_sent_without_bearer(post):
    post.return_value = response(200, ORGANIZATION)

    assert linear.workspace_for_api_key("lin_api_x") == Workspace("org-1", "Eng")
    assert post.call_args.kwargs["headers"] == {"Authorization": "lin_api_x"}


def test_client_credentials_get_a_token_first(post):
    post.side_effect = [response(200, {"access_token": "t"}), response(200, ORGANIZATION)]

    linear.workspace_for_client_credentials("abc", "s3cret", ("read", "write"))

    assert post.call_args_list[0].kwargs["data"] == {"grant_type": "client_credentials", "client_id": "abc", "client_secret": "s3cret", "scope": "read,write"}
    assert post.call_args.kwargs["headers"] == {"Authorization": "Bearer t"}


def test_a_refused_key_reports_only_the_status(post):
    post.return_value = response(401, {"error": "lin_api_x"})

    with pytest.raises(McpError) as caught:
        linear.workspace_for_api_key("lin_api_x")

    assert "401" in str(caught.value)
    assert "lin_api_x" not in str(caught.value)


@pytest.mark.parametrize("status", [429, 503])
def test_an_outage_is_not_reported_as_a_bad_credential(post, status):
    post.return_value = response(status, {})

    with pytest.raises(McpError, match="try again"):
        linear.workspace_for_api_key("lin_api_x")


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        "text",
        {"data": None},
        {"data": []},
        {"data": {"organization": "Eng"}},
        {"data": {"organization": {"id": "org-1"}}},
        {"data": {"organization": {"name": "Eng"}}},
        {"data": {"organization": {"id": 1, "name": "Eng"}}},
        {"data": {"organization": {"id": "org-1", "name": ""}}},
    ],
)
def test_an_unexpected_answer_is_an_mcp_error(post, body):
    post.return_value = response(200, body)

    with pytest.raises(McpError):
        linear.workspace_for_api_key("lin_api_x")


@pytest.mark.parametrize("body", [None, [], {}, {"access_token": ""}, {"access_token": 1}])
def test_an_unexpected_token_answer_is_an_mcp_error(post, body):
    post.return_value = response(200, body)

    with pytest.raises(McpError):
        linear.workspace_for_client_credentials("abc", "s3cret", ("read",))

    assert post.call_count == 1
