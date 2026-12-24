import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from domain.mcp.configs import McpConfigs
from domain.mcp.linear.configs import LinearConfigs
from domain.mcp.errors import McpAuthError, McpError
from domain.mcp.models import McpChange, McpConnection, McpCredential, McpGrant, McpTool
from service.mcp import tools

APP = McpConnection("eng", "client_credentials", "org-1", "Eng", client_id="abc", scopes=("read", "write"), id="c-1")
ISSUE = McpTool("get_issue", "Get an issue", {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]})
ADMINS = frozenset({"UADMIN"})


@pytest.fixture
def world():
    names = ["mcp_connections", "mcp_grants", "linear", "mcp_client", "redis_mcp"]
    patches = {name: patch(f"service.mcp.tools.{name}", autospec=True) for name in names}
    mocks = {name: p.start() for name, p in patches.items()}
    mocks["mcp_grants"].for_bot.return_value = [McpGrant("eng", "bot-a", "admins", connection_id="c-1", can_write=True)]
    mocks["mcp_connections"].get_by_id.return_value = APP
    mocks["mcp_connections"].read_secret.return_value = McpCredential("s3cret", 1)
    mocks["mcp_connections"].store_token.return_value = True
    mocks["mcp_connections"].read_token.return_value = ("cached", datetime.now(UTC) + timedelta(days=20))
    mocks["redis_mcp"].get_tools.return_value = None
    mocks["mcp_client"].list_tools.return_value = [ISSUE]
    mocks["mcp_client"].call_tool.return_value = ("ENG-1: open", False)
    mocks["mcp_grants"].record.return_value = 7
    mocks["mcp_grants"].changes.return_value = []
    mocks["linear"].request_token.return_value = ("fresh", 2591999)
    yield mocks
    patch.stopall()


def call(user="UADMIN", tool="linear__get_issue", connection="eng", offered=None):
    offered = {"eng": "c-1"} if offered is None else offered
    return tools.call("bot-a", ADMINS, user, "C1", "1.0", tool, {"id": "ENG-1", "mcp_connection": connection}, offered)


def test_an_admitted_user_is_offered_the_tools_with_the_connection_argument(world):
    (schema,) = tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1").schemas

    assert schema["name"] == "linear__get_issue"
    assert schema["parameters"]["properties"]["mcp_connection"]["enum"] == ["eng"]
    assert schema["parameters"]["required"] == ["id", "mcp_connection"]


def test_a_user_outside_the_grant_gets_no_tool_and_no_call(world):
    assert tools.offered_tools("bot-a", ADMINS, "UOTHER", "C1") == ([], {})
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
    assert world["mcp_connections"].store_token.call_args.args[:3] == ("c-1", 1, "fresh")


def test_an_unknown_tool_is_not_run(world):
    assert "no tool" in call(tool="linear__DeleteIssue")
    world["mcp_client"].call_tool.assert_not_called()


def test_an_unreachable_server_offers_nothing_and_is_a_reply_on_a_call(world):
    world["mcp_client"].list_tools.side_effect = McpError("Could not reach Linear (TimeoutError).")

    assert tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1") == ([], {})
    assert "Could not reach Linear" in call()


def test_a_long_answer_is_cut(world):
    world["mcp_client"].call_tool.return_value = ("x" * 30_000, False)

    assert call().endswith("[Cut at 20000 characters.]")


def test_a_secret_replaced_while_a_token_is_asked_for_is_asked_for_again(world):
    # Read scope only, so the tools are listed from one endpoint and each of the two operations asks for one token.
    world["mcp_connections"].get_by_id.return_value = replace(APP, scopes=("read",))
    world["mcp_connections"].read_token.return_value = None
    world["mcp_connections"].read_secret.side_effect = [McpCredential("old", 1), McpCredential("new", 2)] * 2
    world["mcp_connections"].store_token.side_effect = [False, True] * 2
    world["linear"].request_token.side_effect = [("from-old", 100), ("from-new", 100)] * 2

    assert call() == "ENG-1: open"

    assert world["mcp_client"].call_tool.call_args.args[1] == "from-new"


def test_a_removed_connection_is_not_followed_by_its_name(world):
    world["mcp_connections"].get_by_id.return_value = None

    assert "was removed" in call()
    world["mcp_connections"].get.assert_not_called()
    world["mcp_client"].call_tool.assert_not_called()


def _two_endpoints(url, token):
    created = McpTool("UpdateIssue", "Create or edit an issue", {"type": "object", "properties": {}})
    deleting = McpTool("DeleteComment", "Delete a comment", {"type": "object", "properties": {}})
    return [ISSUE] if url.endswith("/readonly") else [ISSUE, created, deleting]


def test_an_app_that_may_write_is_offered_create_and_edit_but_never_delete(world):
    world["mcp_client"].list_tools.side_effect = _two_endpoints

    names = [t["name"] for t in tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1").schemas]

    assert names == ["linear__get_issue", "linear__UpdateIssue"]


def test_a_read_scope_or_an_api_key_gets_no_write_tool(world):
    world["mcp_client"].list_tools.side_effect = _two_endpoints
    for connection in (replace(APP, scopes=("read",)), replace(APP, auth_type="api_key", client_id=None)):
        world["mcp_connections"].get_by_id.return_value = connection

        assert [t["name"] for t in tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1").schemas] == ["linear__get_issue"]
        assert "may only read" in call(tool="linear__UpdateIssue")

    world["mcp_client"].call_tool.assert_not_called()


def test_a_write_goes_to_the_full_endpoint_and_a_failed_one_warns_against_repeating(world):
    world["mcp_client"].list_tools.side_effect = _two_endpoints
    call(tool="linear__UpdateIssue")
    assert world["mcp_client"].call_tool.call_args.args[0] == LinearConfigs.MCP_WRITE_URL

    lost = McpError("Could not reach Linear (TimeoutError).")
    lost.request_sent = True
    world["mcp_client"].call_tool.side_effect = lost
    assert "may or may not have been made" in call(tool="linear__UpdateIssue")
    assert "may or may not" not in call()

    world["mcp_client"].call_tool.side_effect = McpError("Could not reach Linear (ConnectError).")
    assert "may or may not" not in call(tool="linear__UpdateIssue")


def test_a_grant_without_write_is_neither_offered_nor_allowed_to_write(world):
    world["mcp_grants"].for_bot.return_value = [McpGrant("eng", "bot-a", "admins", connection_id="c-1")]
    world["mcp_client"].list_tools.side_effect = _two_endpoints

    assert [t["name"] for t in tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1").schemas] == ["linear__get_issue"]
    assert "may only read" in call(tool="linear__UpdateIssue")
    world["mcp_client"].call_tool.assert_not_called()


@pytest.mark.parametrize("sent, calls", [(True, 1), (False, 2)])
def test_a_refused_token_retries_a_write_only_when_it_never_went_out(world, sent, calls):
    world["mcp_client"].list_tools.side_effect = _two_endpoints
    refused = McpAuthError("no")
    refused.request_sent = sent
    world["mcp_client"].call_tool.side_effect = [refused, ("done", False)]

    call(tool="linear__UpdateIssue")

    assert world["mcp_client"].call_tool.call_count == calls


def test_a_write_is_recorded_before_it_is_sent_and_finished_with_its_issue(world):
    world["mcp_client"].list_tools.side_effect = _two_endpoints
    world["mcp_client"].call_tool.return_value = ('{"identifier": "ENG-7"}', False)

    issue = "0f8fad5b-d9cb-469f-a165-70867728950e"

    tools.call("bot-a", ADMINS, "UADMIN", "C1", "1.0", "linear__UpdateIssue", {"issue": {"id": issue}, "mcp_connection": "eng"}, {"eng": "c-1"})

    assert world["mcp_grants"].record.call_args.args[-2:] == ("attempted", issue)
    world["mcp_grants"].set_outcome.assert_called_once_with(7, "ok", "ENG-7")


def test_a_write_that_cannot_be_recorded_is_not_sent(world):
    world["mcp_client"].list_tools.side_effect = _two_endpoints
    world["mcp_grants"].record.side_effect = McpError("The database request failed (OperationalError).")

    assert "database request failed" in call(tool="linear__UpdateIssue")
    world["mcp_client"].call_tool.assert_not_called()


def test_the_read_tools_stay_when_the_write_tools_cannot_be_listed(world):
    world["mcp_client"].list_tools.side_effect = [[ISSUE], McpError("Could not reach Linear (TimeoutError).")]

    assert [t["name"] for t in tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1").schemas] == ["linear__get_issue"]
    world["redis_mcp"].set_tools.assert_not_called()


def test_the_changes_of_a_thread_are_listed_for_the_model(world):
    world["mcp_grants"].changes.return_value = [McpChange("eng", "UpdateIssue", "ENG-7", "ok"), McpChange("eng", "EditComment", "", "attempted")]

    note = tools.changes_note("bot-a", ADMINS, "UADMIN", "C1", "1.0")

    assert "- UpdateIssue ENG-7 via eng: done" in note
    assert "- EditComment (issue not known) via eng: may have been made" in note


def test_the_changes_shown_are_only_those_of_connections_the_requester_may_use_here(world):
    world["mcp_grants"].for_bot.return_value = [
        McpGrant("admin-only", "bot-a", "admins", connection_id="c-1"),
        McpGrant("team", "bot-a", "channels", ("C1",), connection_id="c-2"),
    ]

    tools.changes_note("bot-a", ADMINS, "UOTHER", "C1", "1.0")

    assert world["mcp_grants"].changes.call_args.args[:4] == ("bot-a", "C1", "1.0", ["c-2"])


def test_a_requester_with_no_connection_here_is_told_of_no_change(world):
    assert tools.changes_note("bot-a", ADMINS, "UOTHER", "C1", "1.0") == ""

    world["mcp_grants"].changes.assert_not_called()


def test_a_write_whose_outcome_cannot_be_recorded_still_answers(world):
    world["mcp_client"].list_tools.side_effect = _two_endpoints
    world["mcp_client"].call_tool.return_value = ('{"identifier": "ENG-7"}', False)
    world["mcp_grants"].set_outcome.side_effect = McpError("The database request failed (OperationalError).")

    assert "ENG-7" in call(tool="linear__UpdateIssue")
    assert world["mcp_grants"].record.call_count == 1


@pytest.mark.parametrize("tool", ["linear__get_issue", "linear__UpdateIssue"])
def test_a_name_now_standing_for_another_connection_is_not_followed(world, tool):
    offered = tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1").connection_ids
    assert offered == {"eng": "c-1"}
    world["mcp_grants"].for_bot.return_value = [McpGrant("eng", "bot-a", "admins", connection_id="c-2", can_write=True)]

    assert "was replaced" in call(tool=tool, offered=offered)

    world["mcp_client"].call_tool.assert_not_called()
    world["mcp_grants"].record.assert_not_called()


def test_a_connection_the_request_was_not_offered_is_not_called(world):
    assert "no access" in call(offered={})
    world["mcp_client"].call_tool.assert_not_called()


def test_a_comment_on_a_pull_request_is_neither_recorded_nor_sent(world):
    args = {"body": "hi", "target": {"type": "PullRequest", "id": "x"}, "mcp_connection": "eng"}

    reply = tools.call("bot-a", ADMINS, "UADMIN", "C1", "1.0", "linear__PostComment", args, {"eng": "c-1"})

    assert reply == LinearConfigs.COMMENT_TARGET_REFUSED
    world["mcp_client"].call_tool.assert_not_called()
    world["mcp_grants"].record.assert_not_called()


def test_a_change_is_recorded_under_the_id_it_names_when_the_answer_gives_no_identifier(world):
    world["mcp_client"].list_tools.side_effect = _two_endpoints
    world["mcp_client"].call_tool.return_value = ("updated", False)
    issue = "0f8fad5b-d9cb-469f-a165-70867728950e"

    tools.call("bot-a", ADMINS, "UADMIN", "C1", "1.0", "linear__UpdateIssue", {"issue": {"id": issue}, "mcp_connection": "eng"}, {"eng": "c-1"})

    assert world["mcp_grants"].record.call_args.args[-1] == issue


@pytest.mark.parametrize("tool", ["CreateIssue", "UpdateIssue"])
@pytest.mark.parametrize("argument", ["sharedWith", "delegate"])
def test_sharing_an_issue_or_handing_it_to_an_agent_is_neither_offered_nor_sent(world, tool, argument):
    properties = {"title": {"type": "string"}, "sharedWith": {"type": "array"}, "delegate": {"type": "object"}}
    write = McpTool(tool, "Change an issue", {"type": "object", "properties": properties})
    world["mcp_client"].list_tools.side_effect = lambda url, token: [ISSUE] if url.endswith("/readonly") else [ISSUE, write]

    offered = tools.offered_tools("bot-a", ADMINS, "UADMIN", "C1").schemas
    (schema,) = [s for s in offered if s["name"] == f"linear__{tool}"]
    reply = tools.call("bot-a", ADMINS, "UADMIN", "C1", "1.0", f"linear__{tool}", {argument: None, "mcp_connection": "eng"}, {"eng": "c-1"})

    assert set(schema["parameters"]["properties"]) == {"title", "mcp_connection"}
    assert argument in reply and "Refused" in reply
    world["mcp_client"].call_tool.assert_not_called()
    world["mcp_grants"].record.assert_not_called()


ISSUE_ANSWER = json.dumps(
    {"entities": [{"url": "u", "title": "Title", "description": "key lin_api_abcdefgh12345678", "status": "Todo"}]}
)


@pytest.fixture
def linear_answers(world):
    world["mcp_client"].list_tools.return_value = [McpTool(LinearConfigs.ISSUE_TOOL, "Retrieve", {"type": "object"})]
    world["mcp_client"].call_tool.return_value = (ISSUE_ANSWER, False)
    return world


def read_issue(user="UADMIN"):
    return tools.read_issue("bot-a", ADMINS, user, "C1", "1.0", "ENG-1")


def test_an_issue_is_read_through_the_read_only_endpoint_redacted_and_recorded(linear_answers):
    result = read_issue()

    assert result.issue["description"] == f"key {LinearConfigs.CREDENTIAL_PLACEHOLDER}"
    url, token, tool, arguments = linear_answers["mcp_client"].call_tool.call_args.args
    assert (url, token, tool, arguments["entities"]) == (LinearConfigs.MCP_URL, "cached", "RetrieveEntities", [{"type": "Issue", "id": "ENG-1"}])
    record = linear_answers["mcp_grants"].record.call_args
    assert record.args == ("bot-a", "eng", "UADMIN", "C1", "1.0", LinearConfigs.ISSUE_TOOL, McpConfigs.DONE)
    assert record.kwargs == {"target": "ENG-1"}


def test_a_requester_outside_the_grant_reads_nothing(linear_answers):
    assert read_issue(user="UOTHER") == tools.IssueRead(True, False, None)
    linear_answers["mcp_client"].call_tool.assert_not_called()


@pytest.mark.parametrize("answer", [("boom", True), ("not json", False)])
def test_a_failed_issue_read_is_recorded_and_raised(linear_answers, answer):
    linear_answers["mcp_client"].call_tool.return_value = answer

    with pytest.raises(McpError):
        read_issue()

    assert linear_answers["mcp_grants"].record.call_args.args[-1] == "failed"


@pytest.mark.parametrize("first", [McpError("down"), ('{"entities": []}', False)])
def test_the_next_connection_is_tried_when_the_first_fails_or_finds_nothing(linear_answers, first):
    linear_answers["mcp_grants"].for_bot.return_value = [McpGrant(name, "bot-a", "admins", connection_id="c-1") for name in ("eng", "ops")]
    linear_answers["mcp_client"].call_tool.side_effect = [first, (ISSUE_ANSWER, False)]

    assert read_issue().issue["title"] == "Title"
    assert [call.args[1] for call in linear_answers["mcp_grants"].record.call_args_list] == ["eng", "ops"]
