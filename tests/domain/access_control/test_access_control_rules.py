import pytest

from domain.access_control.access_control_rules import format_rules_entry, remove_rules_entry, has_unexplained_rule, rule_emails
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


def test_remove_rules_entry_leaves_an_entry_that_has_a_key_added_after_it():
    content = "rules:\n" + ENTRY + "    allowed_value: WIDER\n"

    assert remove_rules_entry(content, ENTRY) == content


def test_remove_rules_entry_leaves_text_that_matches_only_from_the_middle_of_a_line():
    content = "rules:" + ENTRY

    assert remove_rules_entry(content, ENTRY) == content


def test_a_rule_in_the_explained_text_is_explained():
    assert has_unexplained_rule("rules:\n" + ENTRY, "jane@example.com", ["rules:\n" + ENTRY]) is False


@pytest.mark.parametrize(
    "explained",
    [
        'rules:\n  - display_name: "svc-jane"\n    user_email: "Jane@Example.com"\n    principal: app-1\n',
        "rules:\n  - principal: app-1\n    user_email: jane@example.com\n    display_name: svc-jane\n",
    ],
    ids=["quoted", "reordered"],
)
def test_a_rule_is_explained_by_another_formatting_of_itself(explained):
    assert has_unexplained_rule("rules:\n" + ENTRY, "jane@example.com", [explained]) is False


@pytest.mark.parametrize(
    "content",
    [
        "rules:\n  - display_name: svc-jane-renamed\n    user_email: jane@example.com\n    principal: app-1\n",
        "rules:\n  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n    allowed_value: WIDER\n",
    ],
    ids=["display-name-edited", "access-value-edited"],
)
def test_an_edited_rule_is_not_explained_by_the_original(content):
    assert has_unexplained_rule(content, "jane@example.com", ["rules:\n" + ENTRY]) is True


def test_a_rule_for_another_person_is_not_looked_at():
    other = "rules:\n  - display_name: svc-bob\n    user_email: bob@example.com\n    principal: app-2\n"

    assert has_unexplained_rule(other, "jane@example.com", []) is False


def test_a_rule_with_nothing_to_explain_it_is_unexplained():
    assert has_unexplained_rule("rules:\n" + ENTRY, "jane@example.com", []) is True


def test_a_file_that_is_not_yaml_cannot_be_verified():
    assert has_unexplained_rule("rules: [unclosed\n", "jane@example.com", ["rules:\n" + ENTRY]) is True


def test_an_explained_text_that_is_not_yaml_explains_nothing():
    assert has_unexplained_rule("rules:\n" + ENTRY, "jane@example.com", ["rules: [unclosed\n"]) is True
