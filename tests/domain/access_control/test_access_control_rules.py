import pytest

from domain.access_control.access_control_rules import format_rules_entry, remove_rules_entry, rule_emails, rule_present
from domain.access_control.access_request_submission import VerifiedAccessRequest

RULES = """\
rules:
  - display_name: svc-Jane@Example.com
    user_email: Jane@Example.com
    principal: abc
  - display_name: bob
    user_email: bob@example.com
other:
    user_email:   carol@example.com
"""


def test_rule_emails_collects_every_user_email_lower_cased():
    assert rule_emails(RULES) == {"jane@example.com", "bob@example.com", "carol@example.com"}


def test_rule_emails_of_a_file_without_rules_is_empty():
    assert rule_emails("rules: []\n") == set()


def test_remove_rules_entry_removes_the_appended_block_and_nothing_else():
    entry = "  - display_name: svc-jane\n    user_email: jane@example.com\n"
    content = "rules:\n  - display_name: bob\n    user_email: bob@example.com\n" + entry

    assert remove_rules_entry(content, entry) == "rules:\n  - display_name: bob\n    user_email: bob@example.com\n"


def test_remove_rules_entry_leaves_the_text_alone_when_the_block_is_not_there():
    assert remove_rules_entry("rules: []\n", "  - user_email: jane@example.com\n") == "rules: []\n"


def test_remove_rules_entry_undoes_what_format_rules_entry_appended():
    verified = VerifiedAccessRequest(
        ticket_id="CENG-1", display_name="svc-jane@example.com", user_email="jane@example.com", principal="app-1", filter_column="location",
        allowed_value="MN", scope_column="company_key", scope_value="example_com", principal_type="Service principals", groups=["gpt-users"], tags=["cdp"],
    )  # fmt: skip
    base = "rules:\n  - user_email: bob@example.com\n"

    assert remove_rules_entry(base + format_rules_entry(verified), format_rules_entry(verified)) == base


@pytest.mark.parametrize("written", ['"Jane@Example.com"', "'Jane@Example.com'", "Jane@Example.com"])
def test_rule_emails_ignores_the_quotes_around_a_yaml_value(written):
    assert rule_emails(f"rules:\n  - user_email: {written}\n") == {"jane@example.com"}


ENTRY = "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n"


def test_rule_present_sees_the_rule_in_the_text_it_was_appended_in():
    assert rule_present("rules:\n" + ENTRY, ENTRY) is True


@pytest.mark.parametrize(
    "content",
    [
        'rules:\n  - display_name: "svc-jane"\n    user_email: "jane@example.com"\n    principal: app-1\n',
        "rules:\n  - principal: app-1\n    user_email: jane@example.com\n    display_name: svc-jane\n",
        "rules:\n  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n    extra: kept\n",
    ],
    ids=["quoted", "reordered", "with-another-key"],
)
def test_rule_present_sees_the_rule_in_another_formatting(content):
    assert rule_present(content, ENTRY) is True


def test_rule_present_does_not_confuse_another_persons_rule_with_it():
    assert rule_present("rules:\n  - display_name: svc-bob\n    user_email: bob@example.com\n    principal: app-2\n", ENTRY) is False


def test_rule_present_cannot_verify_absence_in_a_file_that_is_not_yaml():
    assert rule_present("rules: [unclosed\n", ENTRY) is True
