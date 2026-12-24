import pytest

from domain.agent.tools import is_read_only, is_untrusted_content
from domain.mcp.linear.configs import LinearConfigs
from domain.mcp.linear.policy import holds_credential, is_write_tool, redact_credentials, write_refusal
from domain.mcp.models import McpGrant
from domain.mcp.policy import admits

ADMINS = frozenset({"UADMIN"})


@pytest.mark.parametrize(
    "audience, channels, user, channel, allowed",
    [
        ("admins", (), "UADMIN", "C1", True),
        ("admins", (), "UOTHER", "C1", False),
        ("admins", ("C2",), "UADMIN", "C1", False),
        ("channels", ("C1",), "UOTHER", "C1", True),
        ("channels", ("C2",), "UADMIN", "C1", False),
    ],
)
def test_admits(audience, channels, user, channel, allowed):
    assert admits(McpGrant("eng", "bot-a", audience, channels), user, channel, ADMINS) is allowed


def test_linear_tools_are_read_only_and_their_text_is_untrusted():
    assert is_read_only("linear__get_issue") and is_untrusted_content("linear__get_issue")
    assert not is_read_only("grant_mcp_access")


@pytest.mark.parametrize("name", ["linear__CreateIssue", "linear__EditComment", "linear__UpdateIssue", "linear__PostComment"])
def test_linear_create_and_edit_tools_are_not_read_only(name):
    assert not is_read_only(name) and is_untrusted_content(name)


@pytest.mark.parametrize(
    "text, held",
    [
        ("connect lin_api_abcDEF123456 please", True),
        ("`lin_oauth_0123456789abcdef`", True),
        ("what does a lin_api_ key look like?", False),
        ("which tables?", False),
    ],
)
def test_a_linear_credential_is_found_and_replaced(text, held):
    redacted = redact_credentials(text)

    assert holds_credential(text) is held
    assert holds_credential(redacted) is held
    assert not LinearConfigs.CREDENTIAL_RE.search(redacted)
    assert (redacted != text) is held


@pytest.mark.parametrize("name", ["DeleteIssue", "MergePullRequest", "UpdateTeamMemberRole", "CreateAutomation", "UpdatePullRequest", "BulkUpdateIssue", "ListIssues"])
def test_only_the_named_tools_write(name):
    assert not is_write_tool(name)
    assert all(is_write_tool(allowed) for allowed in ("CreateIssue", "UpdateIssue", "PostComment", "EditComment"))


@pytest.mark.parametrize(
    "arguments, allowed",
    [
        ({"target": {"type": "Issue", "id": "x"}}, True),
        ({"target": {"type": "Comment", "id": "x"}}, True),
        ({"target": {"type": "PullRequest", "id": "x"}}, False),
        ({"target": {"type": "PullRequestComment", "id": "x"}}, False),
        ({"target": {"type": "Issue", "id": "x"}, "addToReview": True}, False),
        ({"target": "DAP-838"}, False),
        ({}, False),
    ],
)
def test_a_comment_goes_only_to_an_issue_or_a_comment(arguments, allowed):
    assert (write_refusal("PostComment", arguments) is None) is allowed
