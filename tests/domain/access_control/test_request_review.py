import json
from pathlib import Path

import pytest

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError
from domain.access_control.request_review import build_review_input, parse_review, remaining_budget, review_instructions

LOCATIONS = [
    {"company_key": "acme_com", "location_market": "CO", "location": "Denver"},
    {"company_key": "acme_com", "location_market": "CO", "location": "Clinton"},
    {"company_key": "beta_com", "location_market": "MI", "location": "Detroit"},
]
TAGS = [{"tag_name": "sales"}, {"tag_name": " "}, {"tag_name": None}]
FIELDS = {
    "filter_column": "location",
    "allowed_value": "Clinton",
    "scope_column": "company_key",
    "scope_value": "acme_com",
    "principal_type": "Service principals",
    "groups": ["gpt-users"],
    "tags": ["sales"],
}


def rule(email, **overrides):
    return {
        "user_email": email,
        "filter_column": "location",
        "allowed_value": "Denver",
        "scope_column": "company_key",
        "scope_value": "acme_com",
        "principal_type": "Service principals",
        "groups": ["gpt-users"],
        "tags": "[sales, arches]",
        **overrides,
    }


def test_review_instructions_are_what_follows_the_first_separator_line():
    body = "# Title\n\nfor editors\n\n---\n\nYou review requests.\n\n---\n\nmore\n"

    assert review_instructions(body) == "You review requests.\n\n---\n\nmore"


@pytest.mark.parametrize("body", ["no separator at all", "intro\n---\n   \n"])
def test_review_instructions_refuse_a_skill_without_instructions(body):
    with pytest.raises(CheckUnavailableError):
        review_instructions(body)


def test_the_shipped_skill_has_instructions_for_the_model():
    body = (Path(__file__).parents[3] / "src" / "resources" / "skills" / "19_access_request_review.md").read_text()

    assert "You review data access requests" in review_instructions(body)
    assert f"name: {AccessControlConfigs.REVIEW_SKILL}\n" in body


def test_review_input_holds_the_shared_fields_each_persons_rules_the_company_and_its_convention():
    rules = [rule("Jane@Example.com"), rule("bob@example.com", filter_column="location_market"), rule("carol@example.com", scope_value="beta_com")]

    data = json.loads(build_review_input(FIELDS, ["jane@example.com"], rules, LOCATIONS, TAGS))

    assert data["shared"] == {**FIELDS}
    assert [r["user_email"] for r in data["requests"][0]["existing_rules"]] == ["jane@example.com"]
    assert data["requests"][0]["existing_rules_total"] == 1
    assert data["company"] == {
        "known": True,
        "allowed_value_is_a_location_of_it": True,
        "allowed_value_is_a_market_code_of_it": False,
        "allowed_value_is_a_location_of": ["acme_com"],
        "allowed_value_is_a_market_code_of": [],
        "tags_not_in_the_synced_tags": [],
        "lists_cut": False,
        "locations": ["Clinton", "Denver"],
        "market_codes": ["CO"],
        "all_tags": ["sales"],
    }
    assert len(data["company_rules"]) == 1
    assert "user_email" not in data["company_rules"][0]
    assert "bob@example.com" not in json.dumps(data)
    assert data["company_rules"][0]["tags"] == ["sales", "arches"]
    assert data["company_rules_total"] == 1
    assert data["usual"]["filter_column"] == {"location": 1, "location_market": 1}
    assert data["usual"]["tags"] == {"sales": 2, "arches": 2}


def test_review_input_says_when_the_company_key_is_not_in_the_synced_locations():
    data = json.loads(build_review_input({**FIELDS, "scope_value": "ghost_com"}, ["jane@example.com"], [], LOCATIONS, TAGS))

    assert data["company"]["known"] is False
    assert (data["company"]["locations"], data["company"]["market_codes"], data["company"]["all_tags"]) == ([], [], ["sales"])


def test_review_input_bounds_the_rules_and_the_length_of_every_value(monkeypatch):
    monkeypatch.setattr(AccessControlConfigs, "REVIEW_PERSON_RULES_MAX", 2)
    monkeypatch.setattr(AccessControlConfigs, "REVIEW_COMPANY_RULES_MAX", 3)
    rules = [rule("jane@example.com", allowed_value="x" * 1000) for _ in range(5)] + [rule(f"p{n}@example.com") for n in range(10)]

    data = json.loads(build_review_input(FIELDS, ["jane@example.com"], rules, LOCATIONS, TAGS))

    assert len(data["requests"][0]["existing_rules"]) == 2
    assert data["requests"][0]["existing_rules_total"] == 5
    assert len(data["requests"][0]["existing_rules"][0]["allowed_value"]) == 150
    assert (len(data["company_rules"]), data["company_rules_total"]) == (3, 10)


def test_parse_review_maps_notes_to_the_requested_emails_and_ignores_others():
    answer = {"reviews": [{"user_email": "Jane@Example.com", "notes": ["one", "two"]}, {"user_email": "stranger@example.com", "notes": ["x"]}]}

    assert parse_review(answer, ["jane@example.com", "bob@example.com"]) == {"jane@example.com": ["one", "two"]}


def test_parse_review_makes_every_note_one_bounded_line_of_plain_text():
    long = "word " * 200
    answer = {"reviews": [{"user_email": "jane@example.com", "notes": ["<!channel> hello\n<https://evil|click>  now", "", long]}]}

    notes = parse_review(answer, ["jane@example.com"])["jane@example.com"]

    assert notes[0] == "!channel hello https://evil|click now"
    assert len(notes) == 2 and len(notes[1]) == AccessControlConfigs.REVIEW_NOTE_MAX_CHARS and notes[1].endswith("…")


def test_parse_review_keeps_at_most_the_note_limit(monkeypatch):
    monkeypatch.setattr(AccessControlConfigs, "REVIEW_MAX_NOTES", 2)
    answer = {"reviews": [{"user_email": "jane@example.com", "notes": ["a", "b", "c"]}]}

    assert parse_review(answer, ["jane@example.com"]) == {"jane@example.com": ["a", "b"]}


@pytest.mark.parametrize("answer", [[], {"reviews": "x"}, {"other": 1}, None])
def test_parse_review_refuses_an_answer_of_the_wrong_shape(answer):
    with pytest.raises(CheckUnavailableError):
        parse_review(answer, ["jane@example.com"])


def test_parse_review_skips_an_entry_of_the_wrong_shape():
    answer = {"reviews": ["text", {"user_email": "jane@example.com", "notes": "not a list"}, {"user_email": "jane@example.com", "notes": ["ok"]}]}

    assert parse_review(answer, ["jane@example.com"]) == {"jane@example.com": ["ok"]}


def test_parse_review_merges_two_entries_for_one_email_up_to_the_note_limit(monkeypatch):
    monkeypatch.setattr(AccessControlConfigs, "REVIEW_MAX_NOTES", 3)
    answer = {"reviews": [{"user_email": "jane@example.com", "notes": ["a", "b"]}, {"user_email": "Jane@Example.com", "notes": ["c", "d"]}]}

    assert parse_review(answer, ["jane@example.com"]) == {"jane@example.com": ["a", "b", "c"]}


def test_the_usual_filter_columns_leave_out_rules_without_one():
    peers = [rule(f"p{n}@example.com", filter_column=None) for n in range(2)] + [rule("q@example.com")]

    data = json.loads(build_review_input(FIELDS, ["jane@example.com"], peers, LOCATIONS, TAGS))

    assert data["usual"]["filter_column"] == {"location": 1}


def test_groups_or_tags_that_are_neither_a_list_nor_text_read_as_none():
    data = json.loads(build_review_input(FIELDS, ["jane@example.com"], [rule("p@example.com", tags={"a": 1}, groups=7)], LOCATIONS, TAGS))

    assert data["company_rules"][0]["tags"] == [] and data["company_rules"][0]["groups"] == []


@pytest.mark.parametrize("notes", [[{"text": "unexpected access"}], ["fine", 7], [None]], ids=["object", "mixed", "null"])
def test_parse_review_leaves_out_an_email_whose_notes_are_not_all_text(notes):
    answer = {"reviews": [{"user_email": "jane@example.com", "notes": notes}]}

    assert parse_review(answer, ["jane@example.com"]) == {}


def test_parse_review_keeps_a_genuinely_empty_review_apart_from_a_malformed_one():
    assert parse_review({"reviews": [{"user_email": "jane@example.com", "notes": []}]}, ["jane@example.com"]) == {"jane@example.com": []}


@pytest.mark.parametrize("now, expected", [(0.0, 20.0), (90.0, 10.0), (97.5, 2.5)], ids=["limit", "what-is-left", "just-enough"])
def test_remaining_budget_is_the_limit_or_what_is_left_of_the_deadline(now, expected):
    assert remaining_budget(100.0, now, 20.0) == expected


@pytest.mark.parametrize("now", [99.0, 100.0, 120.0])
def test_remaining_budget_refuses_to_start_a_lookup_with_less_than_the_minimum_left(now):
    with pytest.raises(CheckUnavailableError, match="used up"):
        remaining_budget(100.0, now, 20.0)


def test_a_valid_email_longer_than_the_text_limit_still_matches_its_rules_and_the_models_answer():
    email = "a" * 160 + "@example.com"

    data = json.loads(build_review_input(FIELDS, [email], [rule(email.upper()), rule("bob@example.com")], LOCATIONS, TAGS))

    assert data["requests"][0]["user_email"] == email
    assert data["requests"][0]["existing_rules_total"] == 1
    assert parse_review({"reviews": [{"user_email": email, "notes": ["note"]}]}, [email]) == {email: ["note"]}


def test_the_answers_about_the_requested_value_are_computed_over_the_complete_data_not_the_cut_lists(monkeypatch):
    monkeypatch.setattr("domain.access_control.request_review._REFERENCE_MAX", 3)
    rows = [{"company_key": "acme_com", "location": f"Store {n:02d}", "location_market": "CO"} for n in range(10)]
    rows.append({"company_key": "beta_com", "location": "Store 09", "location_market": "MI"})
    fields = {**FIELDS, "allowed_value": "Store 09", "tags": ["sales", "ghost"]}

    company = json.loads(build_review_input(fields, ["jane@example.com"], [], rows, TAGS))["company"]

    assert company["locations"] == ["Store 00", "Store 01", "Store 02"] and company["lists_cut"] is True
    assert company["allowed_value_is_a_location_of_it"] is True
    assert company["allowed_value_is_a_location_of"] == ["acme_com", "beta_com"]
    assert company["tags_not_in_the_synced_tags"] == ["ghost"]


def test_the_lists_are_not_marked_cut_when_they_are_complete():
    assert json.loads(build_review_input(FIELDS, ["jane@example.com"], [], LOCATIONS, TAGS))["company"]["lists_cut"] is False
