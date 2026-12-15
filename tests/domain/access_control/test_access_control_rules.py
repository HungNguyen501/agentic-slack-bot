import pytest

from domain.access_control.errors import CheckUnavailableError
from domain.access_control.access_control_rules import (
    format_rules_entry,
    has_rule_for_principal,
    has_unexplained_rule,
    holds_rule,
    remove_rules_entry,
    rule_emails,
    rule_entries,
)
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


def test_rule_entries_returns_the_parsed_rules_and_only_mappings_with_a_user_email():
    entries = rule_entries("rules:\n  - user_email: Jane@Example.com\n    allowed_value: Denver\n    groups: [a, b]\nother:\n  name: x\n")

    assert entries == [{"user_email": "Jane@Example.com", "allowed_value": "Denver", "groups": ["a", "b"]}]


def test_rule_entries_refuses_a_file_that_is_not_yaml():
    with pytest.raises(CheckUnavailableError):
        rule_entries("rules: [unclosed\n")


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
    assert holds_rule(content, ENTRY, "jane@example.com") is True
    assert has_unexplained_rule(content, "jane@example.com", ["rules:\n" + ENTRY]) is True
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
    assert holds_rule(MALFORMED_SCALAR, ENTRY, "jane@example.com") is True
    assert has_unexplained_rule(MALFORMED_SCALAR, "jane@example.com", ["rules:\n" + ENTRY]) is True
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


def test_remove_rules_entry_leaves_the_file_alone_when_a_copy_is_inside_a_literal_scalar_and_not_a_rule():
    entry = "  - user_email: jane@example.com\n    principal: app-1\n"
    content = "example: |2\n" + entry + "rules:\n" + entry

    assert remove_rules_entry(content, entry) == content


def test_remove_rules_entry_leaves_a_file_that_is_not_yaml_alone():
    entry = "  - user_email: jane@example.com\n"

    assert remove_rules_entry("rules:\n" + entry + "  : : [\n", entry) == "rules:\n" + entry + "  : : [\n"


def test_remove_rules_entry_removes_every_whole_copy_of_the_entry():
    content = "rules:\n" + ENTRY + "  - user_email: bob@example.com\n" + ENTRY

    assert remove_rules_entry(content, ENTRY) == "rules:\n  - user_email: bob@example.com\n"


@pytest.mark.parametrize("written", ['"Jane@Example.com"', "'Jane@Example.com'", "Jane@Example.com"])
def test_rule_emails_ignores_the_quotes_around_a_yaml_value(written):
    assert rule_emails(f"rules:\n  - user_email: {written}\n") == {"jane@example.com"}


ENTRY = "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n"


def test_remove_rules_entry_leaves_an_entry_that_has_a_key_added_after_it():
    content = "rules:\n" + ENTRY + "    allowed_value: WIDER\n"

    assert remove_rules_entry(content, ENTRY) == content


@pytest.mark.parametrize("separator", ["\n", "    # kept by hand\n", "\n    # kept by hand\n\n"], ids=["blank-line", "comment-line", "blank-and-comment"])
def test_remove_rules_entry_leaves_an_entry_whose_added_key_comes_after_blank_or_comment_lines(separator):
    content = "rules:\n" + ENTRY + separator + "    allowed_value: WIDER\n"

    assert remove_rules_entry(content, ENTRY) == content


def test_remove_rules_entry_removes_an_entry_followed_by_blank_and_comment_lines_and_the_next_entry():
    following = "\n  # next person\n  - user_email: bob@example.com\n"

    assert remove_rules_entry("rules:\n" + ENTRY + following, ENTRY) == "rules:\n" + following


def test_holds_rule_sees_the_exact_text():
    assert holds_rule("rules:\n" + ENTRY, ENTRY, "jane@example.com") is True


def test_holds_rule_sees_the_same_rule_in_another_formatting():
    other = 'rules:\n  - principal: app-1\n    user_email: "Jane@Example.com"\n    display_name: svc-jane\n'

    assert holds_rule(other, ENTRY, "jane@example.com") is True


def test_holds_rule_does_not_see_a_rule_that_differs_in_a_value():
    other = "rules:\n  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-2\n"

    assert holds_rule(other, ENTRY, "jane@example.com") is False


def test_holds_rule_cannot_verify_absence_in_a_file_that_is_not_yaml():
    assert holds_rule("rules: [unclosed\n", ENTRY, "jane@example.com") is True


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
