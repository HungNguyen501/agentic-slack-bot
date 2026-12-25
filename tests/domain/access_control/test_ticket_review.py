import json
from pathlib import Path

import pytest

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError
from domain.access_control.request_review import review_instructions
from domain.access_control.ticket_review import build_ticket_input, issue_lines, parse_ticket_answer, ticket_instructions
from domain.skills.source import parse_skill_file

SKILL = Path(__file__).parents[3] / "src/resources/skills/19_access_request_review.md"


def issue(**changes) -> dict:
    values = {"title": "Access for Jane", "description": "Clinton only", "status": "Todo", "url": "https://linear.app/acme/issue/CENG-1/access-for-jane"}
    return {**values, **changes}


def test_the_shipped_skill_has_the_ticket_instructions():
    body = parse_skill_file(SKILL).body

    instructions = ticket_instructions(body)
    assert all(f"`{code}`" in instructions for code in AccessControlConfigs.TICKET_MISMATCHES)


def test_the_request_review_is_not_given_the_ticket_instructions():
    instructions = review_instructions(parse_skill_file(SKILL).body)

    assert "mismatches" not in instructions


@pytest.mark.parametrize("body", ["no block", "```ticket-instructions\n \n```"])
def test_missing_ticket_instructions_are_refused(body):
    with pytest.raises(CheckUnavailableError):
        ticket_instructions(body)


def test_the_model_input_holds_the_ticket_and_the_request_and_cuts_long_text(monkeypatch):
    monkeypatch.setattr(AccessControlConfigs, "TICKET_TEXT_MAX", 4)

    data = json.loads(build_ticket_input(issue(), {"allowed_value": "Clinton", "groups": ["g"]}, ["jane@example.com"]))

    assert data["ticket"] == {"title": "Acce [cut]", "description": "Clin [cut]", "status": "Todo"}
    assert (data["request"]["user_emails"], data["request"]["allowed_value"], data["request"]["groups"]) == (["jane@example.com"], "Clinton", ["g"])


def test_only_known_codes_become_lines_and_nothing_the_model_wrote_is_kept():
    answer = {
        "reviews": [
            {"user_email": "Jane@Example.com", "mismatches": ["value", "person"], "note": "secret ticket text"},
            {"user_email": "bob@example.com", "mismatches": []},
            {"user_email": "eve@example.com", "mismatches": ["the ticket says: secret"]},
            {"user_email": "stranger@example.com", "mismatches": []},
        ]
    }

    notes = parse_ticket_answer(answer, ["jane@example.com", "bob@example.com", "eve@example.com"])

    assert notes == {
        "jane@example.com": [":ticket: the ticket does not name this person", ":ticket: the ticket names different locations or markets"],
        "bob@example.com": [AccessControlConfigs.NOTE_TICKET_MATCH],
        "eve@example.com": [AccessControlConfigs.TICKET_UNCHECKED],
    }


def test_an_unknown_code_keeps_the_known_ones_and_says_unchecked():
    notes = parse_ticket_answer({"reviews": [{"user_email": "a@x.com", "mismatches": ["person", "made_up"]}]}, ["a@x.com"])

    assert notes["a@x.com"] == [":ticket: the ticket does not name this person", AccessControlConfigs.TICKET_UNCHECKED]


def test_a_later_entry_cannot_turn_a_mismatch_into_a_match():
    reviews = [{"user_email": "a@x.com", "mismatches": ["person"]}, {"user_email": "a@x.com", "mismatches": []}]

    assert parse_ticket_answer({"reviews": reviews}, ["a@x.com"]) == {"a@x.com": [":ticket: the ticket does not name this person"]}


@pytest.mark.parametrize("entry", [{}, {"user_email": "a@x.com"}, {"user_email": "a@x.com", "mismatches": "person"}])
def test_an_email_without_a_usable_answer_is_unchecked(entry):
    assert parse_ticket_answer({"reviews": [entry]}, ["a@x.com"]) == {"a@x.com": [AccessControlConfigs.TICKET_UNCHECKED]}


@pytest.mark.parametrize("answer", [None, [], {}, {"reviews": "x"}])
def test_an_answer_of_the_wrong_shape_is_refused(answer):
    with pytest.raises(CheckUnavailableError):
        parse_ticket_answer(answer, ["jane@example.com"])


def test_the_link_leaves_out_the_title_slug():
    assert issue_lines(issue()) == ["Ticket: <https://linear.app/acme/issue/CENG-1|CENG-1>"]


def test_an_unexpected_url_gives_no_link():
    assert issue_lines(issue(url="https://evil.example.com/issue/CENG-1")) == []
