import json

import pytest
import yaml

from domain.access_control import rules_yaml
from domain.access_control.access_control_rules import format_rules_entry
from domain.access_control.access_request_submission import VerifiedAccessRequest
from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError, RuleNotRemovableError
from domain.access_control import rule_edits
from domain.access_control.rule_edits import RuleUpsert, has_unexplained_rule, has_unreadable_rule, rule_values, upsert_rule, withdraw_rule

ENTRY = "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n"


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


@pytest.fixture(autouse=True)
def fresh_parse_cache():
    rule_edits._parse_rules.cache_clear()


def upsert(content: str, v: VerifiedAccessRequest) -> str:
    return upsert_rule(content, v).text


def request(**changes) -> VerifiedAccessRequest:
    values = {
        "ticket_id": "CENG-1", "display_name": "svc-jane", "user_email": "jane@example.com", "principal": "app-1", "filter_column": "location",
        "allowed_value": "MN", "scope_column": "company_key", "scope_value": "ex", "principal_type": "Service principals", "groups": ["g1"],
        "tags": ["t2", "t3"],
    }  # fmt: skip
    return VerifiedAccessRequest(**{**values, **changes})


def rule(extra: str = "", **changes) -> str:
    """One rule's text with the request's key fields, then `extra` lines."""
    keys = {**dict(display_name="svc-jane", user_email="jane@example.com", principal="app-1", filter_column="location", allowed_value="MN"), **changes}
    keys.update({k: v for k, v in dict(scope_column="company_key", scope_value="ex", principal_type="Service principals").items() if k not in changes})
    lines = [f"    {key}: {value}\n" for key, value in keys.items()]
    lines[0] = "  - " + lines[0].lstrip()
    return "".join(lines) + extra


BOB = "  - display_name: bob\n    user_email: bob@example.com\n"


def test_upsert_appends_the_rule_when_no_rule_has_its_key():
    base = "rules:\n" + BOB

    assert upsert(base, request()) == base + format_rules_entry(request())


def test_upsert_appends_after_a_file_without_a_trailing_newline():
    base = "rules:\n" + BOB.rstrip("\n")

    assert upsert(base, request()) == base + "\n" + format_rules_entry(request())


@pytest.mark.parametrize(
    "content",
    ["rules: []\n", "rules: [{user_email: bob@example.com}]\n", "rules:\n" + BOB + "...\n"],
    ids=["empty-flow", "flow-list", "document-end"],
)
def test_upsert_refuses_a_file_it_cannot_add_a_rule_to_the_end_of_instead_of_writing_text_that_does_not_parse(content):
    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request())


def test_upsert_adds_groups_and_tags_to_the_rule_with_the_same_key_and_keeps_its_formatting():
    content = "rules:\n" + BOB + rule("    groups: [g0]  # by hand\n    tags: ['t1', t2]\n") + "  - user_email: carol@example.com\n"

    expected = "rules:\n" + BOB + rule("    groups: [g0, g1]  # by hand\n    tags: ['t1', t2, t3]\n") + "  - user_email: carol@example.com\n"
    assert upsert(content, request()) == expected


def test_upsert_changes_nothing_when_the_rule_already_holds_the_values():
    content = "rules:\n" + rule("    groups: [g1, g0]\n    tags:\n      - t3\n      - t2\n")

    assert upsert(content, request()) == content


def test_upsert_is_idempotent():
    once = upsert("rules:\n" + rule("    groups: [g0]\n    tags: []\n"), request())

    assert upsert(once, request()) == once


def test_upsert_lists_every_value_once():
    content = "rules:\n" + rule("    groups: [g1, g1]\n    tags: [t2, t2]\n")

    assert upsert(content, request(tags=["t2", "t3", "t3"])) == "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n")


def test_upsert_replaces_a_block_list_and_an_empty_value_with_a_flow_list():
    content = "rules:\n" + rule("    groups:\n      - g0\n      - g9\n    tags:\n") + BOB

    assert upsert(content, request()) == "rules:\n" + rule("    groups: [g0, g9, g1]\n    tags: [t2, t3]\n") + BOB


def test_upsert_adds_the_keys_a_rule_does_not_have_after_its_last_line():
    content = "rules:\n" + rule("    note: kept  # trailing\n") + BOB

    assert upsert(content, request()) == "rules:\n" + rule("    note: kept  # trailing\n    groups: [g1]\n    tags: [t2, t3]\n") + BOB


def test_upsert_adds_missing_keys_to_the_last_rule_of_a_file_without_a_trailing_newline():
    content = "rules:\n" + rule().rstrip("\n")

    assert upsert(content, request(tags=[])) == "rules:\n" + rule("    groups: [g1]\n").rstrip("\n")


def test_upsert_keeps_the_line_endings_of_the_file():
    content = ("rules:\n" + rule()).replace("\n", "\r\n")

    assert upsert(content, request(tags=[])) == ("rules:\n" + rule("    groups: [g1]\n")).replace("\n", "\r\n")


def test_upsert_reads_the_email_ignoring_case_and_the_other_key_fields_exactly():
    content = "rules:\n" + rule("    tags: [t1]\n", user_email="JANE@Example.com") + rule("    tags: [t9]\n", allowed_value="CO")

    result = upsert(content, request(tags=["t2"], groups=[]))

    assert result == "rules:\n" + rule("    tags: [t1, t2]\n", user_email="JANE@Example.com") + rule("    tags: [t9]\n", allowed_value="CO")


@pytest.mark.parametrize("field", ["display_name", "principal", "filter_column", "allowed_value", "scope_column", "scope_value", "principal_type"])
def test_upsert_appends_a_rule_of_its_own_when_one_key_field_differs(field):
    content = "rules:\n" + rule("    tags: [t1]\n", **{field: "other"})

    assert upsert(content, request()) == content + format_rules_entry(request())


def test_upsert_works_on_text_with_characters_outside_ascii():
    content = "rules:\n  - display_name: ünï\n    user_email: jane@example.com\n    tags: [é]\n" + rule("    tags: [t1]\n")

    assert upsert(content, request(groups=[], tags=["ü"])).endswith("tags: [t1, ü]\n")


def test_upsert_edits_with_the_pure_python_loader_too(monkeypatch):
    monkeypatch.setattr(rules_yaml, "_LOADER", yaml.SafeLoader)
    content = "rules:\n" + rule("    tags:\n      - t1\n") + BOB

    assert upsert(content, request(groups=[])) == "rules:\n" + rule("    tags: [t1, t2, t3]\n") + BOB


@pytest.mark.parametrize(
    "lists",
    ["    tags: {a: b}\n", "    groups: [[x]]\n", "    tags: plain\n"],
    ids=["mapping", "nested-list", "text"],
)
def test_upsert_refuses_a_rule_with_the_identity_whose_list_is_not_a_list_of_texts(lists):
    content = "rules:\n" + rule(lists)

    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request())


def test_upsert_appends_instead_of_editing_a_rule_written_as_a_flow_mapping():
    content = "rules:\n" + FLOW_RULE

    assert upsert(content, request(tags=["t9"])) == content + format_rules_entry(request(tags=["t9"]))


def test_upsert_leaves_the_text_alone_when_a_flow_rule_already_holds_everything_asked_for():
    content = "rules:\n" + FLOW_RULE

    assert upsert_rule(content, request()) == RuleUpsert(content, duplicated=False)


def test_upsert_refuses_a_file_that_is_not_yaml():
    with pytest.raises(CheckUnavailableError):
        upsert_rule("rules: [unclosed\n", request())


def test_rule_values_collects_the_groups_and_tags_of_every_rule_with_the_key():
    content = "rules:\n" + rule("    groups: [g1]\n    tags: [t1]\n") + rule("    groups: [g2, g1]\n") + rule("    tags: [x]\n", allowed_value="CO")

    assert rule_values(content, request()) == (["g1", "g2"], ["t1"])


def test_rule_values_is_none_when_no_rule_has_the_key():
    assert rule_values("rules:\n" + BOB, request()) is None


def test_rule_values_refuses_a_rule_it_cannot_read_the_lists_of():
    with pytest.raises(CheckUnavailableError):
        rule_values("rules:\n" + rule("    tags: {a: b}\n"), request())


def test_the_rule_key_is_every_field_but_the_groups_and_tags():
    assert request(groups=["a"], tags=["b"]).rule_key() == request(groups=[], tags=[], user_email="JANE@example.com ").rule_key()
    assert request(scope_value="other").rule_key() != request().rule_key()


def test_withdraw_takes_off_only_what_nothing_else_grants():
    content = "rules:\n" + rule("    groups: [g0, g1]\n    tags: ['t1', t2, t3]  # by hand\n") + BOB

    result = withdraw_rule(content, request(), (["g0"], ["t1", "t2"]))

    assert result == "rules:\n" + rule("    groups: [g0]\n    tags: ['t1', t2]  # by hand\n") + BOB


def test_withdraw_changes_nothing_when_everything_is_granted_by_others():
    content = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n")

    assert withdraw_rule(content, request(), (["g1"], ["t2", "t3"])) == content


def test_withdraw_deletes_a_rule_that_is_left_with_nothing_and_that_nothing_else_has():
    content = "rules:\n" + BOB + rule("    groups: [g1]\n    tags: [t2, t3]\n") + "  - user_email: carol@example.com\n"

    assert withdraw_rule(content, request(), None) == "rules:\n" + BOB + "  - user_email: carol@example.com\n"


def test_withdraw_undoes_an_upsert_that_appended():
    base = "rules:\n" + BOB

    assert withdraw_rule(upsert(base, request()), request(), None) == base


def test_withdraw_undoes_an_upsert_that_extended_a_rule():
    base = "rules:\n" + rule("    groups: [g0]\n    tags: ['t1']\n")

    assert withdraw_rule(upsert(base, request()), request(), (["g0"], ["t1"])) == base


def test_withdraw_leaves_a_rule_that_still_holds_values_nobody_accounts_for():
    content = "rules:\n" + rule("    groups: [g1, by-hand]\n    tags: [t2, t3]\n")

    assert withdraw_rule(content, request(), None) == "rules:\n" + rule("    groups: [by-hand]\n    tags: []\n")


def test_withdraw_refuses_to_delete_a_rule_with_keys_other_than_an_approval_writes():
    content = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n    expires: 2027-01-01\n")

    with pytest.raises(RuleNotRemovableError):
        withdraw_rule(content, request(), None)


@pytest.mark.parametrize("lists", ["    tags: {a: b}\n", "    groups: plain\n"], ids=["mapping", "text"])
def test_withdraw_refuses_a_rule_whose_lists_are_not_lists_of_texts(lists):
    with pytest.raises(RuleNotRemovableError):
        withdraw_rule("rules:\n" + rule(lists), request(), None)


def test_withdraw_refuses_a_rule_that_is_not_a_list_item_of_its_own():
    content = "rules:\n  -\n    display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n    filter_column: location\n" \
        "    allowed_value: MN\n    scope_column: company_key\n    scope_value: ex\n    principal_type: Service principals\n"

    with pytest.raises(RuleNotRemovableError):
        withdraw_rule(content, request(groups=[], tags=[]), None)


def test_withdraw_deletes_the_last_rule_of_a_file_without_a_trailing_newline():
    content = "rules:\n" + BOB + rule().rstrip("\n")

    assert withdraw_rule(content, request(groups=[], tags=[]), None) == "rules:\n" + BOB


def test_a_rule_whose_values_the_texts_grant_together_is_explained():
    content = "rules:\n" + rule("    groups: [g1, g2]\n    tags: [t1, t2]\n")
    texts = ["rules:\n" + rule("    groups: [g1]\n    tags: [t1]\n"), format_rules_entry(request(groups=["g2"], tags=["t2"]))]

    assert has_unexplained_rule(content, "jane@example.com", texts) is False


def test_a_rule_with_a_value_no_text_grants_is_unexplained():
    content = "rules:\n" + rule("    groups: [g1]\n    tags: [t1, by-hand]\n")

    assert has_unexplained_rule(content, "jane@example.com", ["rules:\n" + rule("    groups: [g1]\n    tags: [t1]\n")]) is True


def test_a_rule_with_keys_its_sources_do_not_have_is_unexplained():
    content = "rules:\n" + rule("    groups: [g1]\n    tags: []\n    expires: 2027-01-01\n")

    assert has_unexplained_rule(content, "jane@example.com", ["rules:\n" + rule("    groups: [g1]\n    tags: []\n")]) is True
    assert has_unexplained_rule(content, "jane@example.com", [content]) is False


def test_a_rule_whose_lists_are_not_lists_of_texts_is_unexplained():
    content = "rules:\n" + rule("    tags: {a: b}\n")

    assert has_unexplained_rule(content, "jane@example.com", [content]) is True


RECURSIVE = "rules: &rules [*rules]\n"
FANNING_OUT = "a: &a [x, x]\nb: &b [*a, *a]\nrules:\n  - user_email: jane@example.com\n    tags: *b\n"
MALFORMED_SCALAR = "rules:\n  - user_email: jane@example.com\n    principal: app-1\n    expires: 2026-13-01\n"


SHADOWED = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n") + "rules:\n" + BOB
SHADOWED_IN_RULE = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n    tags: [other]\n")
MERGED_RULES = "<<: {rules: [{user_email: jane@example.com, groups: [g0], tags: [t0]}]}\nrules: []\n"
MERGED_RULE = "rules:\n  - <<: {groups: [g0]}\n    user_email: jane@example.com\n    groups: []\n    tags: []\n"
EXPLICIT_MERGE = "!!merge <<: {rules: [{user_email: jane@example.com}]}\nrules: []\n"


@pytest.mark.parametrize(
    "content",
    [RECURSIVE, FANNING_OUT, MALFORMED_SCALAR, "rules: [unclosed\n", SHADOWED, SHADOWED_IN_RULE, MERGED_RULES, MERGED_RULE, EXPLICIT_MERGE],
    ids=["recursive-alias", "fan-out", "bad-value", "not-yaml", "shadowed-rules-list", "repeated-key-in-a-rule", "merged-rules", "merged-in-a-rule",
         "explicit-merge-tag"],
)
def test_a_file_that_cannot_be_read_cannot_be_verified_or_edited(content):
    assert has_unexplained_rule(content, "jane@example.com", ["rules:\n" + ENTRY]) is True
    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request())
    with pytest.raises(CheckUnavailableError):
        rule_values(content, request())
    with pytest.raises(CheckUnavailableError):
        withdraw_rule(content, request(), None)


def test_upsert_says_nothing_was_duplicated_when_it_edited_or_appended_a_new_rule():
    assert upsert_rule("rules:\n" + rule("    tags: [t1]\n"), request()).duplicated is False
    assert upsert_rule("rules:\n" + BOB, request()).duplicated is False


def test_upsert_says_so_when_it_had_to_add_a_second_rule_for_the_same_identity():
    content = "rules:\n" + FLOW_RULE

    assert upsert_rule(content, request(tags=["t9"])) == RuleUpsert(content + format_rules_entry(request(tags=["t9"])), duplicated=True)


@pytest.mark.parametrize("lists", ["    tags:\n      -\n      - t1\n", "    groups: [null-in-flow, ~]\n"], ids=["null-item-in-a-block-list", "null-item-in-a-flow-list"])
def test_upsert_refuses_a_rule_with_the_identity_that_holds_a_null_item(lists):
    with pytest.raises(CheckUnavailableError):
        upsert_rule("rules:\n" + rule(lists), request())


def test_upsert_rewrites_a_list_and_adds_a_missing_key_of_the_same_rule_in_one_pass():
    content = "rules:\n" + rule("    tags: [t1]  # kept\n") + BOB

    assert upsert(content, request()) == "rules:\n" + rule("    tags: [t1, t2, t3]  # kept\n    groups: [g1]\n") + BOB


def test_upsert_ends_a_block_list_at_its_last_item_before_the_next_key():
    content = "rules:\n" + rule("    tags:\n      - t1\n    note: x\n")

    assert upsert(content, request(groups=[])) == "rules:\n" + rule("    tags: [t1, t2, t3]\n    note: x\n")


def test_every_field_of_a_request_but_its_groups_and_tags_is_part_of_its_rule_key():
    keys = {key for key, _ in request().field_items()}

    assert set(AccessControlConfigs.RULE_KEY_FIELDS) == keys - set(AccessControlConfigs.RULE_VALUE_FIELDS)


def test_a_request_is_found_by_its_key_in_the_rule_it_wrote():
    assert rule_values(upsert("rules:\n", request()), request()) == (["g1"], ["t2", "t3"])


def test_the_same_text_is_parsed_once_however_often_it_is_read(monkeypatch):
    calls = []
    real = rules_yaml.compose
    monkeypatch.setattr(rules_yaml, "compose", lambda text: calls.append(1) or real(text))
    content = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n")

    rule_values(content, request())
    withdraw_rule(content, request(), (["g1"], ["t2", "t3"]))
    has_unexplained_rule(content, "jane@example.com", [content])

    assert len(calls) == 1


@pytest.mark.parametrize(
    "indicator, value",
    [("|-", "Service principals"), ("|", "Service principals\n"), ("|+", "Service principals\n"), (">", "Service principals\n")],
    ids=["strip", "clip", "keep", "folded"],
)
def test_withdraw_deletes_a_rule_whose_last_field_is_a_block_scalar_without_taking_the_next_rules_first_line(indicator, value):
    first = (
        "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n    filter_column: location\n    allowed_value: MN\n"
        f"    scope_column: company_key\n    scope_value: ex\n    groups: [g1]\n    tags: [t2, t3]\n    principal_type: {indicator}\n      Service principals\n"
    )
    content = "rules:\n" + first + BOB

    assert withdraw_rule(content, request(principal_type=value), None) == "rules:\n" + BOB


def test_upsert_keeps_a_block_list_item_that_a_flow_list_would_split():
    content = "rules:\n" + rule("    groups:\n      - sales,west\n    tags: [t2, t3]\n")

    rules = yaml.safe_load(upsert(content, request()))["rules"]

    assert rules[0]["groups"] == ["sales,west", "g1"]


@pytest.mark.parametrize("item", ["a,b", "x]y", "x}y"], ids=["comma", "bracket", "brace"])
def test_upsert_keeps_every_existing_item_a_flow_list_would_read_differently(item):
    content = "rules:\n" + rule(f"    groups:\n      - {item}\n    tags: [t2, t3]\n")

    assert yaml.safe_load(upsert(content, request()))["rules"][0]["groups"] == [item, "g1"]


def test_upsert_repeated_after_the_fallback_appended_leaves_the_text_unchanged():
    content = "rules:\n" + FLOW_RULE
    appended = upsert_rule(content, request(tags=["t9"]))

    assert appended.duplicated is True
    assert upsert_rule(appended.text, request(tags=["t9"])).text == appended.text


FLOW_RULE = (
    "  - {display_name: svc-jane, user_email: jane@example.com, principal: app-1, filter_column: location, allowed_value: MN, "
    "scope_column: company_key, scope_value: ex, principal_type: Service principals, groups: [g1], tags: [t2, t3]}\n"
)


def test_withdraw_leaves_a_flow_rule_of_the_base_branch_alone_when_it_holds_nothing_to_take_off():
    base = "rules:\n" + FLOW_RULE
    approved = upsert(base, request())

    result = withdraw_rule(approved, request(), (["g1"], ["t2", "t3"]))

    assert result.startswith(base)
    assert yaml.safe_load(result)["rules"][0]["tags"] == ["t2", "t3"]


def test_withdraw_refuses_a_flow_rule_that_holds_something_to_take_off():
    with pytest.raises(RuleNotRemovableError):
        withdraw_rule("rules:\n" + FLOW_RULE, request(), ([], []))


def test_upsert_adds_a_missing_list_after_a_block_scalar_without_touching_the_next_rule():
    first = (
        "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n    filter_column: location\n    allowed_value: MN\n"
        "    scope_column: company_key\n    scope_value: ex\n    principal_type: |-\n      Service principals\n"
    )

    rules = yaml.safe_load(upsert("rules:\n" + first + BOB, request()))["rules"]

    assert rules[0]["groups"] == ["g1"]
    assert rules[1] == {"display_name": "bob", "user_email": "bob@example.com"}


def test_a_removal_that_changes_another_rule_is_refused_even_when_the_rule_count_fits():
    before = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n") + BOB
    after = "rules:\n    user_email: bob@example.com\n"

    with pytest.raises(RuleNotRemovableError):
        rule_edits._checked_removal(before, after, request().rule_key(), 1)


def test_a_removal_that_changes_only_the_rule_is_accepted():
    before = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n") + BOB

    assert rule_edits._checked_removal(before, "rules:\n" + BOB, request().rule_key(), 1) == "rules:\n" + BOB


@pytest.mark.parametrize("name", ["true", "123", "null", "1.5", "2026-01-01", "yes"], ids=["bool", "int", "null", "float", "date", "yes"])
def test_a_requested_name_that_yaml_would_read_as_another_type_is_written_as_a_text(name):
    content = "rules:\n" + rule("    groups: [g0]\n    tags: [t1]\n")

    loaded = yaml.safe_load(upsert(content, request(groups=[name], tags=[name])))["rules"][0]

    assert loaded["groups"] == ["g0", name]
    assert loaded["tags"] == ["t1", name]


@pytest.mark.parametrize("item", ["true", "123", "null"])
def test_a_list_with_an_item_yaml_reads_as_another_type_is_refused_not_edited(item):
    content = "rules:\n" + rule(f"    groups: [{item}]\n    tags: [t1]\n")

    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request())


HEAD = "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n    filter_column: location\n    allowed_value: MN\n"


def test_upsert_adds_a_missing_list_after_a_block_mapping_without_touching_the_next_rule():
    first = HEAD + "    scope_column: company_key\n    scope_value: ex\n    principal_type: Service principals\n    note:\n      owner: team\n"
    second = rule("    groups: [g1]\n    tags: [t2, t3]\n")
    content = "rules:\n" + first + BOB + second

    rules = yaml.safe_load(upsert(content, request(tags=["t2", "t3", "t9"])))["rules"]

    assert rules[0]["groups"] == ["g1"]
    assert rules[0]["note"] == {"owner": "team"}
    assert rules[1] == {"display_name": "bob", "user_email": "bob@example.com"}


def test_upsert_refuses_an_edit_that_changed_a_rule_with_another_key(monkeypatch):
    content = "rules:\n" + rule("    groups: [g0]\n    tags: [t1]\n") + BOB
    real = rule_edits._list_edits
    monkeypatch.setattr(rule_edits, "_list_edits", lambda text, r, lists: [*real(text, r, lists), (len(text), len(text), "  - user_email: eve@example.com\n")])

    result = upsert_rule(content, request())

    assert result.duplicated is True
    assert result.text == content + format_rules_entry(request())


@pytest.mark.parametrize("name", ["true", "123", "null", "a,b"])
def test_a_rule_written_for_a_name_yaml_would_misread_holds_it_as_a_text(name):
    entry = format_rules_entry(request(groups=[name], tags=[name]))

    assert yaml.safe_load("rules:\n" + entry)["rules"][0]["tags"] == [name]
    assert rule_values("rules:\n" + entry, request(groups=[name], tags=[name])) == ([name], [name])


def test_cancelling_one_of_two_requests_is_not_refused_because_the_other_holds_a_name_yaml_would_misread():
    base = "rules:\n" + rule("    groups: [g0]\n    tags: [t0]\n")
    a = request(ticket_id="CENG-1", groups=[], tags=["true"])
    b = request(ticket_id="CENG-1", groups=[], tags=["normal"])
    branch = upsert(upsert(base, a), b)

    after = withdraw_rule(branch, b, (["g0"], ["t0", "true"]))

    assert has_unexplained_rule(after, "jane@example.com", [base, format_rules_entry(a)]) is False


def test_a_rule_that_lost_its_last_extra_key_is_not_explained_by_the_base_rule_that_has_it():
    base = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n    expires: 2027-01-01\n")
    branch = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n")

    assert has_unexplained_rule(branch, "jane@example.com", [base]) is True


def test_a_rule_with_no_extra_keys_is_explained_by_a_request_that_has_none_even_next_to_a_base_rule_that_has_some():
    base = "rules:\n" + rule("    groups: [g1]\n    tags: [t2]\n    expires: 2027-01-01\n")
    entry = format_rules_entry(request())
    branch = "rules:\n" + entry

    assert has_unexplained_rule(branch, "jane@example.com", [base, entry]) is False


def test_upsert_refuses_to_add_a_rule_to_a_list_that_is_not_the_one_the_other_rules_are_in():
    content = "other:\n" + BOB + "tables:\n  t:\n" + rule("    groups: [g0]\n    tags: [t0]\n", user_email="carol@example.com") + "metadata:\n"

    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request(display_name="svc-new", user_email="new@example.com"))


def test_upsert_adds_a_rule_to_the_list_the_other_rules_are_in():
    content = "metadata: {a: 1}\ntables:\n  t:\n" + rule("    groups: [g0]\n    tags: [t0]\n")

    rules = yaml.safe_load(upsert(content, request(display_name="svc-new", user_email="new@example.com")))["tables"]["t"]

    assert [r["user_email"] for r in rules] == ["jane@example.com", "new@example.com"]


@pytest.mark.parametrize(
    ("base_extra", "branch_extra"),
    [("enabled: false", 'enabled: "false"'), ("count: 3", 'count: "3"'), ("note: null", 'note: "null"'), ("when: 2027-01-01", 'when: "2027-01-01"')],
    ids=["bool", "int", "null", "date"],
)
def test_a_rule_whose_extra_key_changed_type_is_not_explained_by_the_original(base_extra, branch_extra):
    base = "rules:\n" + rule(f"    groups: [g1]\n    tags: [t2]\n    {base_extra}\n")
    branch = "rules:\n" + rule(f"    groups: [g1]\n    tags: [t2]\n    {branch_extra}\n")

    assert has_unexplained_rule(branch, "jane@example.com", [base]) is True
    assert has_unexplained_rule(base, "jane@example.com", [base]) is False


@pytest.mark.parametrize("content", ["rules: []\nmetadata:\n", "rules: {}\nmetadata:\n", "rules:\nmetadata:\n"], ids=["empty-list", "empty-mapping", "two-null-keys"])
def test_upsert_refuses_to_guess_where_the_first_rule_goes_when_the_text_has_several_empty_places(content):
    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request())


def test_upsert_puts_the_first_rule_in_the_only_empty_place():
    content = "metadata: {a: 1}\ntables:\n  t:\n"

    assert yaml.safe_load(upsert(content, request()))["tables"]["t"][0]["user_email"] == "jane@example.com"


def test_a_request_next_to_an_unreadable_base_rule_is_refused_so_it_is_never_published_without_a_way_back():
    base = "rules:\n" + rule("    groups: [g1]\n    tags: plain\n")

    with pytest.raises(CheckUnavailableError):
        upsert_rule(base, request())


@pytest.mark.parametrize(
    ("lists", "unreadable"),
    [("    tags: plain\n", True), ("    groups: [true]\n", True), ("    tags: [t1]\n", False)],
    ids=["text", "bool-item", "readable"],
)
def test_a_rule_for_the_email_with_lists_that_are_not_texts_is_unreadable(lists, unreadable):
    content = "rules:\n" + rule(lists) + BOB

    assert has_unreadable_rule(content, "Jane@Example.com") is unreadable
    assert has_unreadable_rule(content, "bob@example.com") is False


@pytest.mark.parametrize("value", ["Store #1", "ON", "NO", "a: b", "O'Hare", "null", "123", "x,y", "[z]"])
def test_a_rule_written_for_a_value_yaml_would_misread_is_found_again_by_a_retry_and_a_cancel(value):
    v = request(allowed_value=value, scope_value=value)
    first = upsert("rules:\n", v)

    loaded = yaml.safe_load(first)["rules"][0]
    assert (loaded["allowed_value"], loaded["scope_value"]) == (value, value)
    assert upsert(first, v) == first
    assert withdraw_rule(first, v, None) == "rules:\n"
    assert has_unexplained_rule(first, "jane@example.com", [first]) is False


@pytest.mark.parametrize("typed", ["123", "true", "1.5", "2026-01-01"], ids=["int", "bool", "float", "date"])
def test_a_rule_whose_identity_value_is_a_number_or_boolean_is_not_the_rule_of_a_request_naming_that_text(typed):
    typed_rule = rule("    groups: [g0]\n    tags: [t0]\n", allowed_value=typed)
    content = "rules:\n" + typed_rule

    result = upsert(content, request(allowed_value=typed, groups=["g1"], tags=["t2"]))

    assert result.startswith(content)  # the hand-written rule is left alone and the request is a rule of its own, with the value quoted
    assert f'allowed_value: "{typed}"' in result[len(content):]


def test_a_rule_edited_by_hand_to_a_number_is_not_explained_by_the_base_rule_with_that_text():
    base = "rules:\n" + rule("    groups: [g1]\n    tags: [t2]\n", allowed_value='"123"')
    branch = "rules:\n" + rule("    groups: [g1]\n    tags: [t2]\n", allowed_value="123")

    assert has_unexplained_rule(branch, "jane@example.com", [base]) is True
    assert has_unexplained_rule(base, "jane@example.com", [base]) is False


@pytest.mark.parametrize("spelling", ["null", "NULL", "Null", "~", ""], ids=["null", "NULL", "Null", "tilde", "empty"])
def test_a_rule_with_a_null_identity_value_is_not_the_rule_of_a_request_naming_the_text_null(spelling):
    null_rule = rule("    groups: [g0]\n    tags: [t0]\n", allowed_value=spelling)
    content = "rules:\n" + null_rule

    for text in ("null", "NULL", "Null", "~"):
        result = upsert(content, request(allowed_value=text, groups=["g1"], tags=["t2"]))

        assert result.startswith(content)  # the null rule is left alone; the request is a rule of its own with the text quoted
        assert f'allowed_value: "{text}"' in result[len(content):]


@pytest.mark.parametrize("spelling", ["null", "~", ""], ids=["null", "tilde", "empty"])
def test_a_rule_with_a_null_value_is_explained_by_a_copy_of_itself_and_not_by_the_rule_with_the_text(spelling):
    base = "rules:\n" + rule("    groups: [g1]\n    tags: [t2]\n", allowed_value=spelling)
    text_rule = "rules:\n" + rule("    groups: [g1]\n    tags: [t2]\n", allowed_value='"null"')

    assert has_unexplained_rule(base, "jane@example.com", [base]) is False
    assert has_unexplained_rule(base, "jane@example.com", [text_rule]) is True
    assert has_unexplained_rule(text_rule, "jane@example.com", [base]) is True


def test_an_unchanged_base_rule_with_a_number_as_identity_is_explained_by_the_base_but_not_once_edited():
    base = "rules:\n" + rule("    groups: [g1]\n    tags: [t2]\n", allowed_value="123")
    edited = "rules:\n" + rule("    groups: [g1]\n    tags: [t2]\n", allowed_value="456")
    quoted = "rules:\n" + rule("    groups: [g1]\n    tags: [t2]\n", allowed_value='"123"')

    assert has_unexplained_rule(base, "jane@example.com", [base]) is False
    assert has_unexplained_rule(edited, "jane@example.com", [base]) is True
    assert has_unexplained_rule(quoted, "jane@example.com", [base]) is True  # the text "123" is not the number 123


def test_approving_and_cancelling_next_to_a_base_rule_with_a_numeric_identity_leaves_that_rule_explained():
    base = "rules:\n" + rule("    groups: [g0]\n    tags: [t0]\n", allowed_value="123")
    entry_request = request(allowed_value="MN", groups=["g1"], tags=["t2"])

    approved = upsert(base, entry_request)
    cancelled = withdraw_rule(approved, entry_request, None)

    assert cancelled == base
    assert has_unexplained_rule(cancelled, "jane@example.com", [base]) is False


def test_an_edit_to_a_rule_with_a_numeric_identity_is_seen_as_a_change_of_another_rule():
    before = "rules:\n" + rule("    groups: [g0]\n    tags: [t0]\n", allowed_value="123")
    after = "rules:\n" + rule("    groups: [g0]\n    tags: [t0]\n", allowed_value="456")

    assert rule_edits._others_read_the_same(before, after, request().rule_key()) is False


def test_a_rule_whose_filter_value_differs_by_whitespace_is_a_rule_of_its_own():
    spaced = rule("    groups: [g0]\n    tags: [t0]\n", allowed_value='" MN"', scope_value='"ex "')
    content = "rules:\n" + spaced

    result = upsert(content, request(groups=["g1"], tags=["t2"]))

    assert result.startswith(content)  # the spaced rule keeps its lists; the request is appended as a rule of its own
    assert result != content
    assert withdraw_rule(result, request(groups=["g1"], tags=["t2"]), None) == content
    assert request(allowed_value=" MN").rule_key() != request().rule_key()


def test_an_upsert_of_a_rule_ending_in_a_keep_chomp_block_scalar_leaves_the_scalar_with_its_trailing_blank_lines():
    base = "rules:\n" + rule("    note: |+\n      hello\n\n\n")
    for tail in ("", BOB):
        content = base + tail

        result = upsert(content, request(groups=["g1"], tags=["t2"]))

        before, after = yaml.safe_load(content)["rules"][0], yaml.safe_load(result)["rules"][0]
        assert after["note"] == before["note"] == "hello\n\n\n"
        assert after["groups"] == ["g1"] and after["tags"] == ["t2"]
        assert yaml.safe_load(withdraw_rule(result, request(groups=["g1"], tags=["t2"]), ([], [])))["rules"][0]["note"] == "hello\n\n\n"


def test_a_key_repeated_in_different_mappings_is_not_a_repeated_key():
    content = "rules:\n" + rule("    groups: [g1]\n    tags: [t2, t3]\n") + BOB + "other:\n  rules: []\n"

    assert upsert_rule(content, request()).text == content


@pytest.mark.parametrize("depth", [300, 3000])
def test_a_text_nested_too_deeply_for_the_yaml_reader_is_quoted_not_an_error(depth):
    nested = "[" * depth + "x" + "]" * depth

    assert rules_yaml.flow_item(nested) == json.dumps(nested)
    assert rules_yaml.block_value(nested) == json.dumps(nested)
    assert yaml.safe_load(format_rules_entry(request(allowed_value=nested)))[0]["allowed_value"] == nested


def test_appending_after_a_last_value_that_is_a_block_scalar_with_no_line_break_is_refused_rather_than_changing_it():
    last_rule = (
        "  - display_name: svc-jane\n    user_email: jane@example.com\n    principal: app-1\n    filter_column: location\n    allowed_value: MN\n"
        "    scope_column: company_key\n    scope_value: ex\n    groups: [g1]\n    tags: [t2]\n    principal_type: |\n      Service principals"
    )
    content = "rules:\n" + last_rule

    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request(user_email="bob@example.com", display_name="bob"))
    assert upsert_rule(content + "\n", request(user_email="bob@example.com", display_name="bob")).text.startswith(content + "\n")


def test_appending_after_a_last_value_outside_the_rules_that_is_a_block_scalar_with_no_line_break_is_refused():
    content = "rules:\n" + BOB + "  - note: |\n      hello"

    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request())


@pytest.mark.parametrize("char", ["\u0085", "\u2028", "\u2029", "\x7f", "\x9f", "\ufffe"], ids=["nel", "line-sep", "paragraph-sep", "del", "c1", "noncharacter"])
def test_a_text_with_a_character_yaml_reads_as_a_line_break_or_refuses_is_written_escaped_and_reads_back_the_same(char):
    value = f"a{char}b"

    assert yaml.safe_load(f"[{rules_yaml.flow_item(value)}]") == [value]
    assert yaml.safe_load(f"k: {rules_yaml.block_value(value)}") == {"k": value}


@pytest.mark.parametrize("content", ["rules: [placeholder]\nmetadata:\n", "rules: placeholder\nmetadata:\n"], ids=["flow-list", "scalar"])
def test_the_first_rule_is_not_put_under_an_unrelated_empty_key_while_the_rules_key_holds_something_else(content):
    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request())


def test_the_first_rule_goes_to_the_rules_key_when_it_is_empty_and_another_key_is_too():
    # Two empty places, but the file names the one that holds rules.
    content = "metadata:\nrules:\n"

    assert yaml.safe_load(upsert(content, request()))["rules"][0]["user_email"] == "jane@example.com"


def test_a_rule_is_not_appended_to_a_trailing_list_of_mappings_with_a_user_email_that_is_not_the_rules_list():
    content = "rules:\n" + BOB + "metadata:\n  - user_email: audit@example.com\n"

    with pytest.raises(CheckUnavailableError):
        upsert_rule(content, request())


METADATA_ENTRY = (
    "metadata:\n  - user_email: jane@example.com\n    display_name: svc-jane\n    principal: app-1\n    filter_column: location\n    allowed_value: MN\n"
    "    scope_column: company_key\n    scope_value: ex\n    principal_type: Service principals\n"
)


@pytest.mark.parametrize("held", ["    groups: [g1]\n    tags: [t2, t3]\n", "    groups: [g0]\n    tags: [t0]\n"], ids=["covers-the-request", "holds-other-values"])
def test_a_mapping_outside_the_rules_list_with_the_requests_identity_is_neither_edited_nor_taken_for_the_grant(held):
    content = METADATA_ENTRY + held + "rules:\n" + BOB

    result = yaml.safe_load(upsert(content, request()))

    assert result["metadata"] == yaml.safe_load(content)["metadata"]
    assert [(r["user_email"], r.get("groups"), r.get("tags")) for r in result["rules"]] == [("bob@example.com", None, None), ("jane@example.com", ["g1"], ["t2", "t3"])]


def test_a_mapping_outside_the_rules_list_has_no_values_and_explains_nothing():
    content = METADATA_ENTRY + "    groups: [g1]\n    tags: [t2]\nrules:\n" + BOB

    assert rule_values(content, request()) is None
    assert has_unexplained_rule(content, "jane@example.com", []) is False


def test_a_quoted_key_that_reads_like_a_merge_key_is_an_ordinary_key():
    content = 'rules:\n' + rule('    "<<": x\n    groups: [g0]\n    tags: [t0]\n')

    assert yaml.safe_load(upsert(content, request()))["rules"][0]["groups"] == ["g0", "g1"]
