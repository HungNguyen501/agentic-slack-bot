from domain.access_control.access_control_rules import format_rules_entry, remove_rules_entry, rule_emails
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
