import pytest

from domain.access_control.access_control_rules import has_rule_for_principal, rule_emails, rule_entries
from domain.access_control.errors import CheckUnavailableError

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


def test_rule_entries_returns_the_parsed_rules_and_only_mappings_with_a_user_email():
    entries = rule_entries("rules:\n  - user_email: Jane@Example.com\n    allowed_value: Denver\n    groups: [a, b]\nother:\n  name: x\n")

    assert entries == [{"user_email": "Jane@Example.com", "allowed_value": "Denver", "groups": ["a", "b"]}]


def test_rule_entries_refuses_a_file_that_is_not_yaml():
    with pytest.raises(CheckUnavailableError):
        rule_entries("rules: [unclosed\n")


def test_rule_emails_of_a_file_without_rules_is_empty():
    assert rule_emails("rules: []\n") == set()


@pytest.mark.parametrize(
    "content",
    [
        'rules:\n  - "user_email": jane@example.com\n',
        "rules:\n  - {user_email: jane@example.com, principal: app-1}\n",
        "rules:\n  - principal: app-1\n    user_email:   'JANE@example.com'   # kept\n",
    ],
    ids=["quoted-key", "flow-style", "comment-after"],
)
def test_rule_emails_reads_the_yaml_not_its_text(content):
    assert rule_emails(content) == {"jane@example.com"}


def test_rule_emails_refuses_a_file_that_is_not_yaml_instead_of_answering_nobody():
    with pytest.raises(CheckUnavailableError):
        rule_emails("rules: [unclosed\n")


RECURSIVE = "rules: &rules [*rules]\n"
FANNING_OUT = "a: &a [x, x]\nb: &b [*a, *a]\nrules:\n  - user_email: jane@example.com\n    tags: *b\n"


@pytest.mark.parametrize("content", [RECURSIVE, FANNING_OUT], ids=["recursive-alias", "aliases-that-fan-out"])
def test_rule_emails_refuses_a_file_that_uses_aliases(content):
    with pytest.raises(CheckUnavailableError):
        rule_emails(content)


@pytest.mark.parametrize("content", [RECURSIVE, FANNING_OUT], ids=["recursive-alias", "aliases-that-fan-out"])
def test_the_rule_checks_cannot_verify_absence_in_a_file_that_uses_aliases(content):
    assert has_rule_for_principal(content, ENTRY, "jane@example.com") is True


@pytest.mark.parametrize(
    "deep",
    ["[" * 100000 + "]" * 100000, "\n".join(" " * (2 * i) + f"k{i}:" for i in range(500)) + "\n", "- " * 100000 + "value"],
    ids=["flow", "block", "block-sequences-on-one-line"],
)
def test_a_deeply_nested_file_is_unreadable_not_a_crash(deep):
    with pytest.raises(CheckUnavailableError):
        rule_emails(deep)
    assert has_rule_for_principal(deep, ENTRY, "jane@example.com") is True


def test_brackets_inside_quoted_scalars_do_not_hide_how_deeply_a_file_nests():
    deep = '["}",' * 100000 + "0" + "]" * 100000

    with pytest.raises(CheckUnavailableError):
        rule_emails(deep)


def test_brackets_inside_scalars_do_not_make_a_flat_file_look_nested():
    flat = "rules:\n" + "".join(f"  - user_email: u{i}@example.com\n    value: '['\n" for i in range(300))

    assert len(rule_emails(flat)) == 300


MALFORMED_SCALAR = "rules:\n  - user_email: jane@example.com\n    principal: app-1\n    expires: 2026-13-01\n"


def test_rule_emails_reports_a_value_that_cannot_be_constructed_as_an_unavailable_check():
    with pytest.raises(CheckUnavailableError):
        rule_emails(MALFORMED_SCALAR)


def test_the_rule_checks_cannot_verify_absence_in_a_file_with_a_value_that_cannot_be_constructed():
    assert has_rule_for_principal(MALFORMED_SCALAR, ENTRY, "jane@example.com") is True


def test_has_rule_for_principal_sees_a_rule_whose_access_was_edited():
    edited = "rules:\n  - display_name: svc-jane-x\n    user_email: JANE@example.com\n    principal: app-1\n    allowed_value: WIDER\n"

    assert has_rule_for_principal(edited, ENTRY, "jane@example.com") is True


def test_has_rule_for_principal_does_not_see_another_principal_or_another_person():
    other = (
        "rules:\n  - user_email: jane@example.com\n    principal: app-2\n  - user_email: bob@example.com\n    principal: app-1\n"
    )

    assert has_rule_for_principal(other, ENTRY, "jane@example.com") is False


def test_has_rule_for_principal_cannot_verify_absence_in_a_file_that_is_not_yaml():
    assert has_rule_for_principal("rules: [unclosed\n", ENTRY, "jane@example.com") is True


@pytest.mark.parametrize("written", ['"Jane@Example.com"', "'Jane@Example.com'", "Jane@Example.com"])
def test_rule_emails_ignores_the_quotes_around_a_yaml_value(written):
    assert rule_emails(f"rules:\n  - user_email: {written}\n") == {"jane@example.com"}


ENTRY = "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n"
