import pytest

from domain.agent.tools import is_read_only, is_untrusted_content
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
